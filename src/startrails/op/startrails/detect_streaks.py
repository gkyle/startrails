from concurrent.futures import CancelledError, ThreadPoolExecutor, as_completed
import logging
import time
from typing import List
import cv2
import numpy as np

import torch
from ultralytics import YOLO
from ultralytics.cfg import DEFAULT_CFG_DICT
from ultralytics.models.yolo.obb import OBBPredictor
from ultralytics.utils import ThreadingLocked
try:
    from ultralytics.utils.nms import non_max_suppression
except ImportError:  # Ultralytics 8.3 kept NMS in ops.
    from ultralytics.utils.ops import non_max_suppression
from sahi.postprocess.combine import NMSPostprocess, NMMPostprocess, GreedyNMMPostprocess
from sahi.prediction import ObjectPrediction
from sahi.annotation import Mask
from sahi.slicing import slice_image

from startrails.lib.util import Observable
from startrails.lib.file import InputFile
from startrails.lib.denoise.mask import MaskHandler
from startrails.lib.startrails.defaults import (
    MERGE_METHOD_COLLINEAR,
    MERGE_METHOD_GREEDY_NMM,
    MERGE_METHOD_NMS,
    STARTRAILS_DEFAULTS,
    STREAKS_MODELS,
    STREAKS_TILE_SIZE,
)
from startrails.lib.gpu import resolve_torch_device
from startrails.op.startrails.obb_merge import merge_collinear_obbs
from startrails.paths import APPLICATION_DIR

USE_GPU_IF_AVAILABLE = True
logger = logging.getLogger(__name__)

PATCH_OVERLAP = 0.2
DETECT_BATCH_SIZE = 6
ROI_SIZE = STREAKS_TILE_SIZE


class StreaksPredictor(OBBPredictor):
    def postprocess(self, preds, img, orig_imgs, **kwargs):
        # This is offline detection: returning empty results for unprocessed
        # tiles after a wall-clock deadline silently loses streaks. Preserve
        # YOLO's thresholds/NMS algorithm but finish each bounded batch.
        predictions = non_max_suppression(
            preds, self.args.conf, self.args.iou, self.args.classes,
            self.args.agnostic_nms, max_det=self.args.max_det,
            nc=len(self.model.names), rotated=True,
            end2end=getattr(self.model, "end2end", False),
            max_time_img=float("inf"),
        )
        return self.construct_results(predictions, img, orig_imgs)


class DetectStreaks(Observable):
    def __init__(self, useGPU=True, *, model_name: str = STARTRAILS_DEFAULTS.streaks_model):
        """Load the selected bundled detector; defaults to the configured default model."""
        super().__init__()
        if model_name not in STREAKS_MODELS:
            raise ValueError(f"Unknown streak detection model: {model_name}")
        selected = STREAKS_MODELS[model_name]
        self.device = str(resolve_torch_device(use_gpu=USE_GPU_IF_AVAILABLE and useGPU))

        # Prefer openvino/fp16 model variant if device is cpu
        relative_path = selected.openvino_path if self.device == 'cpu' else selected.weights_path
        model_path = APPLICATION_DIR / "models" / relative_path
        logger.info("Loading %s on %s from %s", selected.label, self.device, model_path)
        self.model = YOLO(str(model_path), task="obb")

    def detectStreaks(self, srcFiles: List[InputFile], confThreshold, mergeMethod, mergeThreshold, *, sky_mask=None):

        def processFile(file: InputFile):
            return self.detectStreaksInImage(file, confThreshold, mergeMethod, mergeThreshold, sky_mask=sky_mask)

        completed = 0
        showIncrement = 20
        self.startJob(len(srcFiles))
        with ThreadPoolExecutor(max_workers=DETECT_BATCH_SIZE) as executor:
            futures = {executor.submit(processFile, file): file for file in srcFiles}
            for future in as_completed(futures):
                if self.shouldInterrupt():
                    for pending in futures:
                        pending.cancel()
                    break
                result = future.result()
                if completed % showIncrement == 0:
                    self.updateJob(1, result)
                else:
                    self.updateJob(1, None)
                completed += 1
                if self.shouldInterrupt():
                    for future in futures:
                        future.cancel()
                    executor.shutdown()
                    break

    @ThreadingLocked()
    def predict(self, images, conf, batchSize, imgsz):
        # Ultralytics' NumPy-list loader treats the entire list as one batch;
        # its batch argument does not split tiles. Bound each model invocation
        # to avoid excessive VRAM use and NMS dropping tiles on its time limit.
        precision = {"quantize": 16} if "quantize" in DEFAULT_CFG_DICT else {"half": True}
        results = []
        for start in range(0, len(images), batchSize):
            if self.shouldInterrupt():
                raise CancelledError()
            batch = images[start:start + batchSize]
            predictions = self.model(batch, conf=conf, batch=len(batch),
                                     imgsz=imgsz, device=self.device, verbose=False,
                                     predictor=StreaksPredictor, **precision)
            # Later conversion/merging is on the CPU; do not retain every tile's
            # detection tensors on the GPU until the whole image is finished.
            results.extend(prediction.cpu() for prediction in predictions)
            if self.job is not None:
                # Keep elapsed-time/progress displays alive between completed
                # files without counting an unfinished image as completed.
                self.updateJob(0)
        return results

    # Sliced predictions are good at identifying small objects. Standard prediction is good at
    # fully identifying objects that span multiple slices. So we do both and combine.
    # This is faster than SAHI get_sliced_prediction because:
    # - Uses YOLO model batched processing
    # - Does not build / use expensive masks when not needed

    def detectStreaksInImage(self, file: InputFile, confThreshold: float, postProcessMethod: str,
                             mergeThreshold: float, *, sky_mask=None) -> InputFile:
        started = time.monotonic()
        try:
            if self.shouldInterrupt():
                raise CancelledError()
            logger.info("Detecting streaks in %s", file.path)
            img = cv2.imread(file.path)
            if img is None:
                raise ValueError(f"Failed to load image: {file.path}")
            sky = MaskHandler.binary_region(sky_mask, img.shape[:2]) if sky_mask is not None else None
            if sky is not None:
                img[~sky] = 0
                if not sky.any():
                    file.streaksMasks = []
                    return file
            BORDER = ROI_SIZE // 4
            img = cv2.copyMakeBorder(img, BORDER, BORDER, BORDER, BORDER, cv2.BORDER_CONSTANT, value=[0, 0, 0])

            # sliced predictions
            sliceImageResult = getSlices(img, ROI_SIZE, ROI_SIZE, PATCH_OVERLAP, PATCH_OVERLAP)
            images = []
            for image in sliceImageResult.sliced_image_list:
                images.append(image.image)

            yoloBatchResults = self.predict(images, conf=confThreshold, batchSize=16, imgsz=ROI_SIZE)
            # standard prediction, downscaled
            imgsz = ROI_SIZE * 3
            yoloStdResult = self.predict([img], conf=confThreshold, batchSize=1, imgsz=imgsz)

            if postProcessMethod == MERGE_METHOD_COLLINEAR:
                raw_items = []
                for i in range(len(sliceImageResult.sliced_image_list)):
                    raw_items.extend(_extract_shifted_obbs(yoloBatchResults[i], sliceImageResult.starting_pixels[i]))
                if yoloStdResult:
                    raw_items.extend(_extract_shifted_obbs(yoloStdResult[0], (0, 0)))

                if self.shouldInterrupt():
                    raise CancelledError()
                merged = merge_collinear_obbs(raw_items, ios_thresh=mergeThreshold)
                if self.shouldInterrupt():
                    raise CancelledError()
                masks = [np.rint(quad).astype(int) - BORDER for quad, _conf in merged]
            else:
                sahiPredictions = []
                objectPredictions = []
                for i in range(len(sliceImageResult.sliced_image_list)):
                    sahiPrediction = yolo2sahi(
                        yoloBatchResults[i],
                        np.shape(img),
                        sliceImageResult.starting_pixels[i],
                        postProcessMethod,
                    )
                    if sahiPrediction is not None and len(sahiPrediction) > 0:
                        sahiPredictions += sahiPrediction

                for sahiPrediction in sahiPredictions:
                    shiftedPrediction = sahiPrediction.get_shifted_object_prediction()
                    shiftedPrediction.obb = sahiPrediction.obb
                    objectPredictions.append(shiftedPrediction)

                sahiStdResult = yolo2sahi(yoloStdResult[0], np.shape(img), [0, 0], postProcessMethod)
                for sahiPrediction in sahiStdResult:
                    shiftedPrediction = sahiPrediction.get_shifted_object_prediction()
                    shiftedPrediction.obb = sahiPrediction.obb
                    objectPredictions.append(shiftedPrediction)

                if postProcessMethod == MERGE_METHOD_GREEDY_NMM:
                    postprocess = GreedyNMMPostprocess(mergeThreshold, "IOS", True)
                elif postProcessMethod == MERGE_METHOD_NMS:
                    postprocess = NMSPostprocess(mergeThreshold, "IOU", True)
                elif postProcessMethod == "NMM":
                    postprocess = NMMPostprocess(mergeThreshold, "IOS", True)
                else:
                    raise ValueError(f"Unsupported merge method: {postProcessMethod}")

                # combine
                if self.shouldInterrupt():
                    raise CancelledError()
                processedObjectPredictions = postprocess(objectPredictions)
                if self.shouldInterrupt():
                    raise CancelledError()
                masks = processResults(processedObjectPredictions, BORDER)

            if sky is not None:
                masks = [box for box in masks if MaskHandler.polygon_pixels(box, sky.shape, sky)[2].any()]
            if self.shouldInterrupt():
                raise CancelledError()
            file.streaksMasks = masks
            logger.info(
                "Detected %d streaks in %s (%.2f s)",
                len(file.streaksMasks), file.path, time.monotonic() - started,
            )

        except CancelledError:
            raise
        except Exception:
            logger.exception("Streak detection failed for %s", file.path)
            raise

        return file


def _extract_shifted_obbs(result, shift_xy) -> list[tuple[np.ndarray, float]]:
    """Extract ``(quad_4x2, conf)`` pairs from a YOLO OBB result shifted by ``shift_xy``."""
    if result is None or getattr(result, "obb", None) is None or len(result.obb) == 0:
        return []
    quads = np.asarray(result.obb.xyxyxyxy.cpu().numpy(), dtype=np.float64)
    confs = np.asarray(result.obb.conf.cpu().numpy(), dtype=np.float64)
    offset = np.array([shift_xy[0], shift_xy[1]], dtype=np.float64)
    return [(quads[i] + offset, float(confs[i])) for i in range(len(quads))]


def bbox(points):
    minX = float('inf')
    minY = float('inf')
    maxX = float('-inf')
    maxY = float('-inf')

    for x, y in points:
        minX = int(min(minX, x))
        minY = int(min(minY, y))
        maxX = int(max(maxX, x))
        maxY = int(max(maxY, y))

    return [minX, minY, maxX, maxY]


def shiftPoints(points, shiftXY):
    return [[x + shiftXY[0], y + shiftXY[1]] for x, y in points]


def getSlices(image, sliceHeight, sliceWidth, overlapHeightRatio, overlapWidthRatio):
    return slice_image(
        image=image,
        output_file_name=None,
        output_dir=None,
        slice_height=sliceHeight,
        slice_width=sliceWidth,
        overlap_height_ratio=overlapHeightRatio,
        overlap_width_ratio=overlapWidthRatio,
    )


# convert yolo prediction to sahi prediction fmt
def yolo2sahi(result, shape, shift, postProcessMethod):
    results = []
    h, w, _ = shape

    for i in range(len(result.obb)):
        obb = result.obb.xyxyxyxy.cpu().numpy()[i]
        shape = obb.astype(int).tolist()
        shape = shiftPoints(shape, [shift[0], shift[1]])

        prediction = ObjectPrediction(
            category_id=0,
            category_name="streak",
            bbox=bbox(obb),
            score=result.obb.conf.cpu().numpy()[i],
            shift_amount=shift,
            full_shape=[h, w],
        )
        prediction.obb = shape
        # Only need mask for nmm and greedy_nmm
        if postProcessMethod == "GREEDYNMM" or postProcessMethod == "NMM":
            seg = [list(np.array(shape).flatten())]
            prediction.mask = Mask(segmentation=seg, full_shape=[h, w])

        results.append(prediction)

    return results


def processResults(results: List[ObjectPrediction], border=0):
    masks = []
    if len(results) > 0:
        for prediction in results:
            if hasattr(prediction, 'obb'):
                box = np.array(prediction.obb).astype(int)
                box -= border
                masks.append(box)
            elif hasattr(prediction, 'mask') and prediction.mask is not None:
                if getattr(prediction.mask, 'segmentation', None):
                    for seg in prediction.mask.segmentation:
                        pts = np.array(seg).reshape(-1, 2).astype(np.float32)
                        if len(pts) >= 3:
                            rect = cv2.minAreaRect(pts)
                            box = cv2.boxPoints(rect).astype(int)
                            box -= border
                            masks.append(box)
                else:
                    imask = prediction.mask.bool_mask.astype(dtype=np.uint8)[:, :, np.newaxis]
                    contours, _ = cv2.findContours(imask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
                    for contour in contours:
                        rect = cv2.minAreaRect(contour)
                        box = cv2.boxPoints(rect).astype(int)
                        box -= border
                        masks.append(box)
            else:
                print("can't process prediction")

    return masks

"""Inference adapter contracts, without model weights or accelerator hardware."""

from concurrent.futures import CancelledError
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import cv2
import torch

from support import IsolatedTestCase
from startrails.op.startrails.detect_streaks import DetectStreaks, StreaksPredictor
from startrails.op.startrails.export_masked_images import ExportMaskedImages
from startrails.lib.file import InputFile
from startrails.paths import APPLICATION_DIR
from startrails.lib.denoise.mask import MaskHandler


class PredictionBatchTests(IsolatedTestCase):
    def test_model_selection_uses_the_matching_cpu_or_accelerator_weights(self):
        cases = (
            ("v4N", "cpu", "streaks_v4n_openvino_model"),
            ("v4N", "cuda", "streaks_v4n.pt"),
            ("v4L", "cpu", "streaks_v4l_openvino_model"),
            ("v4L", "cuda", "streaks_v4l.pt"),
            ("v3", "cpu", "streaks_openvino_model"),
            ("v3", "mps", "streaks.pt"),
        )
        for name, device, filename in cases:
            with (
                self.subTest(model=name, device=device),
                patch("startrails.op.startrails.detect_streaks.resolve_torch_device", return_value=torch.device(device)),
                patch("startrails.op.startrails.detect_streaks.YOLO") as load,
            ):
                DetectStreaks(useGPU=device != "cpu", model_name=name)
                load.assert_called_once_with(str(APPLICATION_DIR / "models/detectStreaks" / filename), task="obb")

    def test_sky_clipping_preserves_rotated_polygons_entirely_inside_sky(self):
        polygon = np.array([[10, 10], [170, 62], [167, 72], [7, 20]], dtype=np.int32)
        for all_sky in (True, False):
            with self.subTest(all_sky=all_sky):
                sky = np.ones((192, 192), dtype=np.bool_)
                if not all_sky:
                    sky[96:] = False
                clipped = MaskHandler.clip_polygons([polygon], sky)
                self.assertEqual(len(clipped), 1)
                # Rotated box edges must not become pixel-staircase control points.
                np.testing.assert_array_equal(clipped[0], polygon)

    def test_detection_masks_foreground_and_clips_crossing_predictions(self):
        detector = self.make_detector()
        path = self.root / "sky.png"
        pixels = np.full((24, 24, 3), 170, np.uint8)
        self.assertTrue(cv2.imwrite(str(path), pixels))
        frame = InputFile(path.name, str(path))
        sky = np.zeros((24, 24), np.float32)
        sky[:12] = 1
        crossing = np.array([[2, 2], [8, 2], [8, 22], [2, 22]])
        ground = np.array([[15, 16], [20, 16], [20, 22], [15, 22]])
        model_inputs = []

        def predict(images, **kwargs):
            model_inputs.extend(images)
            return [None] * len(images)

        with (
            patch.object(detector, "predict", side_effect=predict),
            patch("startrails.op.startrails.detect_streaks.yolo2sahi", return_value=[]),
            patch("startrails.op.startrails.detect_streaks.processResults", return_value=[crossing, ground]),
        ):
            detector.detectStreaks([frame], 0.3, "NMS", 0.2, sky_mask=sky)
        # The global prediction receives the padded image; no foreground pixels reach inference.
        border = (model_inputs[-1].shape[0] - 24) // 2
        np.testing.assert_array_equal(model_inputs[-1][border + 12:border + 24], 0)
        self.assertTrue(frame.streaksMasks)
        raster = np.zeros(sky.shape, np.uint8)
        cv2.fillPoly(raster, frame.streaksMasks, 1)
        self.assertTrue(raster[2:12, 2:9].all())
        self.assertFalse(raster[sky == 0].any())
        with patch.object(detector, "predict", side_effect=AssertionError("No sky to inspect")):
            detector.detectStreaks([frame], 0.3, "NMS", 0.2, sky_mask=np.zeros_like(sky))
        self.assertEqual(frame.streaksMasks, [])

    def test_clipping_is_not_published_after_cancellation(self):
        detector = self.make_detector()
        path = self.root / "cancel.png"
        self.assertTrue(cv2.imwrite(str(path), np.full((8, 8, 3), 170, np.uint8)))
        frame = InputFile(path.name, str(path))
        polygon = np.array([[1, 1], [6, 1], [6, 6], [1, 6]])

        def predict(*args, **kwargs):
            return [Mock()]

        def clip(*args, **kwargs):
            detector.requestInterrupt()
            return [polygon]

        with (
            patch.object(detector, "predict", side_effect=predict),
            patch("startrails.op.startrails.detect_streaks.yolo2sahi", return_value=[]),
            patch("startrails.op.startrails.detect_streaks.processResults", return_value=[polygon]),
            patch("startrails.op.startrails.detect_streaks.MaskHandler.clip_polygons", side_effect=clip),
        ):
            detector.detectStreaks(
                [frame], 0.3, "NMS", 0.2,
                sky_mask=np.ones((8, 8), np.float32),
            )
        self.assertEqual(frame.streaksMasks, [])

    def test_mask_export_preserves_foreground_holes_outside_sky(self):
        path = self.root / "hole-input.png"
        self.assertTrue(cv2.imwrite(str(path), np.full((8, 8, 3), 170, np.uint8)))
        frame = InputFile(path.name, str(path))
        frame.streaksMasks = [np.array([[0, 0], [7, 0], [7, 7], [0, 7]])]
        sky = np.ones((8, 8), dtype=np.bool_)
        sky[2, 2] = False

        exporter = ExportMaskedImages()
        exporter.exportMaskedImage(frame, str(self.root), region_mask=sky)

        exported = cv2.imread(str(self.root / "masked_hole-input.png"), cv2.IMREAD_UNCHANGED)
        self.assertEqual(exported[2, 2].tolist(), [170, 170, 170])
        self.assertEqual(exported[1, 1].tolist(), [0, 0, 0])

    def make_detector(self):
        with patch("startrails.op.startrails.detect_streaks.YOLO"):
            return DetectStreaks(useGPU=False)

    def test_empty_tiles_do_not_invoke_model(self):
        detector = self.make_detector()
        self.assertEqual(detector.predict([], conf=0.25, batchSize=16, imgsz=512), [])
        detector.model.assert_not_called()

    def test_inference_failure_is_reported_instead_of_completing_frame(self):
        detector = self.make_detector()
        path = self.root / "input.png"
        self.assertTrue(cv2.imwrite(str(path), np.zeros((32, 32, 3), np.uint8)))
        frame = InputFile(path.name, str(path))
        with patch.object(detector, "predict", side_effect=RuntimeError("Inference failed")):
            with self.assertLogs("startrails.op.startrails.detect_streaks", level="ERROR") as records:
                with self.assertRaisesRegex(RuntimeError, "Inference failed"):
                    detector.detectStreaks([frame], 0.3, "NMS", 0.2)
        self.assertIn(str(path), "\n".join(records.output))
        self.assertEqual(detector.job.count, 0)

    def test_interrupt_stops_before_next_batch(self):
        detector = self.make_detector()
        detector.startJob(1)

        def predict(inputs, **kwargs):
            detector.requestInterrupt()
            return [Mock()]

        detector.model.side_effect = predict
        with self.assertRaises(CancelledError):
            detector.predict([object(), object()], conf=0.25, batchSize=1, imgsz=512)
        self.assertEqual(detector.model.call_count, 1)

    def test_slow_nms_does_not_drop_later_tiles(self):
        predictor = object.__new__(StreaksPredictor)
        predictor.args = SimpleNamespace(conf=0.25, iou=0.7, classes=None, agnostic_nms=False, max_det=300)
        predictor.model = SimpleNamespace(names={0: "streak"}, end2end=False)
        predictor.construct_results = lambda predictions, img, originals: predictions
        # Two unambiguous rotated boxes per image. Simulate a long first NMS
        # pass; the default deadline would return empty detections for tile 2.
        raw = torch.tensor([[[20.0, 100.0], [20.0, 100.0], [10.0, 10.0], [5.0, 5.0], [0.9, 0.8], [0.1, 0.1]]] * 2)
        with patch("ultralytics.utils.nms.time.time", side_effect=[0.0, 100.0, 200.0]):
            results = predictor.postprocess(raw, None, [np.zeros((1, 1, 3))] * 2)
        self.assertEqual([len(result) for result in results], [2, 2])

    def test_numpy_tiles_are_batched_without_losing_or_reordering_results(self):
        detector = self.make_detector()
        images = [np.full((2, 2, 3), i, np.uint8) for i in range(5)]
        batches = []

        def infer(inputs, **kwargs):
            ids = [int(image[0, 0, 0]) for image in inputs]
            batches.append(ids)
            return [SimpleNamespace(cpu=lambda i=i: i) for i in ids]

        detector.model.side_effect = infer
        self.assertEqual(detector.predict(images, conf=0.25, batchSize=2, imgsz=512), list(range(5)))
        self.assertEqual(batches, [[0, 1], [2, 3], [4]])

    def test_collinear_merge_mode_keeps_crossing_streaks_separate(self):
        detector = self.make_detector()
        path = self.root / "crossing.png"
        self.assertTrue(cv2.imwrite(str(path), np.full((64, 64, 3), 120, np.uint8)))
        frame = InputFile(path.name, str(path))

        # Two crossing OBBs in padded coordinates (BORDER = 128).
        border = 128
        quad_h = np.array([[10, 28], [54, 28], [54, 36], [10, 36]], dtype=np.float32) + border
        quad_v = np.array([[28, 10], [36, 10], [36, 54], [28, 54]], dtype=np.float32) + border

        class FakeObb:
            def __init__(self, quads, confs):
                self.xyxyxyxy = torch.tensor(quads)
                self.conf = torch.tensor(confs)

            def __len__(self):
                return len(self.conf)

        obb_obj = FakeObb(np.stack([quad_h, quad_v]), [0.9, 0.85])
        empty_res = SimpleNamespace(obb=FakeObb(np.zeros((0, 4, 2), dtype=np.float32), []))
        std_res = SimpleNamespace(obb=obb_obj)

        def fake_predict(images, **kwargs):
            if len(images) == 1 and kwargs.get("imgsz", 0) > 512:
                return [std_res]
            return [empty_res] * len(images)

        with patch.object(detector, "predict", side_effect=fake_predict):
            detector.detectStreaks([frame], 0.3, "COLLINEAR", 0.2)

        self.assertEqual(len(frame.streaksMasks), 2)
        for mask in frame.streaksMasks:
            self.assertEqual(mask.shape, (4, 2))
            self.assertTrue(np.issubdtype(mask.dtype, np.integer))

    def test_load_streaks_models_config_reads_custom_and_bundled_configs(self):
        import json
        from startrails.lib.startrails.defaults import load_streaks_models_config

        models, default_key = load_streaks_models_config()
        self.assertEqual(default_key, "v4N")
        self.assertEqual(tuple(models.keys()), ("v4N", "v4L", "v3"))

        custom_cfg = self.root / "config.json"
        custom_cfg.write_text(
            json.dumps({
                "default": "custom",
                "models": {
                    "custom": {
                        "label": "Custom Model",
                        "gpu": "custom.pt",
                        "cpu": "custom_openvino_model",
                    }
                },
            }),
            encoding="utf-8",
        )
        custom_models, custom_default = load_streaks_models_config(custom_cfg)
        self.assertEqual(custom_default, "custom")
        self.assertEqual(custom_models["custom"].label, "Custom Model")
        self.assertEqual(custom_models["custom"].weights_path, "detectStreaks/custom.pt")
        self.assertEqual(custom_models["custom"].openvino_path, "detectStreaks/custom_openvino_model")

        custom_cfg.write_text(json.dumps({"default": "missing", "models": {"a": {"label": "A", "gpu": "a.pt", "cpu": "a_ov"}}}), encoding="utf-8")
        with self.assertRaises(ValueError):
            load_streaks_models_config(custom_cfg)

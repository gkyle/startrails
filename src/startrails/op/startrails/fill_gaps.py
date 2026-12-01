import os
from concurrent.futures import CancelledError
import torch
import numpy as np
from torchvision.transforms import ToTensor
import cv2

from startrails.lib.artifacts import ArtifactTransaction
from startrails.lib.denoise.mask import MaskHandler
from startrails.lib.util import imwrite, Observable
from startrails.models.fillGaps.model import UNet
from startrails.lib.file import (
    OP_FILL_GAPS,
    OP_FILL_GAPS_MASK,
    OUTPUT_STEMS_BY_OPERATION,
    OutputFile,
)
from startrails.lib.gpu import resolve_torch_device
from startrails.paths import APPLICATION_DIR

ROI_SIZE = 128
MODEL_PATH = str(APPLICATION_DIR / "models/fillGaps/gapfill.pt")


class FillGaps(Observable):
    def __init__(self):
        super().__init__()

        self.device = resolve_torch_device()
        self.model = UNet(in_channels=3, out_channels=4).to(self.device)
        self.model.load_state_dict(torch.load(MODEL_PATH,
                                   map_location=self.device, weights_only=True))
        self.model.eval()

        self.patch_size = (ROI_SIZE, ROI_SIZE)
        self.stride = int(ROI_SIZE*0.75)

    def fillGaps(self, file: OutputFile, fileFillGaps: OutputFile, fileFillGapsMask: OutputFile, *, sky_mask=None):
        input_full_image = cv2.imread(file.path, cv2.IMREAD_UNCHANGED)
        if input_full_image is None:
            raise ValueError(f"Failed to load image: {file.path}")
        sky = MaskHandler.binary_region(sky_mask, input_full_image.shape[:2]) if sky_mask is not None else None
        input_dtype = input_full_image.dtype
        input_depth = 255 if input_dtype == np.uint8 else 65535

        # Get dimensions of the large image
        height, width, _ = input_full_image.shape

        # Prepare an empty array for the full image
        full_image = np.zeros_like(input_full_image)
        full_mask = np.zeros_like(input_full_image)  # np.zeros((height, width))

        patch_rows = range(0, height, self.stride)
        patch_columns = range(0, width, self.stride)
        self.startJob(len(patch_rows) * len(patch_columns))

        # Patch-wise inference
        for y in patch_rows:
            for x in patch_columns:
                if self.shouldInterrupt():
                    raise CancelledError("Gap filling cancelled")

                # Extract the patch from the large image
                patch = input_full_image[y:y + self.patch_size[0], x:x + self.patch_size[1]]
                patch_height, patch_width = patch.shape[:2]
                region = sky[y:y + patch_height, x:x + patch_width] if sky is not None else None
                if region is not None and not region.any():
                    full_image[y:y + patch_height, x:x + patch_width] = patch
                    continue
                # The U-Net requires dimensions divisible by 16. Replicate edge
                # pixels to keep every input at its trained patch size, even for
                # images smaller than a patch, without adding a black border.
                model_patch = patch.copy()
                if region is not None:
                    model_patch[~region] = 0
                padded_patch = cv2.copyMakeBorder(
                    model_patch, 0, self.patch_size[0] - patch_height,
                    0, self.patch_size[1] - patch_width, cv2.BORDER_REPLICATE,
                )
                patch_tensor = transform(padded_patch, input_dtype).unsqueeze(0).to(self.device)

                # Run inference on the patch
                with torch.no_grad():
                    output, output_mask = self.model(patch_tensor)

                # Discard padding from both predictions before merging pixels.
                output = output[..., :patch_height, :patch_width]
                output_mask = output_mask[..., :patch_height, :patch_width]

                # Convert output to numpy array and back to the original shape
                output = untransform(output[0], input_dtype)

                # Convert mask
                threshold_value = 64 if input_depth == 255 else 16384
                mask = np.where((output_mask[0].cpu().numpy() * input_depth).astype(input_dtype)
                                > threshold_value, input_depth, 0).astype(input_dtype)
                if region is not None:
                    mask[~region] = 0

                # Apply mask
                merged = output.copy()
                merged[mask == 0] = patch[mask == 0]
                merged[mask == input_depth] = output[mask == input_depth]
                fmask = np.stack((mask,) * 3, axis=-1)

                full_image[y:y + self.patch_size[0], x:x + self.patch_size[1]] = merged
                full_mask[y:y + self.patch_size[0], x:x + self.patch_size[1]] = fmask

            self.updateJob(len(patch_columns))

        if self.shouldInterrupt():
            raise CancelledError("Gap filling cancelled")

        transaction = ArtifactTransaction(self.shouldInterrupt)
        with transaction:
            imwrite(transaction.stage(fileFillGaps.path), full_image, allow_alternate_path=False)
            imwrite(transaction.stage(fileFillGapsMask.path), full_mask, allow_alternate_path=False)
            transaction.commit()

        return full_image, full_mask

    @staticmethod
    def suggestOutFileName(outDir: str, extension: str, mask_extension: str):
        return [
            os.path.join(outDir, f"{OUTPUT_STEMS_BY_OPERATION[OP_FILL_GAPS]}{extension}"),
            os.path.join(outDir, f"{OUTPUT_STEMS_BY_OPERATION[OP_FILL_GAPS_MASK]}{mask_extension}"),
        ]


# Convert image to tensor (C, H, W) [-1,1]
def transform(img, dtype=np.uint8):
    dtype = img.dtype
    imgTensor = torch.from_numpy(np.transpose(img, (2, 0, 1))).float()
    if dtype == np.uint8:
        imgTensor = imgTensor / 255.0
    else:
        imgTensor = imgTensor / 65535.0
    imgTensor = (imgTensor * 2) - 1
    return imgTensor


# Convert image tensor to image eg. (H, W, C) [0,255]
def untransform(imgTensor, dtype=np.uint8):
    img = np.transpose(imgTensor.cpu().numpy(), (1, 2, 0))
    if dtype == np.uint8:
        img = ((img + 1) * 0.5 * 255).astype(np.uint8)
    else:
        img = ((img + 1) * 0.5 * 65535).astype(np.uint16)
    return img

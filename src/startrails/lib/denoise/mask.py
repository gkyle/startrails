"""Sky mask handling and rasterization for 2D celestial masks."""

from __future__ import annotations
from math import ceil
from pathlib import Path
from typing import Optional, Tuple
import cv2
import numpy as np
from PIL import Image


class MaskHandler:
    """Creates, loads, and evaluates sky region masks."""

    @staticmethod
    def binary_region(mask: np.ndarray, shape: Tuple[int, int]) -> np.ndarray:
        """Validate a full-resolution sky mask and select its sky pixels without resizing."""
        if mask.shape != tuple(shape):
            raise ValueError("Sky mask dimensions must match the input image.")
        if mask.dtype == np.bool_:
            return mask
        if not np.isfinite(mask).all() or np.any((mask < 0) | (mask > 1)):
            raise ValueError("Sky mask values must be finite and between 0 and 1.")
        sky_threshold = 0.5
        return mask > sky_threshold

    @staticmethod
    def polygon_pixels(polygon, shape, region):
        """Rasterize the editable polygon within its image bounds and optional binary sky region."""
        points = np.asarray(polygon, dtype=np.int32)
        x, y, width, height = cv2.boundingRect(points)
        right, bottom = min(shape[1], x + width), min(shape[0], y + height)
        x, y = max(0, x), max(0, y)
        pixels = np.zeros((max(0, bottom - y), max(0, right - x)), np.uint8)
        if pixels.size:
            cv2.fillPoly(pixels, [points], 1, offset=(-x, -y))
            if region is not None:
                pixels &= region[y:bottom, x:right]
        return x, y, pixels

    @classmethod
    def create_mask(
        cls,
        shape: Tuple[int, int],
        mask_path: Optional[str | Path] = None,
        mask_array: Optional[np.ndarray] = None,
        feather_radius: int = 0,
    ) -> np.ndarray:
        """Generate a 2D float32 mask of shape (H, W) where 1.0 is Sky and 0.0 is Ground.

        If a mask array or file path is provided, it is loaded and scaled to match shape.
        If no mask is provided, defaults to full sky (100% sky, all 1.0).
        """
        h, w = shape[:2]

        if mask_array is not None:
            if mask_array.shape != (h, w):
                mask = cv2.resize(mask_array.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR)
            else:
                mask = mask_array.astype(np.float32)
            return cls.feather_mask(mask, feather_radius)

        if mask_path is not None and Path(mask_path).exists():
            return cls.load_brush_mask(shape, mask_path, feather_radius)

        return np.ones((h, w), dtype=np.float32)

    @classmethod
    def load_mask(cls, path: str | Path, shape: Optional[Tuple[int, int]] = None) -> np.ndarray:
        """Load a 2D mask image as float32 array in [0.0, 1.0]."""
        return cls.load_brush_mask(shape=shape, mask_path=path, feather_radius=0)

    @classmethod
    def load_brush_mask(
        cls,
        shape: Optional[Tuple[int, int]],
        mask_path: str | Path,
        feather_radius: int,
    ) -> np.ndarray:
        """Load an irregular mask image (mask.png) and optionally resize to match target shape."""
        with Image.open(mask_path) as img:
            gray_img = img.convert("L")
            mask = np.array(gray_img, dtype=np.float32) / 255.0

        if shape is not None:
            h, w = shape[:2]
            if mask.shape != (h, w):
                mask = cv2.resize(mask, (w, h), interpolation=cv2.INTER_LINEAR)

        return cls.feather_mask(mask, feather_radius)

    @staticmethod
    def feather_mask(mask: np.ndarray, radius_px: float) -> np.ndarray:
        """Feather a mask without modifying it, using full-resolution pixel units.

        Match the existing Gaussian support for integer radii; round fractional
        support outward while retaining the requested radius as sigma.
        """
        if not np.isfinite(radius_px) or radius_px < 0:
            raise ValueError("Mask feather radius must be finite and nonnegative.")
        if radius_px > 0:
            kernel_size = 2 * ceil(radius_px) + 1
            mask = cv2.GaussianBlur(mask, (kernel_size, kernel_size), radius_px)
        return np.clip(mask, 0.0, 1.0)

    @classmethod
    def save_mask(cls, mask: np.ndarray, path: str | Path, **kwargs) -> Path:
        """Save a 2D float32 or uint8 mask to an 8-bit grayscale PNG."""
        path = Path(path).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        if mask.dtype != np.uint8:
            u8 = (np.clip(mask, 0.0, 1.0) * 255.0).astype(np.uint8)
        else:
            u8 = mask

        img = Image.fromarray(u8, mode="L")
        img.save(path)
        return path

    @classmethod
    def save_brush_mask(cls, mask: np.ndarray, path: str | Path) -> Path:
        """Save a 2D mask to an 8-bit grayscale PNG."""
        return cls.save_mask(mask, path)

    @classmethod
    def compute_gradient_mask(
        cls,
        coverages: list[np.ndarray],
        sky_mask: Optional[np.ndarray] = None,
        foreground_mask: Optional[np.ndarray] = None,
    ) -> np.ndarray:
        """Compute gradient mask representing the fraction of frames in the sky used to determine pixels."""
        if not coverages:
            raise ValueError("No coverages provided.")
        h, w = coverages[0].shape[:2]
        n_frames = float(len(coverages))
        counts = np.zeros((h, w), dtype=np.float32)
        for cov in coverages:
            counts += cov.astype(np.float32)

        return cls.compute_gradient_mask_from_counts(
            counts,
            n_frames=n_frames,
            sky_mask=sky_mask,
            foreground_mask=foreground_mask,
        )

    @classmethod
    def compute_gradient_mask_from_counts(
        cls,
        counts: np.ndarray,
        *,
        n_frames: float,
        sky_mask: Optional[np.ndarray] = None,
        foreground_mask: Optional[np.ndarray] = None,
    ) -> np.ndarray:
        """Compute a gradient mask from accumulated per-pixel frame coverage."""
        if n_frames <= 0:
            raise ValueError("n_frames must be positive.")
        warped_fraction = counts.astype(np.float32, copy=False) / n_frames

        if sky_mask is not None:
            sky = sky_mask.astype(np.float32)
            gradient_mask = np.clip(sky - warped_fraction, 0.0, 1.0)
        elif foreground_mask is not None:
            sky = 1.0 - foreground_mask.astype(np.float32)
            gradient_mask = np.clip(sky - warped_fraction, 0.0, 1.0)
        else:
            gradient_mask = np.clip(1.0 - warped_fraction, 0.0, 1.0)

        return gradient_mask.astype(np.float32)

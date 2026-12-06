"""
Image pre-processor using PIL and OpenCV.
Corrects EXIF rotation, bounds resolution to control memory, applies grayscale/CLAHE,
and writes to an isolated temporary file while preserving the original image.
"""

from __future__ import annotations

import gc
import os
import tempfile
import uuid

MAX_OCR_IMAGE_DIMENSION = 1600


def deskew(image: np.ndarray) -> np.ndarray:
    """Detect and correct text/table tilt using dominant near-horizontal lines."""
    import cv2
    import numpy as np

    gray = None
    small = None
    edges = None
    try:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if len(image.shape) == 3 else image
        h, w = gray.shape[:2]
        if min(h, w) < 20:
            return image

        # Analyze on a bounded copy so Hough line detection stays fast and light.
        scale = min(1.0, 900.0 / float(max(h, w)))
        small = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1.0 else gray
        edges = cv2.Canny(small, 50, 150, apertureSize=3)
        min_len = max(30, int(small.shape[1] * 0.12))
        lines = cv2.HoughLinesP(edges, 1, np.pi / 180.0, threshold=min_len, minLineLength=min_len, maxLineGap=10)

        angle = 0.0
        if lines is not None and len(lines) > 0:
            angles = []
            weights = []
            for x1, y1, x2, y2 in lines[:, 0]:
                dx = float(x2 - x1)
                dy = float(y2 - y1)
                length = float(np.hypot(dx, dy))
                if length < min_len:
                    continue
                deg = float(np.degrees(np.arctan2(dy, dx)))
                if deg > 90.0:
                    deg -= 180.0
                elif deg < -90.0:
                    deg += 180.0
                if abs(deg) <= 15.0:
                    angles.append(deg)
                    weights.append(length)
            if angles:
                order = np.argsort(angles)
                sorted_angles = np.array(angles)[order]
                sorted_weights = np.array(weights)[order]
                cutoff = 0.5 * float(sorted_weights.sum())
                idx = int(np.searchsorted(np.cumsum(sorted_weights), cutoff))
                angle = float(sorted_angles[min(idx, len(sorted_angles) - 1)])

        if abs(angle) < 0.5 or abs(angle) > 15.0:
            return image

        center = (w // 2, h // 2)
        matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
        return cv2.warpAffine(
            image, matrix, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
        )
    except Exception:
        return image
    finally:
        del small, edges
        if len(image.shape) == 3:
            del gray


def preprocess_image(
    image_path: str,
    max_dimension: int = MAX_OCR_IMAGE_DIMENSION,
) -> str:
    """
    Memory-bounded preprocessing:
    1. EXIF orientation correction (preserves original file untouched)
    2. Downscale oversized photos so longest side <= max_dimension
    3. Grayscale conversion in Pillow (avoids full-res BGR copy)
    4. Deskew + CLAHE contrast enhancement + light bilateral edge-preserving denoise
    Returns the path to the enhanced temporary image (caller must delete).
    """
    if not os.path.exists(image_path):
        raise FileNotFoundError(f"Image not found at {image_path}")

    import cv2
    import numpy as np
    from PIL import Image, ImageOps

    gray = None
    deskewed = None
    contrast_enhanced = None
    filtered = None

    try:
        with Image.open(image_path) as raw_img:
            oriented = ImageOps.exif_transpose(raw_img)
            try:
                if max_dimension > 0 and max(oriented.size) > max_dimension:
                    oriented.thumbnail(
                        (max_dimension, max_dimension), Image.Resampling.LANCZOS
                    )
                gray_img = oriented.convert('L')
                try:
                    gray = np.array(gray_img, dtype=np.uint8)
                finally:
                    gray_img.close()
            finally:
                if oriented is not raw_img:
                    oriented.close()

        # Deskew on bounded single-channel grayscale buffer
        deskewed = deskew(gray)
        if deskewed is not gray:
            del gray
            gray = None

        # Contrast Limited Adaptive Histogram Equalization
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        contrast_enhanced = clahe.apply(deskewed)
        del deskewed
        deskewed = None

        # Edge-preserving noise smoothing
        filtered = cv2.bilateralFilter(contrast_enhanced, 5, 50, 50)
        del contrast_enhanced
        contrast_enhanced = None

        temp_dir = tempfile.gettempdir()
        base_name = os.path.basename(image_path)
        preprocessed_path = os.path.join(
            temp_dir, f"klnce_preprocessed_{uuid.uuid4().hex[:8]}_{base_name}"
        )
        cv2.imwrite(preprocessed_path, filtered)
        return preprocessed_path
    finally:
        del gray, deskewed, contrast_enhanced, filtered
        gc.collect()


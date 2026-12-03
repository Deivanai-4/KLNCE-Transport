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
    """Detect and correct text tilt/skew in the scanned image."""
    import cv2
    import numpy as np

    gray = None
    blur = None
    thresh = None
    coords = None
    try:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if len(image.shape) == 3 else image
        blur = cv2.GaussianBlur(gray, (5, 5), 0)
        thresh = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
        del blur
        blur = None

        coords = np.column_stack(np.where(thresh > 0))
        del thresh
        thresh = None
        if len(coords) < 10:
            return image

        angle = cv2.minAreaRect(coords)[-1]
        del coords
        coords = None

        if angle < -45:
            angle = -(90 + angle)
        elif angle > 45:
            angle = 90 - angle
        else:
            angle = -angle

        # If angle is small or negligible, don't rotate
        if abs(angle) < 0.5 or abs(angle) > 45:
            return image

        (h, w) = image.shape[:2]
        center = (w // 2, h // 2)
        M = cv2.getRotationMatrix2D(center, angle, 1.0)
        rotated = cv2.warpAffine(
            image, M, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE
        )
        return rotated
    except Exception:
        return image
    finally:
        del blur, thresh, coords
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


"""Frame quality checks: sharpness, brightness and a perceptual hash for duplicate detection.

Everything is computed on a greyscale copy whose long side is `quality_resize_px` (640):
variance of the 3x3 Laplacian [0 1 0; 1 -4 1; 0 1 0] of the luma image, its mean, and a
64-bit DCT perceptual hash.

Pure functions, no state: call them from a worker thread, never on the event loop.
"""

from dataclasses import dataclass

import cv2
import numpy as np

from app.core.config import Thresholds

PHASH_SIZE = 32  # DCT input side
PHASH_BITS = 8  # 8x8 low-frequency block -> 64 bits


@dataclass(frozen=True, slots=True)
class Quality:
    blur_score: float
    brightness: float
    phash: int
    reason: str | None  # None = good enough to keep (possibly after enhancement)
    # Recoverable band: kept, but to be enhanced before blur and OCR.
    needs_clahe: bool = False  # dark: brightness between the reject limit and the normal limit
    needs_sharpen: bool = False  # soft: blur score between the reject limit and the normal limit

    @property
    def phash_hex(self) -> str:
        return f"{self.phash:016x}"


def to_quality_gray(image_bgr: np.ndarray, resize_px: int) -> np.ndarray:
    """Greyscale copy with the long side scaled down to `resize_px` (never scaled up)."""
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    height, width = gray.shape
    scale = resize_px / max(width, height)
    if scale < 1.0:
        size = (max(1, round(width * scale)), max(1, round(height * scale)))
        gray = cv2.resize(gray, size, interpolation=cv2.INTER_AREA)
    return gray


def blur_score(gray: np.ndarray) -> float:
    """Variance of the Laplacian: low = blurry (few edges)."""
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def brightness(gray: np.ndarray) -> float:
    return float(gray.mean())


def phash(gray: np.ndarray) -> int:
    """64-bit DCT perceptual hash: similar images differ in few bits."""
    small = cv2.resize(gray, (PHASH_SIZE, PHASH_SIZE), interpolation=cv2.INTER_AREA)
    low = cv2.dct(small.astype(np.float32))[:PHASH_BITS, :PHASH_BITS].flatten()
    median = float(np.median(low[1:]))  # skip the DC term (overall brightness)
    value = 0
    for coefficient in low:
        value = (value << 1) | int(coefficient > median)
    return value


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


def assess(image_bgr: np.ndarray, thresholds: Thresholds) -> Quality:
    gray = to_quality_gray(image_bgr, thresholds.quality_resize_px)
    blur = blur_score(gray)
    bright = brightness(gray)
    # Brightness first: a very dark or washed-out frame also has few edges, and "too dark" is
    # the more useful reason to report.
    reason: str | None = None
    needs_clahe = needs_sharpen = False
    if bright < thresholds.brightness_reject_below:
        reason = "too_dark"
    elif bright > thresholds.brightness_max:
        reason = "too_bright"
    elif bright < thresholds.brightness_min:
        # Dark but recoverable. The blur score of a dark picture is low only because it is dark
        # (the Laplacian scales with contrast), so sharpness is judged AFTER the CLAHE step
        # (pipeline step 3), not here.
        needs_clahe = True
    elif blur < thresholds.blur_reject_below:
        reason = "blurry"
    else:
        needs_sharpen = blur <= thresholds.blur_min_laplacian_var
    return Quality(
        blur_score=blur,
        brightness=bright,
        phash=phash(gray),
        reason=reason,
        needs_clahe=needs_clahe,
        needs_sharpen=needs_sharpen,
    )

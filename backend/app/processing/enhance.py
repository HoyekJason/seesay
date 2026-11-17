"""Enhancement of frames in the recoverable band (CLAUDE.md rule 3, step 3).

- CLAHE (contrast-limited adaptive histogram equalisation, on the lightness channel only) for
  dark frames: brightness 20 to 40.
- A light unsharp mask for slightly blurry frames: blur score 60 to 100.

Neither moves pixels: a face or object box found in the original picture is still valid on the
enhanced one. The input array is never modified.

Blocking, CPU-bound code: call it from the analysis worker thread.
"""

import cv2
import numpy as np

CLAHE_CLIP_LIMIT = 2.5
CLAHE_TILES = (8, 8)
UNSHARP_SIGMA = 1.5  # px
UNSHARP_AMOUNT = 0.7  # "light": the detail layer is added at 70 %


def apply_clahe(image_bgr: np.ndarray) -> np.ndarray:
    """Brighten and add local contrast without shifting colours (L channel of LAB only)."""
    lab = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2LAB)
    lightness, a, b = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=CLAHE_CLIP_LIMIT, tileGridSize=CLAHE_TILES)
    return cv2.cvtColor(cv2.merge((clahe.apply(lightness), a, b)), cv2.COLOR_LAB2BGR)


def apply_unsharp(image_bgr: np.ndarray) -> np.ndarray:
    """image + amount x (image - blurred image): edges get crisper, nothing moves."""
    soft = cv2.GaussianBlur(image_bgr, (0, 0), UNSHARP_SIGMA)
    return cv2.addWeighted(image_bgr, 1.0 + UNSHARP_AMOUNT, soft, -UNSHARP_AMOUNT, 0)


def enhance(image_bgr: np.ndarray, *, clahe: bool, sharpen: bool) -> np.ndarray:
    """Return a NEW image of the same size. CLAHE first (it changes brightness), then the
    unsharp mask. With both flags False the result is a plain copy."""
    out = apply_clahe(image_bgr) if clahe else image_bgr.copy()
    if sharpen:
        out = apply_unsharp(out)
    return out

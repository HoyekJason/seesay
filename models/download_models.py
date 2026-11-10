"""Download the model weights the backend needs into models/weights/ (git-ignored).

    backend\\.venv\\Scripts\\python.exe models\\download_models.py

Standard library only. Files that already exist with the expected size are skipped, so it is
safe to re-run. Nothing else is downloaded at runtime: Ultralytics' own update checks and
auto-downloads are disabled in backend/app/processing/detect.py.
"""

import sys
import urllib.request
from pathlib import Path

WEIGHTS_DIR = Path(__file__).resolve().parent / "weights"

# name -> (url, minimum plausible size in bytes)
MODELS: dict[str, tuple[str, int]] = {
    # OpenCV YuNet face detector (used only to find faces to blur; no recognition).
    "face_detection_yunet_2023mar.onnx": (
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
        "face_detection_yunet_2023mar.onnx",
        200_000,
    ),
    # Ultralytics YOLO11 nano (COCO): `person` boxes for the backup head blur, objects later.
    "yolo11n.pt": (
        "https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11n.pt",
        4_000_000,
    ),
}


def main() -> int:
    WEIGHTS_DIR.mkdir(parents=True, exist_ok=True)
    failed = False
    for name, (url, min_size) in MODELS.items():
        target = WEIGHTS_DIR / name
        if target.exists() and target.stat().st_size >= min_size:
            print(f"ok       {name} ({target.stat().st_size / 1e6:.1f} MB, already present)")
            continue
        print(f"download {name} <- {url}")
        tmp = target.with_suffix(target.suffix + ".part")
        try:
            with urllib.request.urlopen(url, timeout=60) as res, tmp.open("wb") as out:
                while chunk := res.read(1 << 16):
                    out.write(chunk)
            if tmp.stat().st_size < min_size:
                raise OSError(f"only {tmp.stat().st_size} bytes received (expected a model file)")
            tmp.replace(target)
            print(f"ok       {name} ({target.stat().st_size / 1e6:.1f} MB)")
        except Exception as exc:  # report every file, then exit non-zero
            tmp.unlink(missing_ok=True)
            print(f"FAILED   {name}: {type(exc).__name__}: {exc}")
            failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

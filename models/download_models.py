"""Download the model weights the backend needs into models/weights/ (git-ignored).

    backend\\.venv\\Scripts\\python.exe models\\download_models.py
    backend\\.venv\\Scripts\\python.exe models\\download_models.py --arabic   (0.12.0, below)

Standard library only. Hosts: github.com (YuNet, YOLO, EasyOCR) and huggingface.co (CLIP,
multilingual CLIP, faster-whisper).
Files that already exist with the expected size are skipped, so it is
safe to re-run. Nothing else is downloaded at runtime: Ultralytics' own update checks and
auto-downloads are disabled in backend/app/processing/detect.py.
"""

import io
import sys
import urllib.request
import zipfile
from pathlib import Path

WEIGHTS_DIR = Path(__file__).resolve().parent / "weights"
HF = "https://huggingface.co/sentence-transformers/clip-ViT-B-32/resolve/main/"
HF_ML = "https://huggingface.co/sentence-transformers/clip-ViT-B-32-multilingual-v1/resolve/main/"
EASYOCR = "https://github.com/JaidedAI/EasyOCR/releases/download/"

# target path under models/weights -> (url, minimum plausible size in bytes)
# A target ending in ".pth" whose URL ends in ".zip" is extracted from that archive.
MODELS: dict[str, tuple[str, int]] = {
    # OpenCV YuNet face detector (used only to find faces to blur; no recognition).
    "face_detection_yunet_2023mar.onnx": (
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
        "face_detection_yunet_2023mar.onnx",
        200_000,
    ),
    # OpenCV SFace face recogniser (0.10.0): used ONLY to recognise the one enrolled keeper,
    # who consented, so that their face may stay unblurred. Every other face is compared in
    # memory, then discarded and blurred.
    "face_recognition_sface_2021dec.onnx": (
        "https://github.com/opencv/opencv_zoo/raw/main/models/face_recognition_sface/"
        "face_recognition_sface_2021dec.onnx",
        38_696_353,  # exact size: a shorter file is a broken download
    ),
    # Ultralytics YOLO11 nano (COCO): objects, and `person` boxes for the backup head blur.
    "yolo11n.pt": (
        "https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11n.pt",
        4_000_000,
    ),
    # Ultralytics YOLO-World v2 small (0.13.0): open-vocabulary detector for doors, stairs, paper,
    # signs and poles on keyframes. models/make_world_model.py sets its vocabulary offline with
    # the local CLIP below and saves yolov8s-worldv2-seesay.pt (no CLIP at runtime).
    "yolov8s-worldv2.pt": (
        "https://github.com/ultralytics/assets/releases/download/v8.3.0/yolov8s-worldv2.pt",
        25_923_032,  # exact size
    ),
    # EasyOCR: text detection (CRAFT) and the Latin-script recognizer (English and French).
    "easyocr/craft_mlt_25k.pth": (EASYOCR + "pre-v1.1.6/craft_mlt_25k.zip", 50_000_000),
    "easyocr/latin_g2.pth": (EASYOCR + "v1.3/latin_g2.zip", 5_000_000),
    # EasyOCR Arabic recognizer (0.13.1; Arabic + English), used only while the phone's
    # language is Arabic. 200 MB archive.
    "easyocr/arabic.pth": (EASYOCR + "pre-v1.1.6/arabic.zip", 50_000_000),
    # CLIP ViT-B/32 (sentence-transformers layout). Only the safetensors weights are fetched,
    # not the duplicate pytorch_model.bin.
    "clip-ViT-B-32/modules.json": (HF + "modules.json", 50),
    "clip-ViT-B-32/config_sentence_transformers.json": (
        HF + "config_sentence_transformers.json",
        50,
    ),
    "clip-ViT-B-32/0_CLIPModel/config.json": (HF + "0_CLIPModel/config.json", 1000),
    "clip-ViT-B-32/0_CLIPModel/preprocessor_config.json": (
        HF + "0_CLIPModel/preprocessor_config.json",
        100,
    ),
    "clip-ViT-B-32/0_CLIPModel/tokenizer_config.json": (
        HF + "0_CLIPModel/tokenizer_config.json",
        100,
    ),
    "clip-ViT-B-32/0_CLIPModel/special_tokens_map.json": (
        HF + "0_CLIPModel/special_tokens_map.json",
        100,
    ),
    "clip-ViT-B-32/0_CLIPModel/vocab.json": (HF + "0_CLIPModel/vocab.json", 500_000),
    "clip-ViT-B-32/0_CLIPModel/merges.txt": (HF + "0_CLIPModel/merges.txt", 300_000),
    "clip-ViT-B-32/0_CLIPModel/model.safetensors": (
        HF + "0_CLIPModel/model.safetensors",
        605_157_884,  # exact size: a shorter file is a broken download
    ),
    # Multilingual text encoder for search (English and French questions). Its vectors are in
    # the same 512-dim space as the CLIP ViT-B/32 image embeddings above, so stored frames need
    # no new embedding. Only the safetensors weights are fetched (no ONNX / OpenVINO / TF copy).
    **{
        f"clip-ViT-B-32-multilingual-v1/{name}": (HF_ML + name, size)
        for name, size in (
            ("modules.json", 50),
            ("config.json", 100),
            ("config_sentence_transformers.json", 50),
            ("sentence_bert_config.json", 20),
            ("tokenizer.json", 1_500_000),
            ("tokenizer_config.json", 100),
            ("special_tokens_map.json", 50),
            ("vocab.txt", 900_000),
            ("1_Pooling/config.json", 50),
            ("2_Dense/config.json", 50),
            ("2_Dense/model.safetensors", 1_572_984),
            ("model.safetensors", 538_947_416),  # exact size
        )
    },
    # faster-whisper (CTranslate2) speech-to-text, MIT. WHISPER_MODEL picks one: "small" is the
    # default; "base" is about 3x smaller and faster, less accurate.
    **{
        f"faster-whisper-{size}/{name}": (
            f"https://huggingface.co/Systran/faster-whisper-{size}/resolve/main/{name}",
            min_size,
        )
        for size, model_bytes in (("small", 483_546_902), ("base", 145_217_532))
        for name, min_size in (
            ("config.json", 1000),
            ("tokenizer.json", 2_000_000),
            ("vocabulary.txt", 400_000),
            ("model.bin", model_bytes),  # exact size
        )
    },
}


ATTEMPTS = 6  # a large file may need several connections: each one resumes where the last ended


def fetch(url: str, target: Path) -> None:
    """Download to `<target>.part`, then rename. A dropped connection is not an error by itself
    (the server just stops sending), so the size is checked against Content-Length and the
    download resumes with a Range request until every byte has arrived."""
    tmp = target.with_suffix(target.suffix + ".part")
    if url.endswith(".zip"):
        request = urllib.request.Request(url, headers={"User-Agent": "model-downloader"})
        with urllib.request.urlopen(request, timeout=120) as res:
            archive = zipfile.ZipFile(io.BytesIO(res.read()))  # a short archive fails to open
        tmp.write_bytes(archive.read(target.name))
        tmp.replace(target)
        return

    expected: int | None = None
    for _ in range(ATTEMPTS):
        have = tmp.stat().st_size if tmp.exists() else 0
        headers = {"User-Agent": "model-downloader"}
        if have:
            headers["Range"] = f"bytes={have}-"
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=120) as res:
            resumed = res.status == 206
            if have and not resumed:
                have = 0  # the server ignored the range: start again
            length = res.headers.get("Content-Length")
            if length is not None:
                expected = have + int(length)
            with tmp.open("ab" if resumed else "wb") as out:
                try:
                    while chunk := res.read(1 << 20):
                        out.write(chunk)
                except OSError:
                    pass  # connection dropped: the next attempt resumes
        if expected is not None and tmp.stat().st_size >= expected:
            break
        print(f"         ... connection ended at {tmp.stat().st_size / 1e6:.1f} MB, resuming")
    size = tmp.stat().st_size
    if expected is not None and size != expected:
        raise OSError(f"incomplete download: {size} of {expected} bytes (kept as .part to resume)")
    tmp.replace(target)


def main() -> int:
    failed = False
    total = 0
    for name, (url, min_size) in MODELS.items():
        target = WEIGHTS_DIR / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and target.stat().st_size >= min_size:
            print(f"ok       {name} ({target.stat().st_size / 1e6:.1f} MB, already present)")
            continue
        print(f"download {name} <- {url}")
        try:
            fetch(url, target)
            size = target.stat().st_size
            if size < min_size:
                target.unlink()
                raise OSError(f"only {size} bytes received (expected a model file)")
            total += size
            print(f"ok       {name} ({size / 1e6:.1f} MB)")
        except Exception as exc:  # report every file, then exit non-zero
            # The .part file is kept: running the script again resumes it.
            print(f"FAILED   {name}: {type(exc).__name__}: {exc}")
            failed = True
    print(f"downloaded in this run: {total / 1e6:.1f} MB")
    return 1 if failed else 0


# Arabic speech-to-text (0.12.0): oddadmix/whisper-small-arabic-dialectal (Apache-2.0), a
# fine-tune of whisper-small on Arabic dialects including Lebanese. Downloaded only with
# --arabic (967 MB), pinned to the revision that was checked, converted to CTranslate2 int8
# (about 250 MB) with the backend's ct2-transformers-converter, and the original deleted.
ARABIC_REPO = "oddadmix/whisper-small-arabic-dialectal"
ARABIC_REVISION = "2c7d1709280da5ebd70be4bf7e00cf6f1b904b9a"
ARABIC_FILES = {
    "config.json": 1000,
    "generation_config.json": 1000,
    "tokenizer.json": 3_000_000,
    "tokenizer_config.json": 1000,
    "processor_config.json": 100,
    "model.safetensors": 966_995_080,  # exact size
}
ARABIC_TARGET = "whisper-small-arabic-dialectal-ct2"  # WHISPER_ARABIC_MODEL


def arabic() -> int:
    import os
    import shutil
    import subprocess

    target = WEIGHTS_DIR / ARABIC_TARGET
    if (target / "model.bin").is_file():
        print(f"ok       {ARABIC_TARGET} (already converted)")
        return 0
    source = WEIGHTS_DIR / "hf-whisper-small-arabic-dialectal"  # deleted after the conversion
    source.mkdir(parents=True, exist_ok=True)
    base = f"https://huggingface.co/{ARABIC_REPO}/resolve/{ARABIC_REVISION}/"
    for name, min_size in ARABIC_FILES.items():
        path = source / name
        if not (path.exists() and path.stat().st_size >= min_size):
            print(f"download {name} <- {base}{name}")
            fetch(base + name, path)
        if path.stat().st_size < min_size:
            print(f"FAILED   {name}: only {path.stat().st_size} bytes")
            return 1
    scripts = Path(__file__).resolve().parents[1] / "backend" / ".venv" / "Scripts"
    converter = scripts / "ct2-transformers-converter.exe"
    if not converter.is_file():
        converter = Path(shutil.which("ct2-transformers-converter") or "ct2-transformers-converter")
    print("convert  -> CTranslate2 int8")
    subprocess.run(
        [str(converter), "--model", str(source), "--output_dir", str(target),
         "--quantization", "int8", "--copy_files", "tokenizer.json"],
        check=True,
        env={**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"},
    )  # fmt: skip
    shutil.rmtree(source)  # the 967 MB original is not needed any more
    size = sum(p.stat().st_size for p in target.iterdir())
    print(f"ok       {ARABIC_TARGET} ({size / 1e6:.1f} MB); original deleted")
    return 0


if __name__ == "__main__":
    sys.exit(arabic() if "--arabic" in sys.argv[1:] else main())

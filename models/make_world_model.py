"""Set YOLO-World's vocabulary offline and save it as a custom model (0.13.0).

    backend\\.venv\\Scripts\\python.exe models\\make_world_model.py

Ultralytics' own `set_classes` builds OpenAI CLIP ViT-B/32 to turn the class names into text
vectors, which needs the `clip` package and a 338 MB download. The same OpenAI ViT-B/32 weights
are already here (`models/weights/clip-ViT-B-32`, used by search, Hugging Face layout), so the
vectors are computed with them instead and written into the model exactly where `set_classes`
puts them (`txt_feats`, normalised, shape 1 x N x 512, and the head's class count). The saved
`yolov8s-worldv2-seesay.pt` then runs with no CLIP text encoder at all.

Input:  models/weights/yolov8s-worldv2.pt, models/weights/clip-ViT-B-32/0_CLIPModel
Output: models/weights/yolov8s-worldv2-seesay.pt
"""

import os
import sys
from pathlib import Path

WEIGHTS = Path(__file__).resolve().parent / "weights"
# The vocabulary (Jason, Nov 30): several wordings per label, because the small model scores
# some plain names near zero ("stairs" ~0, "steps" 0.2-0.4; "door" 0 on a wooden door that
# "wooden door" finds at 0.59). The model's classes are these prompts; the backend maps each
# prompt to its label (app/processing/world.py PROMPT_LABEL, which must match).
PROMPTS: dict[str, str] = {
    "door": "door",
    "wooden door": "door",
    "front door": "door",
    "steps": "stairs",
    "staircase": "stairs",
    "stairs": "stairs",
    "sheet of paper": "paper",
    "document": "paper",
    "pole": "pole",
    "sign": "sign",
}
# Background prompts, never reported (label None). The small model's scores depend on the
# whole vocabulary: with these, "wooden door" rose from 0.16 to 0.62 and "steps" from 0 to
# 0.43 on the Commons test photos, while the plain wall stayed at 0.11 (measured Nov 30).
BACKGROUND = ["wall", "window", "floor", "ceiling", "table", "tree"]
VOCABULARY = list(PROMPTS) + BACKGROUND
SOURCE = WEIGHTS / "yolov8s-worldv2.pt"
TARGET = WEIGHTS / "yolov8s-worldv2-seesay.pt"
CLIP_DIR = WEIGHTS / "clip-ViT-B-32" / "0_CLIPModel"


def text_vectors(names: list[str]):
    import torch
    from transformers import CLIPModel, CLIPTokenizer

    tokenizer = CLIPTokenizer.from_pretrained(CLIP_DIR, local_files_only=True)
    model = CLIPModel.from_pretrained(CLIP_DIR, local_files_only=True).eval()
    with torch.no_grad():
        tokens = tokenizer(names, padding=True, return_tensors="pt")
        out = model.get_text_features(**tokens)
        feats = out if isinstance(out, torch.Tensor) else out.pooler_output
    feats = feats / feats.norm(p=2, dim=-1, keepdim=True)  # as Ultralytics' CLIP.encode_text
    return feats.reshape(1, len(names), feats.shape[-1]).float()


def main() -> int:
    os.environ.setdefault("YOLO_OFFLINE", "1")
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    from ultralytics import YOLOWorld

    if not SOURCE.is_file():
        print(f"missing {SOURCE}: run models/download_models.py first")
        return 1
    world = YOLOWorld(str(SOURCE))
    inner = world.model
    inner.txt_feats = text_vectors(VOCABULARY)
    inner.model[-1].nc = len(VOCABULARY)
    inner.names = dict(enumerate(VOCABULARY))
    world.save(str(TARGET))
    print(f"saved {TARGET.name} ({TARGET.stat().st_size / 1e6:.1f} MB): {VOCABULARY}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

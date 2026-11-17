"""Embeddings, 512 dimensions, L2-normalised, all in ONE vector space:

- images: CLIP ViT-B/32 (sentence-transformers), computed by the enrichment stage;
- text (search questions): clip-ViT-B-32-multilingual-v1, a multilingual text encoder trained
  to land on the CLIP ViT-B/32 image vectors, so an English or French question can be compared
  directly with the stored image embeddings.

Privacy (CLAUDE.md rule 3): an embedding is written to the database, so it is computed ONLY
from the stored, face-blurred JPEG — never from the unblurred picture. The class therefore
takes encoded JPEG bytes (what the pipeline stored), not a raw image array.

Fully offline: the model folder comes from models/download_models.py. Honours DEVICE.

Blocking, CPU/GPU-bound code: call it from the enrichment worker thread.
"""

import io
import os
from pathlib import Path
from typing import Protocol

EMBEDDING_DIM = 512

# Must be set before `transformers` / `huggingface_hub` are imported: no network calls.
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")


class ImageEmbedder(Protocol):
    model_name: str

    def embed_jpeg(self, jpeg: bytes) -> list[float]:
        """512-dimensional embedding of an encoded (blurred) image. MUST raise on failure."""
        ...


class ClipImageEmbedder:
    def __init__(self, model_dir: Path, device: str, model_name: str) -> None:
        weights = model_dir / "0_CLIPModel" / "model.safetensors"
        if not weights.is_file():
            raise FileNotFoundError(f"CLIP weights not found: {weights}")
        from sentence_transformers import SentenceTransformer  # heavy import

        self._model = SentenceTransformer(str(model_dir), device=device, local_files_only=True)
        self.model_name = model_name

    def embed_jpeg(self, jpeg: bytes) -> list[float]:
        from PIL import Image

        image = Image.open(io.BytesIO(jpeg)).convert("RGB")
        vector = self._model.encode(image, normalize_embeddings=True, show_progress_bar=False)
        values = [float(v) for v in vector]
        if len(values) != EMBEDDING_DIM:
            raise ValueError(f"expected {EMBEDDING_DIM} dimensions, got {len(values)}")
        return values


class TextEmbedder(Protocol):
    model_name: str

    def embed_text(self, text: str) -> list[float]:
        """512-dimensional embedding of a question, in the image space. MUST raise on failure."""
        ...


class ClipTextEmbedder:
    """Multilingual text side of CLIP ViT-B/32 (English and French questions)."""

    def __init__(self, model_dir: Path, device: str, model_name: str) -> None:
        weights = model_dir / "model.safetensors"
        if not weights.is_file():
            raise FileNotFoundError(f"multilingual CLIP weights not found: {weights}")
        from sentence_transformers import SentenceTransformer  # heavy import

        self._model = SentenceTransformer(str(model_dir), device=device, local_files_only=True)
        self.model_name = model_name

    def embed_text(self, text: str) -> list[float]:
        vector = self._model.encode(text, normalize_embeddings=True, show_progress_bar=False)
        values = [float(v) for v in vector]
        if len(values) != EMBEDDING_DIM:
            raise ValueError(f"expected {EMBEDDING_DIM} dimensions, got {len(values)}")
        return values

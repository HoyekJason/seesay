"""Keeper exception (0.10.0): the face of ONE enrolled, consenting keeper may stay unblurred.

Requested by the course instructor. CLAUDE.md rule 3 describes the limits:

- Exactly one keeper. Enrolment (api/keeper.py) needs the keeper's name, a consent box and
  3 to 5 photos. Only the name and the face embeddings are stored (table `keeper_embeddings`),
  never the photos.
- `KeeperGate.split` decides, for each face YuNet found in a picture, whether it is the keeper.
  The face's embedding is computed in memory, compared with the keeper's and dropped at once:
  it is never returned, logged or written. Nobody else's embedding is ever stored.
- A face is the keeper only on a very confident match (`KeeperRule`): cosine >= 0.50 against at
  least 2 of the enrolled faces, a face at least 60 px wide and a YuNet score of at least 0.8.
  OpenCV's own SFace threshold is 0.363; it is a balance point between the two errors on
  LFW. Here they are not equal: a false match leaves a stranger's face unblurred, a missed
  match only blurs the keeper. Measured on Nov 30 (docs/technical/keeper.md): the keeper scored
  0.64-0.87 (one face looking down: 0.36, so it stays blurred), strangers at most 0.26 (wall
  photos) and 0.23 (8 synthetic faces at 80-430 px).
- Anything else — the exception switched off, no keeper, no recogniser, a face too small or
  unsure, an error while recognising — means the face is blurred, as before 0.10.0.

Blocking, CPU-bound code: called from the live filter's and the pipeline's worker threads.
"""

import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import cv2
import numpy as np

from app.processing.faces import Box, blur_region

EMBEDDING_DIM = 128  # SFace


@dataclass(frozen=True, slots=True)
class KeeperRule:
    min_cosine: float = 0.50
    min_matches: int = 2
    min_face_px: int = 60
    min_face_score: float = 0.8

    def eligible(self, face: Box) -> bool:
        """Big and sure enough to be compared at all. Smaller or unsure faces are blurred."""
        return (
            face.landmarks is not None
            and len(face.landmarks) == 10
            and face.w >= self.min_face_px
            and face.score is not None
            and face.score >= self.min_face_score
        )


class FaceRecognizer(Protocol):
    name: str

    def embed(self, image_bgr: np.ndarray, face: Box) -> np.ndarray:
        """L2-normalised embedding of that face (needs `face.landmarks`). Raises on failure."""
        ...


class SFaceRecognizer:
    """OpenCV SFace (`cv2.FaceRecognizerSF`): aligns the face from YuNet's 5 landmarks to a
    112x112 crop and returns a 128-value feature."""

    name = "sface_2021dec"

    def __init__(self, model_path: Path) -> None:
        if not model_path.is_file():
            raise FileNotFoundError(f"SFace model not found: {model_path}")
        self._model = cv2.FaceRecognizerSF.create(str(model_path), "")
        self._lock = threading.Lock()  # one cv2 model must not run in two threads at once

    def embed(self, image_bgr: np.ndarray, face: Box) -> np.ndarray:
        if face.landmarks is None:
            raise ValueError("face has no landmarks")
        row = np.array(
            [face.x, face.y, face.w, face.h, *face.landmarks, face.score or 0.0], np.float32
        )
        with self._lock:
            crop = self._model.alignCrop(image_bgr, row)
            feature = self._model.feature(crop).flatten().astype(np.float32)
        norm = float(np.linalg.norm(feature))
        if not norm:
            raise ValueError("empty face feature")
        return feature / norm


@dataclass(frozen=True, slots=True)
class Keeper:
    """The enrolled keeper as the gate uses it: name, normalised embeddings (N x 128) and
    whether the exception is switched on."""

    name: str
    embeddings: np.ndarray
    enabled: bool = False


@dataclass(frozen=True, slots=True)
class KeeperMatch:
    face: Box
    matches: int  # enrolled faces at or above min_cosine
    best: float  # best cosine — about the keeper only (recorded in the pipeline's events)


@dataclass(frozen=True, slots=True)
class Split:
    keeper: tuple[KeeperMatch, ...]  # stay unblurred
    others: tuple[Box, ...]  # blurred

    @property
    def keeper_faces(self) -> list[Box]:
        return [m.face for m in self.keeper]


class KeeperGate:
    """Holds the current keeper (or none) and applies the rule. Thread-safe: the keeper is an
    immutable snapshot replaced in one assignment; `split` reads it once per picture."""

    def __init__(
        self,
        recognizer: FaceRecognizer | None,
        rule: KeeperRule,
        recheck=None,  # FaceDetector at the re-check threshold, for `model_copy`
        *,
        padding: float = 0.25,
        strength: float = 0.2,
        max_rounds: int = 2,
    ) -> None:
        self.recognizer = recognizer
        self.rule = rule
        self._recheck = recheck
        self._padding, self._strength, self._max_rounds = padding, strength, max_rounds
        self._keeper: Keeper | None = None

    def model_copy(self, jpeg: bytes, keeper_boxes: list[list[int]]) -> bytes:
        """A stored frame for a vision model: the keeper's face blurred too, then re-checked.
        Raises `ModelCopyError` when that is not possible (no re-check detector, a face left)."""
        if self._recheck is None:
            raise ModelCopyError("no re-check detector")
        return blur_boxes_in_jpeg(
            jpeg, keeper_boxes, self._strength, self._recheck, self._padding, self._max_rounds
        )

    @property
    def keeper(self) -> Keeper | None:
        return self._keeper

    @property
    def active(self) -> bool:
        keeper = self._keeper
        return self.recognizer is not None and keeper is not None and keeper.enabled

    @property
    def active_name(self) -> str | None:
        """The keeper's name while the exception is on, else None."""
        keeper = self._keeper
        return keeper.name if keeper is not None and self.active else None

    def set_keeper(self, keeper: Keeper | None) -> None:
        self._keeper = keeper

    def set_enabled(self, enabled: bool) -> None:
        keeper = self._keeper
        if keeper is not None:
            self._keeper = Keeper(keeper.name, keeper.embeddings, enabled)

    def split(self, image_bgr: np.ndarray, faces: Sequence[Box]) -> Split:
        """Which of these faces (found in THIS image) are the keeper. Never raises: on any
        error every face is blurred."""
        keeper, recognizer, rule = self._keeper, self.recognizer, self.rule
        if keeper is None or not keeper.enabled or recognizer is None or not faces:
            return Split((), tuple(faces))
        found: list[KeeperMatch] = []
        others: list[Box] = []
        for face in faces:
            match = _compare(recognizer, rule, keeper, image_bgr, face)
            if match is None:
                others.append(face)
            else:
                found.append(match)
        return Split(tuple(found), tuple(others))


def _compare(
    recognizer: FaceRecognizer,
    rule: KeeperRule,
    keeper: Keeper,
    image_bgr: np.ndarray,
    face: Box,
) -> KeeperMatch | None:
    if not rule.eligible(face):
        return None
    try:
        embedding = recognizer.embed(image_bgr, face)  # in memory only
        cosines = keeper.embeddings @ embedding
    except Exception:
        return None  # cannot tell: blur
    finally:
        embedding = None
    matches = int(np.count_nonzero(cosines >= rule.min_cosine))
    if matches < min(rule.min_matches, len(cosines)):
        return None
    return KeeperMatch(face, matches, round(float(cosines.max()), 3))


class ModelCopyError(RuntimeError):
    """The copy for a vision model could not be made face-free: it must not be sent."""


def blur_boxes_in_jpeg(
    jpeg: bytes,
    boxes: list[list[int]],
    strength: float,
    recheck,  # FaceDetector at FACE_RECHECK_THRESHOLD
    padding: float,
    max_rounds: int,
) -> bytes:
    """The stored JPEG with these (already padded) boxes blurred — the keeper's face, before a
    stored frame is sent to a vision model. The new bytes get the pipeline's own re-check
    (decode, search at the re-check threshold, blur, at most `max_rounds`): re-encoding can
    make a face at the edge of detection show up again (measured Nov 30 on the wall photos).
    Raises when the picture cannot be made face-free: the caller must not send it then."""
    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ModelCopyError("stored JPEG cannot be decoded")
    for x, y, w, h in boxes:
        blur_region(image, Box(x, y, w, h), strength)
    params = [cv2.IMWRITE_JPEG_QUALITY, 90]
    rounds = 0
    while True:
        ok, encoded = cv2.imencode(".jpg", image, params)
        if not ok:
            raise ModelCopyError("JPEG encode failed")
        data = encoded.tobytes()
        final = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        found = recheck.detect(final)
        if not found:
            return data
        if rounds >= max_rounds:
            raise ModelCopyError("a face is still detectable in the copy for the model")
        rounds += 1
        for box in found:
            blur_region(final, box.padded(padding), strength)
        image = final


class EnrolmentError(ValueError):
    """A photo or the photo set cannot be used. `code` is returned by the API."""

    def __init__(self, code: str, message: str, photo: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.photo = photo


def enrolment_embeddings(
    recognizer: FaceRecognizer,
    detect,  # (image) -> list[Box] — YuNet at the production threshold
    images: Sequence[np.ndarray],
    rule: KeeperRule,
) -> np.ndarray:
    """N x 128 embeddings of the keeper, one per photo. Each photo must show exactly one face
    that passes `rule.eligible` (other, smaller faces are ignored), and every photo must match
    at least one other photo at `rule.min_cosine` — so the set is one person. The photos are
    not kept: the caller drops them."""
    embeddings = []
    for index, image in enumerate(images, start=1):
        faces = [face for face in detect(image) if rule.eligible(face)]
        if len(faces) != 1:
            raise EnrolmentError(
                "no_single_face",
                f"photo {index}: needs exactly one clear face at least {rule.min_face_px} px "
                f"wide (found {len(faces)})",
                index,
            )
        embeddings.append(recognizer.embed(image, faces[0]))
    matrix = np.stack(embeddings).astype(np.float32)
    cosines = matrix @ matrix.T
    np.fill_diagonal(cosines, -1.0)
    for index, row in enumerate(cosines, start=1):
        if float(row.max()) < rule.min_cosine:
            raise EnrolmentError(
                "not_same_person",
                f"photo {index} does not look like the other photos: use photos of one person",
                index,
            )
    return matrix

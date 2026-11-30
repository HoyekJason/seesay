"""Live privacy filter: every picture is face-blurred before it reaches a viewer or a vision
model (CLAUDE.md rule 3).

Two versions of each live picture exist, both in memory only:
- the ORIGINAL — used by local processing on this server (quality, OCR, objects, embedding,
  the storage pipeline). It never leaves the server.
- the BLURRED copy made here — the only one sent to dashboard viewers and the only one that
  may be sent to a vision model (Gemini, Ollama).

Same blur as for stored frames (processing/faces.py): faces found by YuNet at the stricter
re-check threshold, padded, plus the head area of every YOLO `person` box without a detected
face. There is no second re-check round here: nothing from this path is stored.

Keeper exception (0.10.0, processing/keeper.py): when it is on, a face recognised as the
enrolled keeper stays unblurred in the VIEWER copy. The copy that may go to a vision model
(`blur_with_model`) has the keeper's face blurred too: Gemini never receives a face; the
keeper's name goes to it as text instead.

Fail closed: if a detector is not loaded or raises, `blur` raises and the caller withholds the
picture — an unblurred picture is never shown.

Blocking, CPU-bound code: it runs on this filter's own single worker thread, so it can neither
block the event loop nor queue behind the storage pipeline.
"""

from concurrent.futures import ThreadPoolExecutor

import numpy as np
from av import VideoFrame

from app.core.config import Settings
from app.processing.faces import FrameDetections, blur_faces, blur_region
from app.processing.keeper import KeeperGate
from app.processing.loader import Detectors

MODELS_NOT_LOADED = "models_not_loaded"
DETECTION_FAILED = "detection_failed"


class PrivacyFilterError(RuntimeError):
    """The picture could not be blurred; it must be withheld. `reason` is one of the two
    constants above."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class LivePrivacyFilter:
    def __init__(
        self,
        settings: Settings,
        detectors: Detectors | None,
        keeper: KeeperGate | None = None,
    ) -> None:
        self._settings = settings
        self._detectors = detectors
        self._keeper = keeper  # None: everyone is blurred
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="live-blur")

    @property
    def available(self) -> bool:
        detectors = self._detectors
        return (
            detectors is not None
            and detectors.recheck is not None
            and detectors.persons is not None
        )

    def blur(self, frame: VideoFrame) -> tuple[VideoFrame, int, FrameDetections]:
        """Return (a NEW blurred frame, number of regions blurred, the boxes found in this
        picture). The input frame is not modified. Raises PrivacyFilterError when the picture
        cannot be blurred. The boxes may be reused by the storage pipeline for this same
        picture only."""
        detectors = self._detectors
        if detectors is None or detectors.recheck is None or detectors.persons is None:
            raise PrivacyFilterError(MODELS_NOT_LOADED)
        settings = self._settings
        try:
            # Still pictures arrive as bgr24 frames: to_ndarray() needs no conversion, so the
            # frame's cached scaler (shared with other threads) is not touched.
            image = frame.to_ndarray() if frame.format.name == "bgr24" else None
            if image is None:
                raise ValueError(f"unexpected frame format {frame.format.name}")
            faces = detectors.recheck.detect(image)
            split = self._keeper.split(image, faces) if self._keeper is not None else None
            keep = split.keeper_faces if split is not None else []
            to_blur = list(split.others) if split is not None else faces
            # One YOLO inference, all classes: persons for the head-area blur, everything
            # for the frame's object list (no second inference in the pipeline).
            objects = detectors.persons.detect(image)
            persons = [d.box for d in objects if d.label == "person"]
            blurred, regions = blur_faces(
                image,
                to_blur,
                persons,
                padding=settings.face_box_padding,
                head_fraction=settings.person_head_fraction,
                strength=settings.face_blur_strength,
                head_rule=settings.head_rule,
                keep=keep,
            )
            found = FrameDetections(
                faces=tuple(faces),
                persons=tuple(persons),
                width=frame.width,
                height=frame.height,
                objects=tuple(objects),
                keeper=tuple(keep),
            )
            out = VideoFrame.from_ndarray(np.ascontiguousarray(blurred), format="bgr24")
            return out, regions, found
        except PrivacyFilterError:
            raise
        except Exception as exc:
            raise PrivacyFilterError(DETECTION_FAILED) from exc

    def blur_with_model(
        self, frame: VideoFrame
    ) -> tuple[VideoFrame, VideoFrame, int, FrameDetections]:
        """(viewer copy, vision-model copy, regions blurred, boxes). The model copy is the
        viewer copy with the keeper's faces blurred too — the same object when no keeper face
        was left unblurred."""
        view, regions, found = self.blur(frame)
        if not found.keeper:
            return view, view, regions, found
        try:
            image = view.to_ndarray().copy()  # never draw on the viewer copy itself
            for face in found.keeper:
                blur_region(
                    image,
                    face.padded(self._settings.face_box_padding),
                    self._settings.face_blur_strength,
                )
            model = VideoFrame.from_ndarray(np.ascontiguousarray(image), format="bgr24")
        except Exception as exc:
            raise PrivacyFilterError(DETECTION_FAILED) from exc
        return view, model, regions, found

    def shutdown(self) -> None:
        self.executor.shutdown(wait=False, cancel_futures=True)

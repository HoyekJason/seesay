"""VisionLLM interface: answer a question from a few BLURRED frames and their text and labels.

Privacy (rule 3): a provider may only receive `BlurredJpeg` images. There are exactly two ways
to make one — `from_stored` (stored frames are always face-blurred) and `from_live_blurred`
(the output of the live privacy filter, `StreamManager.latest_blurred_frame()`). Providers
check the type and refuse anything else.
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID


class BlurredJpeg(bytes):
    """JPEG bytes that are known to be face-blurred. Make one only with the two constructors."""

    @classmethod
    def from_stored(cls, jpeg: bytes) -> "BlurredJpeg":
        """A stored frame: `FramePipeline` writes only blurred images."""
        return cls(jpeg)

    @classmethod
    def from_live_blurred(cls, jpeg: bytes) -> "BlurredJpeg":
        """Encoded from `StreamManager.latest_blurred_frame()` (the live privacy filter)."""
        return cls(jpeg)


@dataclass(frozen=True, slots=True)
class TextLine:
    text: str
    confidence: float


@dataclass(frozen=True, slots=True)
class Evidence:
    """One frame given to the model: its blurred image and what is known about it."""

    image: BlurredJpeg
    kind: Literal["live", "stored"]
    captured_at: datetime
    age_s: float
    frame_id: UUID | None = None  # None for the live picture (never stored)
    texts: tuple[TextLine, ...] = ()
    labels: tuple[str, ...] = ()
    score: dict | None = None  # search score parts (stored frames)
    rank: int = 1


@dataclass(frozen=True, slots=True)
class Context:
    intent: Literal["now", "past"]
    weak_evidence: bool  # low search score / low OCR confidence: must say "I'm not sure"
    extra: dict = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Answer:
    text: str
    uncertain: bool
    provider: str
    model: str | None
    ok: bool = True
    error: str | None = None  # error type when ok is False ("timeout", "rate_limited", ...)
    requested: bool = False  # a request was sent to a quota-limited service


class VisionLLM(Protocol):
    name: str
    model: str | None
    quota_limited: bool  # True: every request counts against a per-minute / per-day quota

    async def answer(
        self,
        question: str,
        language: str,
        frames: list[Evidence],
        context: Context,
        timeout_s: float | None = None,
    ) -> Answer:
        """`timeout_s` shortens the provider's own timeout (the one retry after a 503 only gets
        the time that is left). Never raises: a failure is an `Answer` with ok=False (the caller
        then gives the honest "I can't answer right now")."""
        ...


def check_blurred(frames: list[Evidence]) -> None:
    for frame in frames:
        if not isinstance(frame.image, BlurredJpeg):
            raise TypeError("only BlurredJpeg images may be sent to a vision model (rule 3)")

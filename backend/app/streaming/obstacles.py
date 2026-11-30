"""Obstacle warnings (0.11.0): a short spoken warning when a hazard is close or approaching.

Uses the live privacy filter's own YOLO result for each live picture (`FrameDetections.objects`)
— no second inference. A class from OBSTACLE_CLASSES warns when its largest box in the picture:

- covers at least OBSTACLE_MIN_AREA (15 %) of the frame with its centre in the middle third of
  the width ("close"), or
- grew by at least OBSTACLE_MIN_GROWTH (30 %) in area compared with the picture
  OBSTACLE_GROWTH_PICTURES (3) pictures earlier, the class being seen in every picture in between
  ("approaching") — only once the box already covers at least OBSTACLE_APPROACH_MIN_AREA (5 %)
  of the frame, so a small, distant box that jitters does not count.

A box counts from OBJECT_STORE_CONFIDENCE (0.4) up, the threshold the rest of the server uses for
"an object is there". Each class then waits OBSTACLE_COOLDOWN_S (8 s) before it can warn again.

The phrases (English, French, Arabic) pass through the safety filter (assistant/safety.py) like
every answer: they say what is there, never that something is safe. The phone speaks the one in
its language, and never during an answer.
"""

import time
from collections import deque
from dataclasses import dataclass
from typing import Any

from app.assistant.safety import filter_answer
from app.processing.faces import Detection, FrameDetections

# (English noun, French noun phrase, Arabic noun, Arabic verb form "is coming closer")
_NAMES: dict[str, tuple[str, str, str, str]] = {
    "person": ("Person", "Une personne", "شخص", "يقترب"),
    "car": ("Car", "Une voiture", "سيارة", "تقترب"),
    "bicycle": ("Bicycle", "Un vélo", "دراجة", "تقترب"),
    "motorcycle": ("Motorcycle", "Une moto", "دراجة نارية", "تقترب"),
    "bus": ("Bus", "Un bus", "حافلة", "تقترب"),
    "truck": ("Truck", "Un camion", "شاحنة", "تقترب"),
    "chair": ("Chair", "Une chaise", "كرسي", "يقترب"),
    "bench": ("Bench", "Un banc", "مقعد", "يقترب"),
    "dog": ("Dog", "Un chien", "كلب", "يقترب"),
    # From YOLO-World on keyframes (0.13.0)
    "door": ("Door", "Une porte", "باب", "يقترب"),
    "stairs": ("Stairs", "Un escalier", "درج", "يقترب"),
    "pole": ("Pole", "Un poteau", "عمود", "يقترب"),
}


# Lebanese (0.13.2): (noun, "is coming closer"); the phone uses it with the Lebanese style.
_LEBANESE: dict[str, tuple[str, str]] = {
    "person": ("في حدا", "عم يقرّب"),
    "car": ("سيارة", "عم تقرّب"),
    "bicycle": ("بيسكلات", "عم تقرّب"),
    "motorcycle": ("موتو", "عم يقرّب"),
    "bus": ("باص", "عم يقرّب"),
    "truck": ("كميون", "عم يقرّب"),
    "chair": ("كرسي", "عم يقرّب"),
    "bench": ("مقعد", "عم يقرّب"),
    "dog": ("كلب", "عم يقرّب"),
    "door": ("باب", "عم يقرّب"),
    "stairs": ("درج", "عم يقرّب"),
    "pole": ("عمود", "عم يقرّب"),
}


def phrases(label: str, reason: str) -> dict[str, str]:
    """The short spoken warning in each language (and "ar-lb", Lebanese), after the safety
    filter."""
    en, fr, ar, ar_verb = _NAMES.get(label, (label.capitalize(), label, label, "يقترب"))
    lb, lb_verb = _LEBANESE.get(label, (ar, "عم يقرّب"))
    if reason == "close":
        texts = {
            "en": f"{en} ahead.",
            "fr": f"{fr} devant vous.",
            "ar": f"{ar} أمامك.",
            "ar-lb": f"{lb} قدامك.",
        }
    else:
        texts = {
            "en": f"{en} coming closer.",
            "fr": f"{fr} se rapproche.",
            "ar": f"{ar} {ar_verb}.",
            "ar-lb": f"{lb} {lb_verb}.",
        }
    return {lang: filter_answer(text, lang).text for lang, text in texts.items()}


@dataclass(frozen=True, slots=True)
class ObstacleRule:
    classes: frozenset[str]
    min_confidence: float = 0.4
    min_area: float = 0.15  # fraction of the frame
    min_growth: float = 0.30  # area growth over `growth_pictures`
    growth_pictures: int = 3
    approach_min_area: float = 0.05  # "approaching" only from this size (fraction of the frame)
    cooldown_s: float = 8.0


@dataclass(frozen=True, slots=True)
class Warning:
    label: str
    reason: str  # close | approaching
    area: float  # fraction of the frame, rounded
    growth: float | None  # area ratio - 1 over the growth window, rounded
    box: tuple[int, int, int, int]
    phrases: dict[str, str]

    def event(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "reason": self.reason,
            "area": self.area,
            "growth": self.growth,
            "box": list(self.box),
            "phrases": self.phrases,
        }


class ObstacleMonitor:
    """Called once per live picture, in order. Keeps per-class area history and cooldowns in
    memory; `reset` when a new stream starts."""

    def __init__(self, rule: ObstacleRule, clock=time.monotonic) -> None:
        self.rule = rule
        self._clock = clock
        self._history: dict[str, deque[float | None]] = {}
        self._last_warned: dict[str, float] = {}
        self.recent: deque[dict[str, Any]] = deque(maxlen=10)

    def reset(self) -> None:
        self._history.clear()
        self._last_warned.clear()

    def observe(self, found: FrameDetections) -> list[Warning]:
        rule = self.rule
        frame_area = found.width * found.height
        if frame_area <= 0:
            return []
        largest: dict[str, Detection] = {}
        for item in found.objects:
            if item.label in rule.classes and item.confidence >= rule.min_confidence:
                best = largest.get(item.label)
                if best is None or item.box.area > best.box.area:
                    largest[item.label] = item
        now = self._clock()
        warnings: list[Warning] = []
        for label in rule.classes:
            history = self._history.setdefault(label, deque(maxlen=rule.growth_pictures + 1))
            item = largest.get(label)
            area = item.box.area / frame_area if item is not None else None
            history.append(area)
            if item is None or area is None:
                continue
            reason, growth = None, None
            cx = item.box.x + item.box.w / 2
            if area >= rule.min_area and found.width / 3 <= cx <= 2 * found.width / 3:
                reason = "close"
            if (
                area >= rule.approach_min_area
                and len(history) == history.maxlen
                and all(a is not None for a in history)
            ):
                first = history[0]
                if first and area / first - 1 >= rule.min_growth:
                    growth = round(area / first - 1, 2)
                    reason = reason or "approaching"
            if reason is None:
                continue
            if now - self._last_warned.get(label, float("-inf")) < rule.cooldown_s:
                continue
            self._last_warned[label] = now
            box = item.box
            warnings.append(
                Warning(
                    label,
                    reason,
                    round(area, 3),
                    growth,
                    (box.x, box.y, box.w, box.h),
                    phrases(label, reason),
                )
            )
        return warnings

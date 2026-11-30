"""Obstacle warnings (0.11.0): the rule, the cooldown, the phrases and where warnings go."""

import asyncio
from typing import Any

import pytest

from app.assistant.safety import claims_safety
from app.core.events import EventBus
from app.processing.faces import Box, Detection, FrameDetections
from app.streaming.obstacles import _NAMES, ObstacleMonitor, ObstacleRule, phrases
from app.streaming.phone_settings import REPORTED_KEYS, PhoneSettingsHub

W, H = 1280, 720
CLASSES = frozenset(_NAMES)


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def frame(*objects: Detection) -> FrameDetections:
    return FrameDetections(faces=(), persons=(), width=W, height=H, objects=objects)


def det(label: str, area: float, cx: float = 0.5, confidence: float = 0.8) -> Detection:
    """A box covering `area` of the frame, centred at `cx` of the width."""
    side_w = round((area * W * H * 16 / 9) ** 0.5)
    side_h = round(area * W * H / side_w)
    return Detection(label, confidence, Box(round(cx * W - side_w / 2), 100, side_w, side_h))


def monitor(**overrides: Any) -> tuple[ObstacleMonitor, Clock]:
    clock = Clock()
    return ObstacleMonitor(ObstacleRule(classes=CLASSES, **overrides), clock), clock


def test_a_large_hazard_in_the_middle_third_warns_close() -> None:
    m, _ = monitor()
    [warning] = m.observe(frame(det("car", 0.20)))
    assert warning.label == "car" and warning.reason == "close"
    assert warning.phrases == {
        "en": "Car ahead.",
        "fr": "Une voiture devant vous.",
        "ar": "سيارة أمامك.",
        "ar-lb": "سيارة قدامك.",
    }


@pytest.mark.parametrize(
    "item",
    [
        det("car", 0.14),  # below 15 %
        det("car", 0.20, cx=0.2),  # left third
        det("car", 0.20, cx=0.8),  # right third
        det("car", 0.20, confidence=0.39),  # below OBJECT_STORE_CONFIDENCE
        det("cup", 0.50),  # not a hazard class
    ],
    ids=["small", "left", "right", "unsure", "not_hazard"],
)
def test_no_warning_outside_the_rule(item: Detection) -> None:
    m, _ = monitor()
    assert m.observe(frame(item)) == []


def test_a_box_that_grew_30_percent_over_3_pictures_warns_approaching() -> None:
    m, _ = monitor()
    for area in (0.060, 0.066, 0.072):  # off-centre so "close" cannot apply
        assert m.observe(frame(det("person", area, cx=0.1))) == []
    [warning] = m.observe(frame(det("person", 0.081, cx=0.1)))  # +35 % on 3 pictures ago
    assert warning.reason == "approaching" and warning.growth == pytest.approx(0.35, abs=0.02)
    assert warning.phrases["en"] == "Person coming closer."
    assert warning.phrases["ar"] == "شخص يقترب."


def test_growth_below_30_percent_or_with_a_gap_does_not_warn() -> None:
    m, _ = monitor()
    for area in (0.060, 0.063, 0.066, 0.075):  # +25 %
        assert m.observe(frame(det("dog", area, cx=0.1))) == []
    m, _ = monitor()
    assert m.observe(frame(det("dog", 0.06, cx=0.1))) == []
    assert m.observe(frame()) == []  # not seen in one picture: the history is broken
    assert m.observe(frame(det("dog", 0.08, cx=0.1))) == []
    assert m.observe(frame(det("dog", 0.10, cx=0.1))) == []


def test_a_small_distant_box_that_grows_does_not_count_as_approaching() -> None:
    m, _ = monitor()
    for area in (0.010, 0.012, 0.014):
        assert m.observe(frame(det("car", area, cx=0.1))) == []
    assert m.observe(frame(det("car", 0.049, cx=0.1))) == []  # +390 %, but under 5 % of the frame
    m, _ = monitor()
    for area in (0.030, 0.035, 0.040):
        m.observe(frame(det("car", area, cx=0.1)))
    [warning] = m.observe(frame(det("car", 0.052, cx=0.1)))  # over 5 %: counts
    assert warning.reason == "approaching"


def test_cooldown_is_8_seconds_per_class() -> None:
    m, clock = monitor()
    assert len(m.observe(frame(det("car", 0.2)))) == 1
    clock.now = 7.9
    assert m.observe(frame(det("car", 0.2))) == []
    # another class is not held back by the car's cooldown
    assert [w.label for w in m.observe(frame(det("car", 0.2), det("bus", 0.3)))] == ["bus"]
    clock.now = 8.0
    assert [w.label for w in m.observe(frame(det("car", 0.2)))] == ["car"]


def test_reset_forgets_history_and_cooldown() -> None:
    m, _ = monitor()
    assert m.observe(frame(det("car", 0.2)))
    m.reset()
    assert m.observe(frame(det("car", 0.2)))


@pytest.mark.parametrize("label", sorted(_NAMES))
@pytest.mark.parametrize("reason", ["close", "approaching"])
def test_every_phrase_passes_the_safety_filter_unchanged(label: str, reason: str) -> None:
    texts = phrases(label, reason)
    assert set(texts) == {"en", "fr", "ar", "ar-lb"}
    for language, text in texts.items():
        assert not claims_safety(text), (language, text)
        assert 0 < len(text) <= 40, text  # short


def test_obstacle_warnings_can_be_switched_from_the_dashboard() -> None:
    assert "obstacleWarnings" in REPORTED_KEYS


def test_the_phone_gets_the_warning_and_a_missing_phone_is_not_an_error() -> None:
    hub = PhoneSettingsHub(EventBus())
    sent: list[dict] = []

    async def send(message: dict) -> None:
        sent.append(message)

    async def run() -> None:
        await hub.notify({"type": "obstacle.warning"})  # nobody connected: ignored
        hub.attach(object(), send)
        await hub.notify({"type": "obstacle.warning", "label": "car"})

    asyncio.run(run())
    assert sent == [{"type": "obstacle.warning", "label": "car"}]


def test_the_manager_publishes_the_event_and_forwards_it_to_the_phone() -> None:
    from types import SimpleNamespace

    from app.core.config import Settings
    from app.streaming.manager import StreamManager

    async def run() -> tuple[list, list]:
        bus = EventBus()
        manager = StreamManager(Settings(_env_file=None, models_dir="models/none"), bus)
        to_phone: list[dict] = []

        async def on_obstacle(message: dict) -> None:
            to_phone.append(message)

        manager.on_obstacle = on_obstacle
        async with bus.subscribe() as queue:
            manager._warn_obstacles(SimpleNamespace(session_id="s1"), frame(det("car", 0.2)))
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            events = [queue.get_nowait() for _ in range(queue.qsize())]
        await manager.shutdown()
        return events, to_phone

    events, to_phone = asyncio.run(run())
    assert [e["type"] for e in events] == ["obstacle.warning"]
    assert events[0]["label"] == "car" and events[0]["session_id"] == "s1"
    assert to_phone and to_phone[0]["type"] == "obstacle.warning"
    assert to_phone[0]["phrases"]["fr"] == "Une voiture devant vous."

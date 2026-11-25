"""Every blurred region records which detector caused it (pipeline_events detail), so false
blurs can be traced: face (YuNet score), person head-area backup (YOLO confidence and box) or
the re-check on the stored JPEG."""

import asyncio

from app.processing.faces import Box, describe_regions
from tests.processing.helpers import (
    FakeFaces,
    FakePersons,
    FakeRecheck,
    frame_input,
    make_pipeline,
)

FACE = Box(500, 200, 160, 200, score=0.87)
PERSON_WITH_FACE = Box(450, 150, 300, 560, score=0.9)
NO_FACE = Box(700, 250, 300, 400, score=0.82)  # a person box with no face inside, off the edges


def test_regions_are_described_with_their_source_and_score() -> None:
    items, skipped = describe_regions(
        [FACE], [PERSON_WITH_FACE, NO_FACE], padding=0.25, head_fraction=0.3
    )
    assert skipped == []  # no image size given: the hand-at-edge rule is not applied
    assert items == [
        {
            "source": "face",
            "score": 0.87,
            "face_box": [500, 200, 160, 200],
            "box": [460, 150, 240, 300],
        },
        {
            "source": "person_head",
            "person_confidence": 0.82,
            "person_box": [700, 250, 300, 400],
            "box": [700, 250, 300, 120],
        },
    ]  # the person box that contains the face gets no head blur


def test_the_pipeline_records_each_region_in_the_blur_and_recheck_events() -> None:
    late = Box(100, 100, 40, 50, score=0.31)
    pipeline, _, sink, _ = make_pipeline(
        faces=FakeFaces([FACE]),
        persons=FakePersons([NO_FACE]),
        recheck=FakeRecheck([[late]]),
    )
    assert asyncio.run(pipeline.ingest(frame_input())).stored
    blur = next(e for e in sink.events if e.step == "blur")
    assert blur.detail["regions"] == 2 and blur.detail["boxes_from"] == "pipeline"
    assert blur.detail["image"] == [1280, 720]
    assert [i["source"] for i in blur.detail["items"]] == ["face", "person_head"]
    assert blur.detail["items"][1]["person_confidence"] == 0.82  # the box carries YOLO confidence
    recheck = next(e for e in sink.events if e.step == "recheck")
    assert recheck.detail["items"] == [
        {"source": "recheck", "round": 1, "score": 0.31, "face_box": [100, 100, 40, 50]}
    ]


def test_scores_do_not_change_box_equality() -> None:
    assert Box(1, 2, 3, 4, score=0.5) == Box(1, 2, 3, 4)

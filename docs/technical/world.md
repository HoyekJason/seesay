# Doors, stairs and paper — YOLO-World on keyframes (0.13.0)

Diagram: `docs/diagrams/world.md`. **Off by default** (`WORLD_DETECTION_ENABLED=false`): with
the switch off nothing is loaded and nothing changes. `/api/system/status` and the dashboard's
status panel ("Doors / stairs") say whether it is on and running.

## Model

- Ultralytics YOLO-World v2 small (`yolov8s-worldv2.pt`, 25.9 MB, github.com/ultralytics/assets)
  — the smallest size Ultralytics publishes.
- **Vocabulary set offline** (`models/make_world_model.py` → `yolov8s-worldv2-seesay.pt`,
  25.8 MB). Ultralytics' `set_classes` would build OpenAI CLIP ViT-B/32 (a 338 MB download and
  the `clip` package). The same OpenAI weights are already here for search
  (`models/weights/clip-ViT-B-32`), so the class vectors are computed with them and written
  where `set_classes` puts them. Checked: for the 80 COCO names the model ships with, our
  vectors equal its own (cosine 1.0000). No CLIP text encoder loads at runtime.
- **Wordings per label** (Jason, Nov 30), because the small model scores some plain names near
  zero: door = "door", "wooden door", "front door"; stairs = "steps", "staircase", "stairs";
  paper = "sheet of paper", "document"; plus "pole" and "sign". A label counts at confidence
  ≥ 0.2 (`WORLD_MIN_CONFIDENCE`); wordings of one label are merged.
- **Background prompts, never reported:** wall, window, floor, ceiling, table, tree. The small
  model's scores depend on the whole vocabulary: with them "wooden door" rose from 0.16 to
  0.62 and "steps" from 0 to 0.43, the plain wall stayed at 0.11.

## Measured on test photos (Nov 30)

8 openly licensed Wikimedia Commons photos (`backend/tests/fixtures/world/`, git-ignored,
credits in `CREDITS.md`; one stairs photo was dropped because a person was visible) and the
office scene photos.

| Photo | Best score | Counts (≥ 0.2) |
|---|---|---|
| wooden door, near / far | 0.62 / 0.24 | yes / yes |
| stairs down (1 photo) | 0.21 | yes |
| stairs up (2 photos) | 0.25 / 0.43 | yes |
| plain wall | 0.11 | no (as required) |
| paper (letter, card) | — / 0.17 | **no** |
| office glass doors (3 photos) | ≤ 0.06 | **no** |

**Keyframe age — the trade-off (iPhone test, Dec 1):** on the office PC a keyframe is 2.5-3.5 s
old when YOLO-World has finished with it (storage pipeline ~1.4 s + detection ~1.2 s + up to
1 s until the next sample). With the first limit of 2 s every door / stairs warning was dropped
(logged: "keyframe warning door dropped: 3.4 s old"). The limit is now **4 s**
(`WORLD_WARNING_MAX_AGE_S=4`): **on this CPU a door or stairs warning can be up to 4 s old** —
at walking pace (~1.2 m/s) the door may then be up to ~5 m closer than the warning implies. On
a GPU the same steps are expected to take under 1 s (not measured yet: the GPU laptop is not
set up). The live obstacle warnings (person, car, chair, ...) are not affected: they come from
every live picture and are never older than the picture itself.

**Known limits:** glass doors are not detected (Gemini answers about them when asked); paper is
not found on these photos; open and closed doors are not told apart (Gemini does that). The next
step to try is **YOLOE-11s** (27.8 MB; not tried — setting its vocabulary needs its 600 MB
MobileCLIP text encoder once).

## Where it runs

- Only on **stored keyframes** (about once a second), on the **stored, face-blurred** JPEG,
  never on live pictures. Queue of **one**: a newer keyframe replaces one still waiting
  (`world_skipped`).
- Labels go to `detected_objects` with `source = 'world'` (migration `0010`); a text search for
  "door", "stairs", "paper" matches them (the COCO pipeline's own labels stay a filter only).
- **Warnings:** door, stairs and pole use Part 1's rules (≥ 15 % of the frame in the middle
  third, or ≥ 30 % growth over 3 pictures from 5 % of the frame, 8 s cooldown per class) in
  their own monitor. Phrases: "Door ahead." / "Une porte devant vous." / "باب أمامك.", "Stairs
  ahead." / "Un escalier devant vous." / "درج أمامك.", "Pole ahead." / "Un poteau devant
  vous." / "عمود أمامك." and the "coming closer" forms — all pass the safety filter. The event
  says `source: "keyframe"` and `age_s`; a keyframe older than 4 s (`WORLD_WARNING_MAX_AGE_S`,
  see the trade-off above) does not warn. Paper and sign never warn.

## Performance (simulated phone, 60 s at 2 pictures/s, the 8 Commons photos)

`python -m scripts.publish_stills --seconds 60 --fps 2 --images tests/fixtures/world`

| | Before (0.12.0) | In the server process | Own process, 1 thread |
|---|---|---|---|
| live blur median / p95 | 327 / **592 ms** | 723 / **1572 ms** (+166 %) | 709 / **2242 ms** (+279 %) |
| dashboard viewer | 1.97 fps | 1.18 fps | 1.08 fps |
| backend CPU (server process, all cores) | 47.5 % | 46.8 % | 24.2 % (+ the child) |
| YOLO-World per keyframe (median) | — | 739 ms | 890 ms |
| OCR enrichment worker busy | 130 % | 148 % | 153 % |

- **In the server process** YOLO-World shared the 2 torch threads (`PROCESSING_THREADS`) with
  the live filter's YOLO.
- **In its own process** (`WORLD_SEPARATE_PROCESS=true`, the default; `OMP/MKL/OPENBLAS = 1`,
  `torch.set_num_threads(1)` set again after Ultralytics loads — it resets them — and checked:
  the child reports 1 thread) it was worse. This office PC has **4 physical cores** (8
  logical): "47 % of all cores" was already about 3.8 logical cores, OCR alone keeps 1.5 busy,
  and a ninth busy thread shares a physical core with the live filter. There was no idle core
  to use. The worker is also paused while a question is answered (like OCR).
- Both runs are far over the +30 % limit, so **`WORLD_DETECTION_ENABLED=false`** stays the
  default. To try: the GPU laptop (`DEVICE=cuda`), or YOLO-World only while OCR is idle.

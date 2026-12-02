# Obstacle warnings (0.11.0)

The phone plays a short sound and says a phrase when a hazard is close in front of the user or
coming closer. It is a helper, not a replacement for a cane or a guide dog. Diagram:
`docs/diagrams/obstacles.md`.

## Rule (server, `streaming/obstacles.py`)

The input is the live privacy filter's own YOLO result for each live picture (about 2 per
second). There is no second inference.

- **Classes** (`OBSTACLE_CLASSES`): person, car, bicycle, motorcycle, bus, truck, chair, bench,
  dog.
- A box counts from `OBJECT_STORE_CONFIDENCE` (0.4) up, the server's usual threshold for "an
  object is there". Only the largest box of each class in a picture is used.
- **close:** the box covers at least `OBSTACLE_MIN_AREA` (15 %) of the frame, and its centre is
  in the middle third of the width.
- **approaching:** the box's area grew by at least `OBSTACLE_MIN_GROWTH` (30 %) compared with
  `OBSTACLE_GROWTH_PICTURES` (3) pictures earlier. The class must be seen in every picture in
  between, or the history restarts. It counts only once the box already covers at least
  `OBSTACLE_APPROACH_MIN_AREA` (5 %) of the frame (Jason, Nov 30), so a small, distant box
  that jitters does not count.
- **Cooldown:** `OBSTACLE_COOLDOWN_S` (8 s) per class, whatever the reason. Other classes are
  not held back. A new stream resets the history and the cooldowns.

## Messages

- `obstacle.warning` on `/ws/events` (dashboards) and on the phone's `WS /ws/publish`:
  `{label, reason: close|approaching, area, growth, box, phrases: {en, fr, ar}, session_id}`.
- `GET /api/obstacles/recent`: the last 10 warnings (memory only).

The phrases are fixed, e.g. "Car ahead." / "Une voiture devant vous." / "سيارة أمامك.", and
"Person coming closer." / "Une personne se rapproche." / "شخص يقترب.". They go through the
safety filter, and a test checks that every one passes unchanged.

## Phone

- Settings → Warnings → **Obstacle warnings** (on by default). It is reported to the dashboard
  and can be changed from its Phone settings panel.
- A warning is dropped, not queued, while a question is listened to, thought about or answered,
  and during an SOS. It is about "now", so saying it late is useless.
- When a warning is said: the `obstacle` sound (three bright beeps), then the phrase in the
  app's language. VoiceOver reads it when VoiceOver is running; otherwise the phone's own voice
  says it (rate and volume from Settings). A new question stops it.

## Known limits

- The growth rule starts at 5 % of the frame; below that, a growing box is ignored. Tune
  `OBSTACLE_MIN_GROWTH` and `OBSTACLE_APPROACH_MIN_AREA` with real walks.
- YOLO sees the classes it was trained on. A wall, a step, a pole or a hole gives no warning.
- Verified on the iPhone (Dec 2, 0.13.4, e954831): chair, person and door warnings are spoken
  and the thinking tone plays. **Known limit:** with several obstacles close together the
  warnings come one after another with some delay — the phone says one at a time, holds one
  waiting warning (dropped when older than 2 s) and waits until the iPhone's voice is silent
  before the next beep — and a phrase is occasionally cut off a little. iOS speech
  (`expo-speech`) sometimes stops a phrase without reporting its end; the phone then clears it
  after at most 3 s (`mobile/src/lib/warningSpeaker.ts`). Accepted for the demo.
- YOLO-World door / stairs / pole warnings need `WORLD_DETECTION_ENABLED=true`, which is off by
  default (CPU cost, `docs/technical/world.md`).

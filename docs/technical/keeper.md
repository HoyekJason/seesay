# Keeper exception (0.10.0)

Requested by the course instructor. One enrolled, consenting person, called the keeper, may stay
unblurred. Everyone else is blurred exactly as before. The exception is **off by default**.
Diagram: `docs/diagrams/keeper.md`.

## What is stored, and what is not

| Data | Stored? |
|---|---|
| Keeper's name, consent time, exception on/off | yes, table `keepers` (at most one row) |
| One SFace embedding (128 values) per enrolment photo | yes, table `keeper_embeddings` |
| Enrolment photos | **never**: decoded in memory, dropped after the embeddings are computed |
| Embedding of any face seen by the camera | **never**: computed in memory, compared, discarded |
| Frames showing the keeper unblurred | yes, like any frame (30 min retention), with `frames.keeper_visible` and the padded `frames.keeper_boxes` |

`processing/keeper.py` is the only module that computes a face embedding (a test enforces
this). `tests/api/test_keeper_db.py` checks the database after real frames were stored: only
`keeper_embeddings.embedding` has the size of a face embedding, and it holds only the keeper's
3 enrolment rows.

## The match rule

Model: OpenCV SFace (`face_recognition_sface_2021dec.onnx`, 38.7 MB, Apache-2.0). It is fed
by the existing YuNet detections: YuNet now keeps each face's 5 landmarks so SFace can align
the face.

A face is the keeper only if **all** of these hold:

- the YuNet score is at least **0.8** (`KEEPER_MIN_FACE_SCORE`);
- the face is at least **60 px** wide (`KEEPER_MIN_FACE_PX`);
- its cosine similarity is at least **0.50** (`KEEPER_MIN_COSINE`) against **at least 2** of
  the enrolled faces (`KEEPER_MIN_MATCHES`).

Every other case blurs the face as before 0.10.0: below the rule, exception off, no keeper,
SFace not loaded, an error while recognising.

**Why stricter than OpenCV's 0.363:** OpenCV picked 0.363 on LFW as a balance point between
false matches and missed matches. Here the two errors are not equal. A false match leaves a
stranger's face unblurred. A missed match only blurs the keeper. Requiring 2 enrolled faces
means one lucky match is not enough. The size and score limits keep small or unsure faces,
where SFace is unreliable, out of the comparison.

### Measured (Nov 30, office PC)

Enrolled from `10_02_32`, `10_02_39`, `10_02_48` (one large face each).

| Faces | Size | Best cosine | 2nd best |
|---|---|---|---|
| Keeper, 6 photos not enrolled | 72–209 px | 0.69–0.87 | 0.64–0.79 |
| Keeper looking down (`10_02_51`) | 95 px | **0.358** | 0.353 |
| Faces in the printed photos on the office wall, coworkers (19) | 9–25 px | ≤ 0.264 | ≤ 0.246 |
| 8 synthetic faces (AI-generated, not real people), alone and next to the keeper | 80–430 px | ≤ **0.229** | ≤ 0.185 |

There is a wide gap: 0.64 for the keeper against 0.26 for strangers. The keeper looking down
stays blurred, which is the safe direction. `10_02_29` and `10_02_59` are left out of every
test (coworkers may appear in them).

## Where the rule applies

1. **Live filter** (`streaming/live_blur.py`): the viewer copy keeps the keeper's face. A
   second copy, with the keeper's face blurred too, is the one `latest_blurred_frame()` returns
   for Gemini. `LatestFrame.keeper_seen` tells the assistant to add the name.
2. **Pipeline step 4** (`processing/pipeline.py`): decided on the ORIGINAL picture by the
   pipeline itself; the live filter's decision is not reused. The keeper's person box gets no
   head-area backup blur.
3. **Pipeline step 5, the re-check**: same rule on the decoded final JPEG. A face found there is
   left only if it is recognised as the keeper in those bytes. Otherwise it is blurred, or the
   frame is dropped after 2 rounds, as before.
4. **Stored frames sent to Gemini** (`BlurredJpeg.from_stored` + `KeeperGate.model_copy`): the
   `keeper_boxes` are blurred, and the new JPEG gets the same re-check (at most 2 rounds). If a
   face is still there, the frame is not sent.

**Answers:** when the keeper is recognised in a picture, the prompt adds
`Known person: "<name>"`. The system prompt allows naming only that person; everyone else is "a
person". With the exception off, nobody is named.

## API

```
GET    /api/keeper             {enrolled, name, photos, enrolled_at, exception_enabled, available}
POST   /api/keeper             multipart: name, consent=true, photos (3-5)  -> 201
PUT    /api/keeper/exception   {"enabled": bool}
DELETE /api/keeper             -> {deleted, frames_deleted}
```

Error codes: `consent_required`, `name_required`, `photo_count`, `photo_too_large`,
`bad_image`, `no_single_face` (each photo needs exactly one face that passes the size and score
limits; small faces on a wall are ignored), `not_same_person` (each photo must match another at
0.50), `keeper_exists` (409), `no_keeper` (409), `recognizer_unavailable` (503).

`DELETE` first empties the gate, so the next picture is fully blurred. It then deletes the
keeper and the embeddings, marks every `keeper_visible` frame deleted and runs the retention
step: objects first, then rows. A second pass 2 s later catches a frame that was being analysed
at that moment.

Event: `keeper.changed` on `/ws/events` (the dashboard reloads its panel).

## Known limits

- **No token, no protection:** the keeper endpoints follow the existing rule and need the token
  only when `API_TOKEN` is set. Without a token, anyone on the same network can enrol or delete
  the keeper (decided by Jason, Nov 30).
- **Re-check drops:** in `10_02_47`, with the keeper's face unblurred, the 0.3 re-check keeps
  finding faces in the printed group photos on the wall and drops the frame after 2 rounds.
  Nothing is stored, which is safe. The re-check stays as it is (decided Nov 25).
- **Face size:** at 640 × 480 a face is rarely 60 px wide; use 1280 × 720 on the phone for
  recognition.
- **Untested:** a real (not synthetic) stranger near the camera. Nothing has been tried on the
  iPhone yet.

## Migration

`0009` adds `keepers`, `keeper_embeddings`, `frames.keeper_visible`, `frames.keeper_boxes`.
To go back to the 0.9.3 demo schema (from `backend`):

```
.\.venv\Scripts\python.exe -m alembic downgrade 0008
```

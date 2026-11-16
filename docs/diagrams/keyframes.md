# Keyframes — diagrams

Technical notes: [../technical/keyframes.md](../technical/keyframes.md)

## From the live stream to a stored frame

```
 live stream (still pictures, see streaming.md)
    │ ORIGINAL frames, memory only                 live privacy filter
    ▼                                              (faces + persons found in each picture)
 LatestFrameGrabber                                        │ boxes kept with the exact frame object
    │                                                      │
    └────────────► ServerSampler, 1 per second ◄───────────┘
                     picks the newest analysed picture (or the newest one, without boxes,
                     when the filter lags more than 1.5 s)
                            │
                            ▼
                 FramePipeline.ingest(FrameInput)        ← the only code path that stores images
```

## Inside the pipeline (order fixed by rule 3)

```
 event loop                      analysis queue (1 worker thread, max 8 pending)
 ──────────                      ───────────────────────────────────────────────
 ingest() ── queue.run ───────►  1. original picture (memory only)
                                    quality on 640 px grey ──── bad / duplicate ─► rejected
                                 2. boxes: reused from the live filter (same picture)
                                           or own YuNet + YOLO ──── raises ─────► rejected
                                    blur: faces padded 25 % + head (top 30 %) of
                                          persons without a detected face
                                 3. encode blurred JPEG → decode those bytes → YuNet at 0.3
                                    found? blur + re-encode, check again (max 2 rounds)
                                    still found ───────────────────────────────► rejected
                                    thumbnail FROM the final image
              ◄── blurred bytes ──  (original dropped here)
 _store()  ── to_thread ──────►  SeaweedFS: frames/<session>/<id>.jpg, thumbs/<session>/<id>.jpg
 sink.save ───────────────────►  PostgreSQL: frames row (expires_at = now + 30 min)
                                             + pipeline_events (one per step)
                                 (database write fails → the two objects are deleted again)
 bus.publish("frame.stored" | "frame.rejected") ──► WS /ws/events ──► dashboard timeline
```

## Reading a stored frame

```
 dashboard (HTTPS)                    backend                              SeaweedFS (HTTP, private)
 GET /api/frames ───────────────────► frames WHERE status='active'
                                             AND expires_at > now
 <img src="/api/frames/{id}/thumb"> ► same visibility check ── get_object ──► thumbs/…jpg
                                      StreamingResponse, Cache-Control: no-store
```

## Retention (every 60 s)

```
 frames: active, expires_at <= now ──► status = 'deleted'            (hidden from the API already)
 frames: status = 'deleted'        ──► delete image + thumbnail in SeaweedFS
                                   ──► DELETE rows (pipeline_events.frame_id → NULL, timings kept)
                                   ──► event frames.expired (dashboard removes the thumbnails)
 interrupted between two steps?  rows stay 'deleted' and the next run finishes the job
```

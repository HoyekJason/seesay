# Keyframes — diagrams

Technical notes: [../technical/keyframes.md](../technical/keyframes.md)

## Two ways in, one pipeline

```
 hybrid (phone picks)                                   server_only (server picks)
 ────────────────────                                   ──────────────────────────
 camera <video>                                         live WebRTC track
    │ every 250 ms: ImageBitmap                            │ LatestFrameGrabber (memory only)
    ▼                                                      ▼
 Web Worker                                             ServerSampler, SERVER_SAMPLE_FPS
   640 px grey → blur, brightness, phash                   own scaler → BGR array
   too soon / dark / blurry / duplicate → drop             │
   kept → full-res JPEG                                    │
    │ POST /api/frames (image + metadata)                  │
    ▼                                                      ▼
 api/frames.py: session exists, image/jpeg, ≤ 2 MB         │
    └───────────────────────┬──────────────────────────────┘
                            ▼
                 FramePipeline.ingest(FrameInput)        ← the only code path that stores images
```

## Inside the pipeline (order fixed by rule 3)

```
 event loop                      analysis queue (1 worker thread, max 8 pending → 503)
 ──────────                      ─────────────────────────────────────────────────────
 ingest() ── queue.run ───────►  1. decode JPEG (original: memory only)
                                    quality on 640 px grey ──── bad ────────────► rejected
                                 2. YuNet faces (full res + 320 px pass) ─ raises ► rejected
                                    YOLO person boxes ───────────── raises ─────► rejected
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

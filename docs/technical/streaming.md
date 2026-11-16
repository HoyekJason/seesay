# Live stream (still pictures over WebSocket, WebRTC to viewers) — technical notes

Version 0.4.0 · Diagrams: [../diagrams/streaming.md](../diagrams/streaming.md) ·
Storage pipeline: [keyframes.md](keyframes.md) · Phone app: [../../mobile/README.md](../../mobile/README.md)

The phone app runs in Expo Go, because a custom iPhone build needs a Mac or a paid Apple
Developer account. Expo Go cannot load WebRTC, so the phone does not publish a video track: it
takes still pictures and sends each JPEG over a WebSocket. On the server the pictures become an
ordinary video track, so the dashboard still watches over WebRTC. Nothing is recorded.

## Components

| Where | File | Role |
|---|---|---|
| backend | `app/api/publish.py` | `WS /ws/publish`: receives the pictures, acknowledges each |
| backend | `app/streaming/stills.py` | `decode_still` (EXIF orientation, size cap), `StillFrameTrack` |
| backend | `app/streaming/live_blur.py` | `LivePrivacyFilter`: face blur for the live view, on its own thread |
| backend | `app/streaming/manager.py` | `StreamManager`: one publisher, N viewers, stall / minute / privacy events |
| backend | `app/streaming/grabber.py` | `LatestFrameGrabber`: newest ORIGINAL frame, capture time, age |
| backend | `app/streaming/tracks.py` | `ForwardingTrack` per viewer (downscale, pacing) |
| backend | `app/core/auth.py`, `app/api/auth.py` | optional shared access token |
| backend | `app/api/stream.py`, `events.py` | viewer signaling, stream state, events socket |
| phone | `mobile/src/lib/publisher.ts` | capture loop, reconnect, statistics |
| dashboard | `dashboard/src/live/`, `src/status/` | viewer, stream line, event log, token sign-in |

## Protocol: `WS /ws/publish?session_id=<uuid>`

```
phone  -> text    {"type": "hello", "now_ms": <phone clock, epoch ms>}          (optional, first)
server -> text    {"type": "hello", "max_frame_bytes": n, "max_side": n, "offset_ms": n}
phone  -> binary  8 bytes big-endian capture time (phone clock, epoch ms) + JPEG bytes
server -> text    {"type": "ack", "seq": n, "bytes": n, "width": w, "height": h, "decode_ms": n}
               or {"type": "error", "seq": n, "reason": "too_large" | "not_jpeg" | "bad_frame"}
```

- **One at a time.** The phone sends the next picture only after the acknowledgement of the
  previous one, so a slow network lowers the rate instead of building a backlog.
- **Session.** `POST /api/sessions` first. A new connection replaces the current publisher at
  once (the older socket is closed with code 4409); reconnecting with the same session id
  continues that session.
- **Close codes:** 4400 bad session id, 4404 unknown session, 4401 token required, 4409 replaced.
- **Limits:** `PUBLISH_MAX_FRAME_BYTES` (4 MB); pictures larger than `PUBLISH_MAX_SIDE` (1920 px
  long side) are scaled down on arrival. The EXIF orientation is applied.

## Two versions of every picture

| Version | Goes to | Leaves the server? |
|---|---|---|
| Original | `LatestFrameGrabber` → sampler → storage pipeline (which blurs before storing) | never |
| Blurred copy (`live_blur.py`) | dashboard viewers; `latest_blurred_frame()` for vision models | yes |

- The blur is the same as for stored frames (YuNet at 0.3, padding, head-area backup), without
  the re-check round, on the filter's own worker thread. Only the newest picture waits; older
  ones are skipped.
- **Fail closed:** if a picture cannot be blurred (models not loaded, detection failed) it is
  withheld — viewers get nothing, `latest_blurred_frame()` returns nothing, and a
  `privacy.unavailable` event (with the reason) is sent; `privacy.restored` when it works again.
- The boxes found by the filter are kept with the exact frame object and reused by the storage
  pipeline (`latest_detected_frame()`), so detection runs once per picture.

## Events and state (`WS /ws/events`, `GET /api/stream/state`)

| Event | Content |
|---|---|
| `stream.state` (first message) / `stream.stats` (every 2 s) | `live`, `session_id`, `fps`, `width`, `height`, `frames_total`, `jpeg_bytes`, `last_frame_age_s`, `stalled`, `privacy_filter`, `privacy_reason`, `frames_withheld`, `live_blur_ms_median` / `_p95`, `view_delay_ms_median` / `_p95`, `viewers` |
| `publisher.offered`, `publisher.connected`, `publisher.disconnected` | `session_id`, `reason` |
| `stream.stalled` / `stream.resumed` | no frame for `STREAM_STALL_SECONDS` (3 s), also when the first frame never arrives |
| `stream.minute` | per minute: `frames`, `fps`, `jpeg_bytes` (mean), `width`, `height` |
| `privacy.unavailable` / `privacy.restored` | `reason`: `models_not_loaded` or `detection_failed` |
| `viewer.joined` / `viewer.left` | `viewer_id`, `viewers` |

Each frame's capture time is the phone's clock moved onto the server's clock with the offset
measured at `hello`; `age_s` counts from the capture, not from the arrival.

## Viewers

`POST /api/stream/watch` (non-trickle SDP). Each viewer gets a `ForwardingTrack` that follows the
current publisher's blurred track, so the phone's stop / start never disconnects a dashboard
tab. Copies are downscaled (long side ≤ `VIEWER_MAX_WIDTH`, 640) and paced to `VIEWER_FPS`.
Each viewer track owns its own scaler: PyAV caches one swscale context per frame object, and
sharing it between threads crashes the process.

## Access token

`API_TOKEN` empty: nothing is checked. Set: every HTTP request and WebSocket handshake needs it
— `Authorization: Bearer` (app), or the HttpOnly cookie from `POST /api/auth/login` (dashboard).
`GET /api/auth/check` and the login route are the only open paths. The token is never in a URL.

## Measurements

**iPhone, office Wi-Fi, Expo Go (Nov 16):**

| Requested size, quality | Received | Capture | Rate | JPEG | Round trip |
|---|---|---|---|---|---|
| "1280x720", 0.5 | 720×570 | 443 ms | 1.7–2.0 per second | 13–23 kB | 24 ms |
| "640x480", 0.7 | 480×380 | 575 ms | 1.8 per second | 21 kB | 33 ms |

The camera's capture time (about half a second per still) sets the rate; the network does not.
About 2 pictures per second is accepted. The received sizes were smaller than requested because
expo-camera crops each picture to the shape of the camera view on screen; the view now keeps the
sensor's 9:16 shape (not yet re-measured on the phone). Picture size against rate and upload
size for the camera's real sizes is still to be measured (`mobile/README.md`, section C).

**Server** (simulated phone on the same PC): see the table in [keyframes.md](keyframes.md) —
with reuse, 12 % CPU, live blur 124 ms median, capture → viewer about 0.15 s.

## Tests

- `tests/streaming/test_publish_ws.py` — protocol, acknowledgements, bad frames, size cap, EXIF
  orientation, unknown session, takeover by a newer connection, events.
- `tests/streaming/test_stills_stream.py` — capture time and age, stall / resume, minute summary.
- `tests/streaming/test_live_privacy.py` — viewers and vision models only get the blurred
  picture; withheld when the filter is unavailable; only local processing reads the original.
- `tests/streaming/test_viewers.py` — real WebRTC viewers: aspect ratio, publisher takeover,
  viewer before publisher, two viewers, shutdown.
- `tests/api/test_auth.py` — token on HTTP and WebSockets, cookie sign-in.
- `mobile/src/lib/lib.test.ts` — address parsing, wire format, capture loop, reconnect.

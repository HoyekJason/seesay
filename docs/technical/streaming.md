# Live streaming (WebRTC) — technical notes

Version 0.2.0 · Week 1, Day 2 · Diagrams: [../diagrams/streaming.md](../diagrams/streaming.md)

Scope: live video only. The phone publishes its rear camera to the backend; the backend relays it to
any number of dashboard tabs and keeps the newest frame in memory. No keyframe upload, no image
processing, no AI, nothing recorded.

## Components

| Where | File | Role |
|---|---|---|
| backend | `app/streaming/manager.py` | `StreamManager`: all peer connections, one publisher, N viewers, cleanup, stats loop |
| backend | `app/streaming/tracks.py` | `ForwardingTrack` (per viewer), `FramePacer`, `scale_frame` |
| backend | `app/streaming/grabber.py` | `LatestFrameGrabber`: newest full-resolution frame + fps/resolution |
| backend | `app/core/events.py` | `EventBus`: non-blocking pub/sub, bounded queue per subscriber |
| backend | `app/api/sessions.py`, `stream.py`, `events.py` | HTTP / WebSocket endpoints |
| phone | `mobile-pwa/src/camera/`, `src/streaming/` | camera + errors, wake lock, publisher, signaling |
| dashboard | `dashboard/src/live/`, `src/status/` | viewer, getStats, event log |

## API

### `POST /api/sessions` → 201

Request `{"device_id"?: uuid, "label"?: string}` (the `User-Agent` header is stored on the device).
Response `{"id": uuid, "device_id": uuid, "strategy": "server_only" | "hybrid" | "hybrid_ai"}`.

- Unknown or missing `device_id` → a new device row. The phone stores `device_id` in localStorage.
- The device's previous `active` sessions are set to `ended` with `ended_at`. Each Start on the
  phone creates a new session; automatic reconnects reuse the current one.

### `POST /api/stream/offer` → 200

Request `{"session_id": uuid, "sdp": string, "type": "offer"}`; response `{"sdp", "type": "answer"}`.

| Status | When |
|---|---|
| 404 | unknown `session_id` (the phone tells the user to press Start again) |
| 400 | SDP cannot be parsed, or the offer has no video track |
| 422 | body validation (e.g. `type` is not `"offer"`, SDP over 64 kB) |

One publisher at a time. A new offer makes the new publisher current **first**, then closes the old
connection, so viewers switch without a gap in signaling.

### `POST /api/stream/watch` → 200

Request `{"sdp", "type": "offer", "session_id"?: uuid}`. The browser offers a `recvonly` video
transceiver; the server answers with a `ForwardingTrack`. Without `session_id` the viewer follows
whichever publisher is current (one-phone system); with it, only that session. Errors: 400 / 422 as above.

### `WS /ws/events`

First message: `{"type": "stream.state", ...snapshot}`. Then every bus event:

| type | fields |
|---|---|
| `stream.stats` (every `STREAM_STATS_INTERVAL_S`, 2 s) | `live`, `session_id`, `publisher_state`, `fps`, `width`, `height`, `frames_total`, `viewers` |
| `publisher.offered` | `session_id`, `replaced` |
| `publisher.connected` | `session_id` |
| `publisher.disconnected` | `session_id`, `reason` (`replaced`, `closed`, `failed`, `disconnected`, `shutdown`) |
| `viewer.joined` / `viewer.left` | `viewer_id`, `viewers`, (`reason`) |

All events carry `at` (ISO-8601 UTC). `fps`/`width`/`height` are measured by the grabber on the
**received** stream (full resolution, before any downscale).

## Design decisions

- **Non-trickle ICE.** Both sides wait for ICE gathering before sending/answering (browser: up to
  3 s). One HTTP round trip, no extra signaling channel. LAN only: host candidates are enough.
  `ICE_SERVERS` (JSON list, same shape as the browser's `RTCIceServer`) is empty by default and is
  passed to aiortc **explicitly** — with `None`, aiortc would add a public STUN server. The phone
  reads the same list from `GET /api/system/config`.
- **ForwardingTrack follows the publisher.** aiortc cannot change a sender's source without
  renegotiation, so each viewer gets one long-lived track whose `recv()` pulls from the current
  publisher through an unbuffered `MediaRelay` subscription. When the publisher changes, the
  generation counter changes and the track re-subscribes; when there is none, it waits. Result:
  phone Stop/Start, phone reconnects and replacement offers never disconnect the dashboards.
  Timestamps are regenerated from the track's own clock so they never jump back on a switch.
- **Viewer downscale + pacing.** aiortc re-encodes per viewer (no pass-through), so each viewer
  copy is scaled so its long side is ≤ `VIEWER_MAX_WIDTH` (640 → 640×360 landscape, 360×640
  portrait; never upscaled, even dimensions) and limited to `VIEWER_FPS` (15) by `FramePacer`,
  which sends on a fixed schedule so source jitter does not lower the rate. Scaling runs in a
  worker thread (`asyncio.to_thread`); aiortc decodes/encodes in its own threads.
- **Thread safety of frames.** `MediaRelay` hands the *same* `VideoFrame` object to every
  consumer. PyAV's `frame.reformat()` caches one swscale context on the frame, so two threads
  scaling the same frame crashed the process (access violation in swscale, found during the
  2-viewer test). Each `ForwardingTrack` owns a `VideoReformatter`; later consumers of
  `LatestFrameGrabber.latest` must do the same (warning in `grabber.py`).
- **LatestFrameGrabber** reads an unbuffered relay subscription: if it falls behind, the relay
  drops frames for it rather than queueing, so it can never slow the viewers. It stores the
  `av.VideoFrame` plus wall-clock and monotonic receive times (for "how old is this frame"
  answers). Memory only; never written anywhere (CLAUDE.md rule 3).
- **Cleanup.** Connections close on `failed`/`closed`, after `PEER_DISCONNECT_TIMEOUT_S` (5 s)
  stuck in `disconnected`, and on app shutdown (lifespan → `StreamManager.shutdown()`).
- **Event bus back-pressure.** `publish()` never blocks; each WebSocket client has a bounded queue
  (200) and loses its oldest events when full.

## Client behaviour

**Phone (`mobile-pwa`)**

- Preflight before Start: insecure page → Start disabled with an explanation; no
  `getUserMedia` → "cannot use the camera". `getUserMedia` errors are mapped: `NotAllowedError` →
  permission denied (with where to allow it in Safari), `NotFoundError`/`OverconstrainedError` →
  no camera, `NotReadableError` → camera busy.
- Constraints: `facingMode: {ideal: "environment"}`, 1280×720 @ 30 ideal, no audio.
- Reconnect: on `failed`, after 3 s in `disconnected`, or on a signaling error → new offer to the
  **same** session after 1, 2, 4, 8, then 10 s. A 404 stops and asks to press Start again.
- Screen Wake Lock while streaming; re-requested on `visibilitychange` → visible.
- If the camera track ends (e.g. iOS takes the camera away), streaming stops with a message.

**Dashboard**

- `recvonly` offer → `/api/stream/watch`; reconnects with the same backoff only when **its own**
  connection fails. getStats every second: `inbound-rtp` video → resolution, fps (`framesPerSecond`,
  or derived from `framesDecoded` when the browser does not report it).
- Badge: Connecting / Connected — waiting for the phone / Live / Connection lost, retrying.

## Settings (`.env`)

| Variable | Default | Meaning |
|---|---|---|
| `ICE_SERVERS` | `[]` | STUN/TURN list (JSON). Not needed on a LAN. |
| `VIEWER_MAX_WIDTH` | `640` | Long side of each viewer copy, px |
| `VIEWER_FPS` | `15` | Frame rate of each viewer copy |
| `STREAM_STATS_INTERVAL_S` | `2` | `stream.stats` event period and fps window |
| `PEER_DISCONNECT_TIMEOUT_S` | `5` | Close a peer stuck in `disconnected` this long |

## Measurements (this PC, Day 2)

Setup: Windows 11, 8 logical cores, backend on Python 3.11 / aiortc 1.16 / av 18.1. Publisher:
aiortc client sending FFmpeg `testsrc2` (moving test pattern) at 1280×720 / 30 fps through the
real `/api/sessions` + `/api/stream/offer` endpoints. Viewers: Chromium tabs on the dashboard.
CPU = backend process, % of **all** cores (`process_cpu_percent` in `/api/system/status`),
sampled every 3 s. Viewer fps = decoded frames counted over 20 s.

| Viewers | Backend CPU (% of 8 cores) | ≈ % of one core | Viewer fps (target 15) | Server receives |
|---|---|---|---|---|
| 0 | 1.0–1.7 | ~11 | — | 1280×720 @ 30 |
| 1 | 3.2–6.1 (median ~4.5) | ~36 | 14.7 | 1280×720 @ 30 |
| 2 | 6.5–8.1 (median ~7) | ~56 | 15.3 / 15.6 | 1280×720 @ 30.5 |

Each extra viewer costs roughly 2.5–3 % of the machine (≈ 20–25 % of one core): one VP8 encode
of 640×360 @ 15 plus scaling. Before the pacing fix viewers got 12–13.5 fps.

Recovery, verified: both dashboard tabs reconnected by themselves after a backend restart;
publisher stop + new session resumed the video on the **same** viewer connection (no new
`viewer.joined`); a clean publisher close is reported at once; a publisher that vanishes without
closing (killed process, lost Wi-Fi) is dropped after ~30 s (ICE consent timeout + 5 s grace).

Real-device check (Nov 9, office LAN, run by Jason): a real camera streamed through the phone app
(server received 720×1280 @ 30 fps, portrait) and the dashboard showed 360×640 @ 15.0 fps; phone
Stop/Start, dashboard refresh and two dashboard tabs all recovered without restarting the backend.
Backend CPU with a real camera and the iPhone's codec choice (H.264 vs VP8) are not recorded yet.

## Tests

- `tests/streaming/test_loopback.py` — aiortc on both sides over real UDP: downscaled frames reach
  a watcher while the grabber keeps 1280×720; portrait aspect; replacing the publisher keeps the
  viewer receiving; viewer connected before any publisher; two viewers + events; shutdown closes
  every connection.
- `tests/streaming/test_tracks.py` — target size, pacing (jittery 30 → 15 fps, slow source, gap),
  concurrent scaling of one shared frame in a subprocess (the crash regression).
- `tests/api/test_stream.py` — 404 unknown session, 400 bad SDP, 422 wrong type, events socket
  snapshot, ICE servers in config.
- `tests/api/test_sessions.py` — against PostgreSQL (skipped when unreachable): new device, previous
  session ended, unknown device id.

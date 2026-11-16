# Live stream — diagrams

Technical notes: [../technical/streaming.md](../technical/streaming.md)

## Components

```
 iPhone (Expo Go app)                 backend (FastAPI)                                   dashboard tabs
 ────────────────────                 ─────────────────                                   ──────────────
 expo-camera
 takePictureAsync (~0.45 s each)
        │ JPEG + capture time
        ▼
 WebSocket ═══ WS /ws/publish ══════► decode (EXIF, size cap) ── ack ──► phone takes the next picture
                                           │
                                           ├─ ORIGINAL ─► StillFrameTrack ─► MediaRelay ─► LatestFrameGrabber
                                           │                                               (newest frame, capture time, age)
                                           │                                                    │
                                           │                                               sampler, 1 per second
                                           │                                                    ▼
                                           │                                               storage pipeline (keyframes.md)
                                           │
                                           └─ live privacy filter (own thread): faces + persons, blur
                                                   │ cannot blur → picture withheld + privacy.unavailable
                                                   ▼
                                              BLURRED ─► view track ─► MediaRelay ─► ForwardingTrack #1 ══WebRTC══► tab 1
                                                                                  └► ForwardingTrack #N ══WebRTC══► tab N
                                                                                     (640 px long side, own scaler)

                                      StreamManager ──events──► EventBus ──► WS /ws/events ──► stream line, event log
```

## One picture, end to end

```
 phone                               server                                   dashboard
 ─────                               ──────                                   ─────────
 take picture (~450 ms)
 send [8-byte time | JPEG] ────────► check size, JPEG magic
                                     decode in a worker thread
                                     push ORIGINAL to the track
          ◄──── {"type":"ack"} ───── (phone may now take the next one)
                                     blur in the privacy thread (~125 ms)
                                     push BLURRED to the view track ════════► frame shown
```

## Reconnect and takeover

```
 socket drops ──► app waits 1, 2, 4, 8, 10 s ──► connects again with the SAME session id
                  server: no frame for 3 s ──► stream.stalled ──► dashboard "Stalled"
                  first frame after reconnect ──► stream.resumed

 second connection (same or another session) ──► becomes the publisher at once
                                                 older socket closed with code 4409
                                                 viewers keep their WebRTC connection
```

## Access token (when API_TOKEN is set)

```
 app        ── Authorization: Bearer <token> ──► every HTTP request and the WebSocket handshake
 dashboard  ── POST /api/auth/login {token} ───► HttpOnly cookie ──► sent with fetch, <img>, WebSocket
 anything else ──► 401 (HTTP) / handshake refused, code 4401 (WebSocket)
```

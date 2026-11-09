# Live streaming — diagrams

Technical notes: [../technical/streaming.md](../technical/streaming.md)

## Components

```
 iPhone / Chrome (mobile-pwa)              backend (FastAPI + aiortc)                       dashboard tabs
 ─────────────────────────────            ───────────────────────────────                  ──────────────
 getUserMedia (rear, 1280x720@30)
        │ video track
        ▼
 RTCPeerConnection (sendonly) ══RTP══►  publisher RTCPeerConnection
                                              │ remote video track (decoded, full res)
                                              ▼
                                         MediaRelay ──unbuffered──► LatestFrameGrabber
                                              │                      (newest frame, fps, size; memory only)
                                              ├─unbuffered─► ForwardingTrack #1 ─scale+pace─► viewer PC #1 ══RTP══► tab 1
                                              └─unbuffered─► ForwardingTrack #N ─scale+pace─► viewer PC #N ══RTP══► tab N
                                                              (640x360 @ 15, own scaler)

                                         StreamManager ──events──► EventBus ──► WS /ws/events ──► event log (all tabs)
```

## Signaling (non-trickle)

```
 phone                                   backend                                   dashboard
   │ POST /api/sessions {device_id?}        │                                          │
   │──────────────────────────────────────►│ insert device? + session, end old ones   │
   │◄─────────────── 201 {id, device_id}    │                                          │
   │ createOffer, wait ICE gathering        │                                          │
   │ POST /api/stream/offer {session_id,sdp}│                                          │
   │──────────────────────────────────────►│ setRemote, createAnswer (gathers ICE)    │
   │                                        │ make publisher current, close old one    │
   │◄─────────────────────── 200 {answer}   │                                          │
   │ setRemote ═══ ICE / DTLS / SRTP ══════ │                                          │
   │                                        │          POST /api/stream/watch {sdp}    │
   │                                        │◄─────────────────────────────────────────│ recvonly offer
   │                                        │ addTrack(ForwardingTrack), answer        │
   │                                        │─────────────────────────────────────────►│
   │                                        │ ══════════ RTP 640x360 @ 15 ════════════►│
```

## Publisher lifecycle (phone side)

```
          Start
 idle ───────────► opening camera ──(camera error)──► error message (denied / no camera / busy)
                         │ ok
                         ▼
                  creating session ──(HTTP error)──► error "Could not reach the server"
                         │
                         ▼
        ┌────────► connecting ──(offer error / failed / 3 s disconnected)──► reconnecting
        │              │ connected                                            │ wait 1,2,4,8,10 s
        │              ▼                                                      │ (same session)
        │            live ──(failed / 3 s disconnected)──────────────────────►│
        └─────────────────────────────────────────────────────────────────────┘
   Stop (any state) → close PC, stop camera, release wake lock → idle
   404 on offer → error "press Start again"
```

## Viewer track across publisher changes (server side)

```
 ForwardingTrack.recv()
   ├─ no source, or generation changed ──► subscribe_source(): wait until a publisher is current
   ├─ source.recv() raises (publisher gone) ──► drop source, wait again
   ├─ FramePacer says "not yet" ──► skip frame
   └─ scale in worker thread (own VideoReformatter), restamp pts ──► encoder
```

# mobile — Describe the World (Expo Go)

React Native app for the iPhone, run inside **Expo Go** (Expo SDK 58, TypeScript, Expo Router).

Why Expo Go: a custom iPhone build needs a Mac or a paid Apple Developer account. Expo Go cannot
load a native WebRTC module, so the phone does not publish a video track. It takes still
pictures (`takePictureAsync`, shutter sound and animation off) and sends each JPEG over a
WebSocket (`WS /ws/publish`). The backend turns them into a video track, so the dashboard's
live view still works over WebRTC.

Only modules included in Expo Go are used: `expo-camera`, `expo-audio`, `expo-speech`,
`expo-haptics`, `expo-keep-awake`, `expo-secure-store`, plus Expo Router and its required
packages.

## Run

```powershell
cd mobile
npm.cmd install
npx.cmd expo start          # scan the QR code with the iPhone camera; it opens in Expo Go
```

- The iPhone and the PC must be on the same network. iOS asks once whether Expo Go may find
  devices on the local network: allow it.
- Windows Firewall must allow the Metro port (8081) and the backend port (8000).
- Expo Go from the App Store must support SDK 58 (Expo Go → Settings shows its SDK version).

Checks without a phone: `npm.cmd run typecheck`, `npm.cmd test`, `npm.cmd run bundle-check`.

## Screens

| Screen | What it does |
|---|---|
| Describe the World | Camera preview, status line, one large Start/Stop button, live numbers |
| Settings | Server address, access token, picture size, quality, fast capture, Test connection |
| Sound and speech tests | Speech with and without silent mode, cue sounds, haptic tap |

The server address accepts a LAN IP (`192.168.40.101:8000`), a hotspot IP, or a full URL
(`https://…`). Without `http://` or `https://` in front, plain `http`/`ws` is used. The access
token is sent as an `Authorization` header, never in a URL, and is kept in the phone's secure
store.

## Accessibility

- Every control has a spoken label and, where useful, a hint; state (selected, disabled) is
  exposed to VoiceOver.
- Targets are at least 64 pt high; Start/Stop is 180 pt.
- Every status change is announced, with a sound (rising = started, falling = stopped, low
  triple = problem) and a haptic tap. iOS does not fire haptics while the camera is active, so
  the sound is the cue to rely on while streaming.

## Stage 1 test guide (iPhone)

Start the stack on the PC first:

```powershell
docker compose -f infrastructure/docker-compose.yml up -d
cd backend; .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --ssl-certfile ../infrastructure/certs/server.pem --ssl-keyfile ../infrastructure/certs/server-key.pem
cd dashboard; npm.cmd run dev        # https://localhost:5174
cd mobile; npx.cmd expo start
```

**A. First frames (wss)**
1. In the app: Settings → Server address `https://192.168.40.101:8000` → Test connection.
   Expected: "Connected to … WebSocket works. Scheme: wss."
2. Save → Start. Expected: a rising sound, "Streaming. The camera is live.", no shutter sound,
   no flash of the preview on each picture.
3. Dashboard: the live view shows the phone's pictures; the Stream events panel shows
   "Server receives W×H at N fps · N kB per picture · newest frame N s old".

**B. ws:// to a LAN address (question 10)**
1. Stop the backend and start it **without** the two `--ssl-…` options. Start the dashboard
   with `$env:BACKEND_URL='http://localhost:8000'; npm.cmd run dev`.
2. In the app set the server address to `192.168.40.101:8000` (no scheme) → Test connection.
   Note whether it says "WebSocket works. Scheme: ws." or fails, then try Start.

**C. Picture size against received size, capture time, rate and upload size**
Settings → Picture size now lists the sizes this iPhone's camera reports (open the main screen
once first). Write the list down. Then, for the two or three largest, at quality 50 %:
Start, wait 30 seconds, and note from the app's two lines: received size (W×H), "capture N ms",
"pictures per second" and "kB". Stop. Goal: at least 1280 px on the long side at about 2 per
second.

Background: expo-camera crops each picture to the shape of the camera view on screen. The
preview used to be a short, wide box, which is why "1280x720" (720 × 1280 in portrait) arrived
as 720 × 570. The camera view is now a full 9:16 shape clipped by its box, so the picture
should arrive uncropped — this test confirms it.

**D. Five-minute run**
1. Best setting from C, Start, leave it for 5 minutes, phone unplugged.
2. Note the app's "Minute 1" and "Minute 5" lines (the dashboard's event log has the same
   "Minute N: … fps" lines measured by the server), whether the phone gets hot, and the
   battery percentage before and after.

**E. Stall and reconnect**
1. While streaming, cover nothing — switch Wi-Fi off on the phone for 10 seconds. Expected on
   the dashboard after 3 seconds: "Stream stalled", and the live view badge "Stalled — showing
   the last frame". Expected in the app: a problem sound and "Connection lost. Trying again…".
2. Switch Wi-Fi back on. Expected: the app reconnects by itself (same session) and the
   dashboard shows "Stream resumed".

**F. Speech and the silent switch (question 9)** — Tests screen, ring/silent switch on silent:
1. "1. Speak, default" — heard or not?
2. "Play in silent mode: ON", then 1, 2 and 3 again — which are heard?
3. "Play in silent mode: OFF", then 1, 2 and 3 again.
4. Start sound and Haptic tap — heard / felt?

**G. VoiceOver** — turn VoiceOver on, cover the screen, and start and stop the stream.

## Voice questions test guide (iPhone, 0.6.0) — section H

Backend with `WHISPER_MODEL=base` (recommended on the office PC) and `VISION_PROVIDER=gemini`;
the dashboard open on the Questions panel. Each spoken question is one Gemini request (it
counts in `gemini_requests_today`; this guide uses about 12).

**H. Asking by voice**
1. Settings → Question language: **Detect**. Save. Start streaming.
2. Hold **Ask a question**, say "What is in front of me?", release. Expected: a rising tone when
   pressed, a falling tone when released, then the answer spoken in English. The details line
   shows "answer heard X s after release". Note X. Goal: about 5 s.
3. Turn to the wall quote, wait 10 s, turn away, then ask "What was written on the wall
   earlier?". Expected: the answer says what was written and how long ago.
4. Same two in French: "Qu'est-ce qu'il y a devant moi ?" and "Qu'est-ce qui était écrit sur
   le mur tout à l'heure ?". Expected: answers spoken in French. Note X for each.
5. Settings → Question language: **English**, ask question 2 again. Note X (it should be about
   0.7 s shorter than with Detect).
6. Hold the button for 2 s without speaking. Expected: "I didn't catch that. Please ask again."
7. Tap the button very briefly. Expected: "Hold the button while you speak." (nothing sent).
8. Ring/silent switch on silent, ask again. Expected: the answer is heard, from the speaker
   (not the earpiece).
9. While an answer is being spoken, hold the button again. Expected: the answer stops and the
   new question is recorded.
10. VoiceOver on: double-tap the button (label "Ask a question") → listening; double-tap again
    (label "Send question") → the question is sent and answered.
11. Dashboard → Questions: each question shows "voice · Whisper base · en detected (…)" and
    "phone: answer heard X s after release (round trip Y s)".

Report: X for each question, any question heard wrongly (the dashboard shows what Whisper
heard), and whether the answer was heard on silent and through the speaker.

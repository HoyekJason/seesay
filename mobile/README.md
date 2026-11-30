# mobile — Describe the World (Expo Go)

React Native app for the iPhone, run inside **Expo Go** (Expo SDK 58, TypeScript, Expo Router).

Why Expo Go: a custom iPhone build needs a Mac or a paid Apple Developer account. Expo Go cannot
load a native WebRTC module, so the phone does not publish a video track. It takes still
pictures (`takePictureAsync`, shutter sound and animation off) and sends each JPEG over a
WebSocket (`WS /ws/publish`). The backend turns them into a video track, so the dashboard's
live view still works over WebRTC.

Only modules included in Expo Go are used: `expo-camera`, `expo-audio`, `expo-speech`,
`expo-haptics`, `expo-keep-awake`, `expo-secure-store`, `react-native-reanimated`,
`@expo/vector-icons`, plus Expo Router and its required packages. Styling uses NativeWind 4
(Tailwind 3 classes compiled at build time: `babel.config.js`, `metro.config.js`,
`tailwind.config.js`, `global.css`); it adds no native module. Colours live in
`src/lib/palette.json`, read by both Tailwind and `src/lib/theme.ts`.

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
| Describe the World | Top strip: small camera preview, camera state, Stop / Start. The Ask area (tap to talk) fills most of the screen. Settings and Tests at the bottom. Streaming starts by itself. |
| Settings | Three groups: Server (address, token, Test connection), Asking (language, silence length, microphone level, longest question), Camera (picture size, quality, fast capture) |
| Tests and numbers | Live numbers (rate, sizes, timings, minute lines, last question), microphone level meter, speech / audio mode / cue tests |

### The Ask area (tap to talk)

| State | Colour | Icon | Sound | VoiceOver | A tap… |
|---|---|---|---|---|---|
| Ready | yellow | microphone | — | "Ready. Tap to ask a question" | starts listening |
| Listening | cyan | ear | rising tone | "Listening" (said before the microphone opens) | sends the question |
| Thinking | lilac | hourglass | falling tone, then the thinking tick after 1.5 s | "Thinking" once | is ignored ("Still thinking") |
| Speaking | green | speaker | — (a sound would cut the answer off) | the answer itself | stops the answer |
| Problem | light red | warning | problem tone | the reason | starts listening again |

Listening ends after the set silence (default 1.5 s) once speech was heard, at the longest
question (default 15 s), or on a tap. Nothing said in 5 s → "I didn't hear anything", nothing
is sent. Black text on every state colour has a contrast of at least 7:1 (WCAG AAA; checked in
`src/lib/talk.test.ts`). The VoiceOver magic tap (two-finger double-tap) does the same as a
tap on the Ask area.

The server address accepts a LAN IP (`192.168.40.101:8000`), a hotspot IP, or a full URL
(`https://…`). Without `http://` or `https://` in front, plain `http`/`ws` is used. The access
token is sent as an `Authorization` header, never in a URL, and is kept in the phone's secure
store.

## Accessibility

- Every control has a spoken label and, where useful, a hint; state (selected, disabled) is
  exposed to VoiceOver.
- Targets are at least 64 pt high; the Ask area takes most of the screen.
- Text is 20 pt or larger and follows the iPhone's text size (Dynamic Type); only the state
  word is capped at 1.5× so it still fits. Dark theme.
- Every status change is announced, with a sound (rising = started, falling = stopped, low
  triple = problem) and a haptic tap. iOS does not fire haptics while the camera is active, so
  the sound is the cue to rely on while streaming. While a question is asked or answered the
  camera's sounds and announcements are held (they would be recorded or cut the answer off).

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

Since 0.8.0 the question is asked with a tap, not by holding the button: steps 2–10 below
are replaced by section I; steps 1 and 11 still apply.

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

## Doors, stairs and Arabic OCR (iPhone, 0.13.0 / 0.13.1) — section O

Both are off by default; switch them on in `.env` for this test only, then restart the backend:
`WORLD_DETECTION_ENABLED=true` and `ARABIC_OCR_ENABLED=true`.

1. Dashboard → status panel shows "Doors / stairs: on" and "Arabic OCR: on (when the phone is
   in Arabic)".
2. Walk slowly towards a closed wooden door, then stand 1 m from it. Expected: "Door ahead."
   (three beeps); the dashboard lists it with "keyframe 0.x s old". A glass door is expected
   NOT to warn.
3. Stand at the top of a staircase looking down, then at the bottom looking up. Expected:
   "Stairs ahead." at least once.
4. Dashboard search: "door", then "stairs". Expected: the frames from steps 2-3.
5. Settings → Language → العربية. Point the camera at an Arabic sign (print one of
   `eval/synthetic/ar_*.jpg` on A4). Expected after a few seconds: the frame's detail shows the
   Arabic text right to left; asking "ماذا كُتب على اللافتة؟" answers with it.
6. Watch the dashboard's live view during 2-5: report whether it stutters (both features were
   measured to slow it on the office PC).
7. Switch both back off in `.env` afterwards.

## Arabic (iPhone, 0.12.0) — section N

1. iPhone: Settings → Accessibility → Spoken Content → Voices → Arabic: download a voice
   (e.g. Majed) — needed for the phone's own voice (the fallback).
2. App: Settings → Language → العربية, Save. Stream.
3. Tap and ask "ما الذي أمامي؟". Expected: Arabic tones/announcements ("أستمع إليك."), then an
   answer in Modern Standard Arabic in the ElevenLabs voice; the answer text on screen reads
   right to left.
4. Ask in Lebanese: "شو مكتوب عالباب؟", and a past question: "شو كان مكتوب قبل شوي؟".
   Expected: answered (the dashboard shows the transcript, the model
   `whisper-small-arabic-dialectal-ct2` and `intent past` for the second one).
5. Say "عيدها" or "ما سمعت". Expected: the last answer again, no Gemini call.
6. Dashboard → Phone settings → Speak the answers off, then on; and stop the server's
   ElevenLabs (remove the key) once: the phone's own Arabic voice must speak the answer.
   Report whether it was heard, and in which voice.
7. Language Detect: ask in Arabic. Expected: detected as Arabic (dashboard), answered in Arabic.
8. VoiceOver on: the Ask area is read in Arabic ("جاهز. المس لطرح سؤال"); the SOS countdown
   is spoken in Arabic.
9. Settings → Asking → Arabic style → Lebanese (or from the dashboard's phone panel). Ask
   "شو في قدامي؟": the answer is in Lebanese ("في باب قدامك…"), in Arabic script; VoiceOver
   reads "جاهز. كبس لتسأل سؤال"; a quick tap-tap says "ما سمعت شي.". Back to Standard after.

Report: what Whisper heard for each question (dashboard), whether the Arabic answers were
correct and natural, and whether the iPhone's Arabic voice works as the fallback.

## Obstacle warnings (iPhone, 0.11.0) — section M

1. Settings → Warnings → Obstacle warnings is on (default). Stream; open the dashboard.
2. Walk up to a chair, or have a person stand in front of the camera, so it fills the middle of
   the picture. Expected: three bright beeps, then "Chair ahead." / "Person ahead." (in French
   with Language Français); the dashboard's Obstacle warnings panel lists it.
3. Stay in front of it. Expected: the same class is said again at most every 8 s.
4. Walk slowly towards a person or object at the side of the picture. Expected: "… coming
   closer." when its box grows by 30 % or more over about 1.5 s (3 pictures).
5. Ask a question while something is in front of you. Expected: no warning while listening,
   thinking or speaking the answer; warnings come back afterwards.
6. VoiceOver on: the phrase is read by VoiceOver (not spoken twice).
7. Dashboard → Phone settings → Obstacle warnings off. Expected: the phone stops saying them
   (the dashboard still lists what the server saw).

Report: how often warnings were wrong or annoying (distance, side objects), and whether the
sound is easy to tell apart from the other cues.

## SOS from the phone (iPhone, 0.9.2) — section L

1. Settings → Emergency: a contact name and a number you can call for the test. Save.
2. Long-press the Ask area for about 1 second. Expected: the area turns red, the error tone,
   then "SOS in 3. Tap to cancel." … "2" … "1".
3. Tap during the countdown. Expected: "SOS cancelled.", back to Ready; no banner on the
   dashboard.
4. Long-press again and let it count down. Expected: the dashboard shows the red SOS banner
   with the alarm and the newest picture; the phone says "SOS alert sent. Tap Call to call …"
   and shows **Call …** and **Done**. Tap Call: iOS asks to call the number (cancel it if it is
   a real person). Done returns to Ready. On the dashboard click **Seen**.
5. Long-press while an answer is being spoken, and while listening. Expected: both stop at
   once and the countdown starts; nothing is sent for the interrupted question.
6. VoiceOver on: on the Ask area swipe up/down to the action "Send SOS" and double-tap (or
   double-tap and hold). Expected: the same countdown; the Call and Done buttons are read.
7. No number in Settings: after the countdown "SOS alert sent. No emergency number in
   Settings." and only Done.
8. Server stopped: after the countdown "The SOS alert could not be sent. Tap Call to call …".

## ElevenLabs voice (iPhone, 0.9.1) — section K

The backend's `.env` has `ELEVENLABS_API_KEY` (restart after setting it). Settings → Voice →
Speak the answers: on.

1. Ask "What is in front of me?". Expected: the answer in the ElevenLabs voice ("Sarah"), not
   the iPhone's voice. The dashboard's answer shows "ElevenLabs voice · N credits · N kB" and
   the header "Voice N / 3000 chars".
2. Settings → Question language: Français; ask "Qu'est-ce qu'il y a devant moi ?". Expected:
   the answer in French, with a French accent (note whether it sounds right).
3. Tap while the ElevenLabs voice speaks: it stops at once, "Ready".
4. Speech rate Fast and Volume 50 %: the ElevenLabs voice is faster and quieter.
5. Fallback: stop the backend's internet (or set `ELEVENLABS_API_KEY=` and restart), ask
   again. Expected: the answer in the iPhone's own voice, no long silence. The dashboard shows
   no "ElevenLabs voice" line for it.
6. Silent switch on: the ElevenLabs voice is heard from the speaker.
7. Settings → About: "Voice by ElevenLabs".

## Settings from the dashboard (iPhone, 0.9.0) — section J

No token needed on a trusted LAN (if `API_TOKEN` is set, use the same token in the app and on the dashboard).

1. Reload the app (shake → Reload): the yellow Ready area and 64 pt buttons are visible.
2. Settings → Voice: Speak the answers on, Speech rate Normal, Volume 100 %. Save. The
   dashboard's Phone settings panel shows "connected" and the same values.
3. On the dashboard change "Silence ends a question" to 3 s. Expected: "Applied on the phone."
   (VoiceOver on the phone says "Settings changed from the dashboard."); the app's Settings
   shows 3 s; a question now waits 3 s of silence.
4. Dashboard: Speak the answers off. Ask a question: the answer is not spoken by the app
   (VoiceOver reads it if it is on); the text is shown. Turn it back on.
5. Dashboard: Speech rate Fast, Volume 50 %: the next answer is faster and quieter.
6. Check Settings → Picture size: choose 1280 × 720 (frames arrived at 360 × 640 on Nov 29).
7. SOS (no phone trigger yet, 0.9.2): from the PC
   `curl.exe -k -X POST https://localhost:8000/api/sos -H "Authorization: Bearer <token>" -H "Content-Type: application/json" -d "{}"`
   → a red banner with an alarm on the dashboard until **Seen**.

## Redesign and tap-to-talk test guide (iPhone, 0.8.0) — section I

Backend running with `VISION_PROVIDER=gemini` (about 10 Gemini requests). First reload the app
in Expo Go (shake → Reload) so the new bundle is loaded.

**I1. It loads (NativeWind in Expo Go).** The app opens without a red error screen; the Ask
area is a large yellow block with a microphone icon and "Ready". Settings shows three framed
groups. If the app fails to load, send the error text: the fallback is plain styles.

**I2. Automatic start.** Open the app. Expected: "Camera live." with the rising sound within
a few seconds, without pressing anything. Press Stop: "Camera stopped." and the falling sound;
Start brings it back. Note on the dashboard that the picture is still 720 × 1280 (the
preview is now small; it must keep its 9:16 shape).

**I3. Tap to talk, silence.** Tap the Ask area once, say "What is in front of me?", then stay
quiet. Expected: cyan "Listening" with the rising tone; about 1.5 s after you stop speaking
the falling tone, lilac "Thinking", then green "Speaking" with the answer. Note the time on
the Tests screen ("answer heard X s after the question ended").

**I4. Tap to send.** Tap, speak, and tap again right away. Expected: sent at once.

**I5. Nothing said.** Tap and say nothing. Expected: after 5 s, "I didn't hear anything"
spoken, back to yellow "Ready", nothing on the dashboard's Questions panel.

**I6. Stop an answer.** Ask a question whose answer is long; tap while it is spoken.
Expected: the speech stops at once, "Ready". Tap again: a new question starts.

**I7. Tap while thinking.** Tap during "Thinking". Expected: nothing changes (VoiceOver says
"Still thinking"); the answer still comes.

**I8. Microphone level.** Tests → Start microphone test: stay quiet 3 s, then speak. Note the
quiet level and the speaking level (dB) in the office and, if possible, outside. If quiet is
above the "speech counts from" value, choose Noisy place in Settings. Then repeat I3 with
Settings → Stop listening after 3 s, and with Longest question 10 s (speak non-stop: sent at
10 s).

**I9. Silent switch and speaker.** Ring/silent switch on silent, repeat I3. Expected: the
answer is heard from the speaker, not the earpiece.

**I10. VoiceOver.** Turn VoiceOver on. Swipe through the main screen: Ask area first
("Ready. Tap to ask a question"), then the camera state, Stop, Settings, Tests. Double-tap
the Ask area: VoiceOver says "Listening", then the rising tone — check that "Listening" is
not heard back in the dashboard's question text. Ask a question; then try the magic tap
(two-finger double-tap anywhere) to start and to send. In Settings, use the rotor's Headings
to jump between Server, Asking and Camera.

**I11. Large text.** Settings app → Accessibility → Display & Text Size → Larger Text: the
largest size. Back in the app: nothing is cut off on the main, Settings and Tests screens
(text wraps; the state word may be smaller than the rest). Set it back afterwards.

**I12. Settings pause.** While streaming, open Settings: the camera stops. Save: back on the
main screen it starts again by itself. Press Stop, open and close Settings: it stays stopped.

Report: I1 OK/error, the picture size from I2, X from I3, the dB levels from I8, and anything
VoiceOver read in a confusing way.

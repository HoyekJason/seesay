# Changelog

## 1.0.0 — Dec 2, 2026 (course delivery, tag v1.0.0 on main)

- chore: version 1.0.0 in the app, the dashboard and the backend, matching the tag. Same code
  as 0.13.4; YOLO-World and Arabic OCR stay off by default.

## 0.13.4 — unreleased, branch feature/keeper-warnings-arabic (door-walk findings, Dec 2)

- fix(mobile): one waiting obstacle warning. The door walk (Dec 2) showed the server sent 4 door
  warnings (keyframe age 0.84-1.06 s, under the 4 s limit), but a door warning that arrived
  0.17 s after a chair warning was dropped by the phone (one warning at a time, no queue). Now a
  warning arriving while another is said waits in ONE slot and is said right after it if it is
  under 2 s old (`WAITING_MAX_AGE_MS`); a second one, or a waiting one that got older, is
  dropped. Still fully silent during a question or an answer (a question empties the slot).
- feat(mobile, backend, dashboard): the phone's playback log, logging only (answers were cut
  off with YOLO-World on: the server sent the whole MP3 every time — 8.9 s of audio, 6.4 s played
  — so the cause is on the phone). Each answer's timings now carry why it stopped
  (`speech_end`: finished, tap, sos, new-question, ios-ended = the player said "finished" more
  than 0.5 s before the end, error), the MP3 length and the furthest position the player
  reported (`audio_s`, `audio_position_s`) and `ios_paused` (it stopped playing without a stop or
  the end); plus every obstacle warning's outcome since the last answer (`warnings`: spoken,
  announced, busy, stopped, dropped-extra, dropped-old, warnings-off). Sent with the existing
  `POST /api/questions/{id}/timings` (no migration: JSONB), shown under each answer in the
  dashboard's question history. Playback behaviour unchanged.
- fix(mobile): obstacle warnings stuck after the first one. The playback log (iPhone, Dec 2)
  showed every warning 4-8 s after the first as `dropped-extra`: one step of the first warning
  never reported its end, so the warning stayed "active" for good. Every step now has a safety
  timer and whichever comes first — the step's callback or the timer — moves on: audio mode
  4 s, beep 1.45 s, VoiceOver check 1 s, phrase = 80 ms per character + 1 s, at most 4 s
  (outcome `timed-out`; the phrase is not cut). `stop()` ends the step in progress at once.
  Which callback hung is not proven (expo-speech `onDone` on iOS is the likely one); the log's
  `timed-out` count will tell.
- fix(mobile): warning phrases cut off or never spoken, and the thinking tone not heard (iPhone
  check of 97e523a, Dec 2). The phone log showed "Chair ahead." spoken, then "Person ahead."
  cut off without a done callback and "Door ahead." only beeped: iOS left the cut phrase
  "speaking" and the next phrase queued silently behind it; the phrase timer (80 ms per
  character + 1 s) also ignored the speech-rate setting, so the slot could be freed while a
  slow phrase was still playing. Now: the timer is the estimate at the set rate + 1.5 s (at most
  8 s); a warning waits until the voice is really silent (`Speech.isSpeakingAsync`, polled,
  at most 3 s) before changing the audio mode or beeping, and the slot is freed only then; a
  phrase still "speaking" after that wait is stuck and is cleared (`Speech.stop()`) so the next
  one is said. Question side: the phone's voice is stopped (awaited) when the question is
  sent, and the playback audio mode is set again just before the first thinking tick (a stopped
  warning phrase could leave the session where the tone was not heard); a tick that gets no
  answer from the mode change or the rewind plays anyway after 300 ms. Not verified on the
  iPhone: which iOS step silenced the tone is not proven.
- docs: verified on the iPhone (Dec 2, e954831, after a full reload): warnings and the thinking
  tone work. Known limit: with several obstacles close together the warnings are spoken one
  after another with some delay, and a phrase is occasionally cut off a little
  (`docs/technical/obstacles.md`).

## 0.13.3 — unreleased, branch feature/keeper-warnings-arabic (fixes from the iPhone test, Dec 1)

- fix(mobile): obstacle warnings — the phrase was often lost after the beep. Now one warning at a
  time (`lib/warningSpeaker.ts`): playback audio mode first (after a failed recording iOS could
  keep the recording route, i.e. the quiet earpiece), the beep, the beep allowed to END (they
  used to start together), then the phrase — queued for VoiceOver
  (`announceForAccessibilityWithOptions`, a plain announcement is dropped while VoiceOver
  talks) or the phone's voice. Door / stairs / pole have their phrases in en / fr / ar / ar-lb
  (tested). Found on the server: most keyframe warnings were never sent on the office PC — the
  keyframe was 2.5-3.5 s old when YOLO-World finished (pipeline 1.4 s + detection 1.2 s), over
  `WORLD_WARNING_MAX_AGE_S=2`; the dashboard showed the keyframe's `door` label, not a warning.
- fix(mobile): obstacle warnings are completely silent (no beep, no phrase) while a question is
  starting, listening, thinking or its answer is playing. "Busy" is now read from the Ask
  area's own refs at that moment (`isBusy()`), not from the last render, which lagged; a
  question that starts stops any warning at once (speech cut, cue sounds silenced), so a
  warning can no longer cut an answer off.
- fix(mobile): "prepareToRecordAsync has failed" — before preparing the recorder the app now
  releases the answer's player, waits for the phone's speech to stop and stops a recorder left
  recording, then allows recording; a failed prepare resets the audio mode and retries once
  (`lib/recording.ts`); a final failure switches the audio mode back to playback.
- feat(dashboard): a frame search box above the filmstrip (`GET /api/frames/search`): the 5 best
  stored frames with the matched text, score parts and age; a result opens the frame's detail
  drawer. (There had only been an empty placeholder, `src/search/index.ts`, since the first
  dashboard commit.)
- fix(dashboard): on wide screens (≥ 1280 px) the first row is one window high and the live view,
  the questions and the side panels fill it and scroll inside (no column stopping halfway;
  checked at 1366×768, 1872 and 1920×1080); "Retention" no longer stays "?" (the config is
  asked for again until it arrives); the privacy note says faces are blurred except an enrolled,
  consenting keeper while the keeper exception is on; the ask box says "English, French or
  Arabic".
- change(processing): `WORLD_WARNING_MAX_AGE_S` default 2 → **4 s**. On the office CPU a keyframe
  is 2.5-3.5 s old when YOLO-World finishes, so with 2 s no door / stairs warning could ever be
  spoken. Trade-off documented (README, `docs/technical/world.md`): on this CPU such a warning
  can be up to 4 s old; on a GPU it is expected under 1 s (not measured). Doors / stairs stay
  off by default.

## 0.13.2 — unreleased, branch feature/keeper-warnings-arabic (Lebanese style)

- feat: "Arabic style" setting, Standard (default) or Lebanese, on the phone (Settings →
  Asking) and in the dashboard's phone panel; the phone reports it and the server reads it per
  Arabic question. Lebanese: Gemini is asked to answer in the Lebanese dialect, in Arabic
  script, 1 to 2 sentences; the fixed sentences, "not sure" (مش متأكد), ages, obstacle-warning
  phrases, the safety fallback and the phone's own spoken / announced messages (VoiceOver
  labels, "I didn't hear anything", SOS) have Lebanese versions. Speech recognition unchanged.
- feat(safety): Lebanese ways of claiming safety are removed — ما في خطر / مافي أي خطر,
  مافي شي يخوف / ما في شي بيخوّف, فيك تقطع / فيكي تقطعي / بتقدر تمرق / فيك تمشي, الطريق
  سالك, ما تخاف / لا تخافي; "مش آمن" is an allowed warning and "مش متأكد" stays allowed.
- eval: `scripts/evaluate.py --only-lang ar --arabic-styles standard,lebanese`.

## 0.13.1 — unreleased, branch feature/keeper-warnings-arabic (Arabic OCR)

- feat(ocr): Arabic OCR, off by default (`ARABIC_OCR_ENABLED=false`; shown in
  `/api/system/status` and the dashboard's status panel). A second EasyOCR recognizer
  (`arabic_g1`, Arabic + English, 215 MB) re-reads the boxes the first pass found, on the same
  960 px copy, only while the phone's language is Arabic; per box the Arabic reading wins when it
  has Arabic letters and beats the Latin one; stored with `language = "ar"`. Never blocks
  storage, skipped when the queue is full.
- Measured: word recall 5/6 (83 %) on 3 synthetic Arabic signs, French signs unchanged; the
  Arabic pass adds 0.8-2.2 s on signs, 9.9 s on a dense sign, 38.6 s on a handwritten letter;
  live blur p95 592 → 1096 ms with the phone in Arabic (+85 %) — hence off.
- `publish_stills --language ar` reports a phone language like the app.
- eval: 3 synthetic Arabic signs (`eval/make_synthetic_signs.py`, `arabic-reshaper` as a
  development-only package); the French signs are unchanged.
- docs: `docs/technical/arabic-ocr.md`, `docs/diagrams/arabic-ocr.md`.

## 0.13.0 — unreleased, branch feature/keeper-warnings-arabic (doors, stairs, paper)

- feat(processing): YOLO-World v2 small on stored keyframes, off by default
  (`WORLD_DETECTION_ENABLED=false`; shown in `/api/system/status` and the dashboard's status
  panel). Vocabulary set offline with the local CLIP (`models/make_world_model.py`; no CLIP at
  runtime): door, stairs, paper, sign, pole, several wordings each, plus background prompts.
  Own worker, queue of one, on the stored blurred JPEG; labels in `detected_objects` with
  `source = 'world'` (migration `0010`), found by text search; door / stairs / pole warn with
  Part 1's rules, marked `source: keyframe` with the keyframe's age, not sent above 2 s.
- Measured: in the server process live blur p95 went from 592 to 1572 ms; in its own
  one-thread process (`WORLD_SEPARATE_PROCESS`, default, paused while a question is answered)
  2242 ms — the office PC has 4 physical cores and no idle one. Hence off by default.
- Known limits: glass doors and paper are not detected on the test photos; YOLOE-11s is the next
  step (not tried, 600 MB text encoder).
- test: worker, queue of one, warnings and ages, phrases, search; the real model on 8 Wikimedia
  Commons photos (doors and stairs found, plain wall below 0.2).
- docs: `docs/technical/world.md`, `docs/diagrams/world.md`.

## 0.12.0 — unreleased, branch feature/keeper-warnings-arabic (Arabic)

- feat(assistant): Arabic questions. Arabic script → `ar`; keyword routing in Arabic (MSA and
  Lebanese; short vowels removed and alef forms unified before matching); answers in Modern
  Standard Arabic; Arabic fixed sentences, "not sure" phrase and ages; safety-filter fallback in
  Arabic. The filter now removes Arabic short vowels before matching (a vowelled "آمِنٌ" was
  missed) and also blocks بلا / دون / بدون / لا خطر ("without danger") and مأمون.
- feat(stt): Arabic speech on its own model, `oddadmix/whisper-small-arabic-dialectal`
  (Apache-2.0, whisper-small fine-tuned on Arabic dialects incl. Lebanese), CTranslate2 int8
  (`WHISPER_ARABIC_MODEL`, `download_models.py --arabic`: 967 MB download → 248 MB, original
  deleted). English and French stay on base. Detect mode chooses among en / fr / ar. On 7
  synthetic clips: WER 0.36 vs 0.66 for base with `language="ar"`, 2.5 s median.
- feat(mobile): Arabic in Settings (العربية) and from the dashboard; spoken and announced
  messages in Arabic (VoiceOver label and hint of the Ask area, "I didn't hear anything", SOS,
  obstacle warnings); screen labels stay English/French; phone voice `ar-SA`; answers on
  screen right to left.
- feat(dashboard): Arabic questions, answers and OCR text right to left (`dir="auto"`); Arabic in
  the phone's language choice.
- eval: 5 Arabic questions and 5 Arabic search queries, reported per language next to English
  and French; Arabic voice clips in the speech table; metrics read Arabic words. Nov 30
  (`eval/results/2026-11-30-arabic.md`): search ar hit@1 40 %, hit@5 100 %; answers ar 3/5 by
  the automatic check, 5/5 read by hand; speech WER 36 % (dialectal) vs 47 % (small).
- docs: `docs/technical/voice.md` (transfer learning, knowledge distillation), README Arabic
  section, `mobile/README.md` section N.

## 0.11.0 — unreleased, branch feature/keeper-warnings-arabic (obstacle warnings)

- feat(streaming): obstacle warnings from the live filter's YOLO result (no second inference).
  A hazard class (person, car, bicycle, motorcycle, bus, truck, chair, bench, dog;
  `OBSTACLE_CLASSES`) at confidence ≥ 0.4 warns "close" when its largest box covers ≥ 15 % of
  the frame with its centre in the middle third. It warns "approaching" when the box grew ≥ 30 %
  in area compared with 3 pictures earlier. Cooldown 8 s per class. Event `obstacle.warning`
  on `/ws/events` and on the phone's WebSocket, with phrases in en/fr/ar that pass the safety
  filter; `GET /api/obstacles/recent`. "Approaching" counts only once the box covers at least
  5 % of the frame (`OBSTACLE_APPROACH_MIN_AREA`), so small distant boxes that jitter are ignored.
- feat(mobile): a distinct `obstacle` sound (three bright beeps), then the phrase in the app's
  language: VoiceOver when it runs, else the phone's voice. Never during a question, an answer
  or an SOS (dropped). Settings → Warnings → Obstacle warnings (on by default), reported to the
  dashboard and switchable from it.
- feat(dashboard): Obstacle warnings panel (recent warnings); switch in Phone settings.
- test: rule (size, centre, growth, gaps, confidence, other classes), cooldown, reset, every
  phrase through the safety filter, delivery to the bus and the phone; phone message parsing,
  language choice, busy/off, setting; dashboard list.
- docs: `docs/technical/obstacles.md`, `docs/diagrams/obstacles.md`, `mobile/README.md`
  section M.

## 0.10.0 — unreleased, branch feature/keeper-warnings-arabic (keeper exception)

- feat(processing): keeper exception, requested by the instructor and **off by default**. One
  keeper is enrolled with a name, consent and 3–5 photos; only the name and one OpenCV SFace
  embedding per photo are stored, never the photos. While it is on, a face stays unblurred only
  on a very confident match: cosine ≥ 0.50 against 2 of the enrolled faces (OpenCV recommends
  0.363), face ≥ 60 px, YuNet score ≥ 0.8. Applied in the live filter, in pipeline step 4 and
  in the re-check. Every other face is compared in memory, discarded and blurred; no other
  embedding is ever stored. YuNet boxes now carry the 5 face landmarks.
- feat(assistant): answers may name the keeper ("Jason is in front of you"); strangers are "a
  person". Gemini never gets the keeper's face. Live, it gets a copy with the keeper blurred
  too. Stored frames have their `keeper_boxes` blurred and re-checked before sending (not sent
  if a face is left). The name goes as text.
- feat(api): `GET/POST/DELETE /api/keeper`, `PUT /api/keeper/exception`, event
  `keeper.changed`. Delete removes the keeper, the embeddings and every stored frame that showed
  the keeper. Known limit: without `API_TOKEN`, anyone on the LAN can enrol or delete.
- feat(dashboard): Keeper panel (enrol with consent, switch, delete). feat(mobile): Settings →
  Keeper exception switch (server setting, applied at once).
- db: migration `0009` (`keepers`, `keeper_embeddings` vector(128), `frames.keeper_visible`,
  `frames.keeper_boxes`); `alembic downgrade 0008` returns to the 0.9.3 schema.
- test: rule, pipeline, re-check, live and model copies with a fake recogniser; real photos
  (keeper unblurred, looking down blurred, wall faces and 8 synthetic strangers at 80–400 px
  blurred, alone and next to the keeper; everything blurred when off); end to end against the
  database (only the keeper's 3 embeddings exist). `10_02_29` / `10_02_59` left out of every
  face test.
- docs: `docs/technical/keeper.md`, `docs/diagrams/keeper.md`, rule 3 in CLAUDE.md, README
  privacy section and demo steps (phone picture size 1280 × 720).

## 0.9.3 — unreleased (quick tap answered in the answer voice)

- fix(mobile): a quick tap-tap (under 0.4 s of recording) is now sent like any question, so the
  server's "I didn't catch that" comes in the ElevenLabs voice after the thinking tone, instead
  of the iPhone voice at once. If the server cannot read so short a recording, the phone says
  "I didn't hear anything" itself and returns to Ready (not a Problem). No speech for 5 s still
  sends nothing.

## 0.9.2 — unreleased (SOS from the phone)

- feat(mobile): SOS — a 1.2 s long press on the Ask area (or the VoiceOver action "Send SOS"),
  in any state, stops what is going on and starts a spoken 3-2-1 countdown that a tap cancels;
  then `POST /api/sos` (the dashboard's red banner and alarm) and the app offers to call the
  keeper (Settings → Emergency: name and number, kept on the phone only, never reported to
  the server or the dashboard). Sending never blocks the call offer (no server, no network, a
  refused token, or a server that no longer knows the session — then sent without it).
- test(mobile): countdown, cancel, sending, number cleaning, messages (en/fr), keeper never in
  the dashboard report.
- fix(dashboard): below 1280 px (or a 150 % screen scale) the page no longer grows sideways to
  the width of the filmstrip; the one-column layout keeps its column to the window width.

## 0.9.1 — unreleased (ElevenLabs voice)

- feat(assistant): the answer is spoken by ElevenLabs (`eleven_flash_v2_5`, voice "Sarah",
  English and French), server side only; the MP3 comes back as base64 in the answer when the
  app asks for it. No key, an error, no audio within 3 s or `ELEVENLABS_DAILY_CHAR_LIMIT`
  (3000 characters a day): the app speaks with its own voice, as before. Tap to stop works for
  both. Characters, credits and audio size per answer (migration `0008`), characters today on
  `/api/system/status` and the dashboard header.
- 10 real answers from the Nov 29 evaluation (5 en, 5 fr, 34-158 characters), office network, `eleven_flash_v2_5`, `mp3_22050_32`: added delay median **270 ms**, p95 **569 ms**; audio median **19.3 kB** (about 26 kB as base64 in the answer); **0.40 credits per character**, median **32 credits per answer**.
- test: mock voice tests; one real call with `RUN_ELEVENLABS_TESTS=1`; `scripts/tts_bench.py`.
- docs: "Voice by ElevenLabs" in the README and the app's About text.

## 0.9.0 — unreleased (dashboard "control room", phone settings, SOS)

- fix(mobile): the Ask area and the buttons were invisible on the iPhone (NativeWind drops a
  style written as a function of `pressed`); plain styles and a test that forbids them.
- feat(dashboard): SeeSay "control room" with Tailwind CSS v4 and shadcn/ui — header with the
  phone, privacy filter, Gemini today, strategy and version; portrait live view with a stall
  banner; question history with a step-time bar and source score parts; privacy panel;
  system panel; filmstrip with badges, keyboard navigation and a frame drawer; collapsible
  events; evaluation page (eval/results/*.json at build time); dark by default, light and
  large-text switches; theme contrast checked (AA). `docs/technical/dashboard.md`.
- feat(system): `faces_blurred_today` on `/api/system/status` (from pipeline_events, counts
  frames already deleted).
- feat(phone): the app reports its settings over `/ws/publish`; the dashboard changes them
  (`PUT /api/phone/settings`, needs `API_TOKEN`), the app applies them at once and confirms.
  New phone settings: voice on/off, speech rate, volume.
- feat(sos): `POST /api/sos`, `GET /api/sos`, `POST /api/sos/{id}/seen` (in memory); a red
  banner with the time and the newest stored (blurred) picture and an alarm until "Seen".
- docs(eval): minimal thinking — 18/20 correct as before, model p95 7.7 → 3.0 s.

## 0.8.1 — unreleased (from the iPhone questions of Nov 26)

- feat(assistant): "repeat" — "repeat", "say it again", "I didn't hear", "répète", "redis",
  "je n'ai pas entendu" → the session's last answer is said again word for word, in its own
  language, with no model call and no quota (`status = repeated`, `nothing_to_repeat` when
  there is none). Migration `0007` allows `questions.intent = 'repeat'`. Before, "I couldn't
  hear the answer, can you repeat it?" went to Gemini as a new question.
- perf(assistant): `GEMINI_THINKING_LEVEL` (default `minimal`) — 3 of 7 short questions spent
  7–10 s in the model step with the model's own thinking default. Not yet measured with
  Gemini.
- feat(voice): Whisper hint phrases (`STT_HINTS_EN` / `STT_HINTS_FR`, faster-whisper
  `hotwords`), in the question's language only; with Detect the language is found first.
  Whisper base had heard "press" for "pass" and "in" for "is". Synthetic clips: no change in
  errors (0) or time with the language given; Detect about 0.3 s slower.
- fix(dashboard): the phone timing reads "after the question ended"; the history shows
  "repeated the last answer" and "nothing to repeat".

## 0.8.0 — unreleased (phone app redesign, tap-to-talk)

- feat(mobile): tap-to-talk replaces hold-to-talk. Most of the main screen is one Ask area:
  a tap starts listening (VoiceOver says "Listening" first, then the rising tone); listening
  ends after the set silence once speech was heard (expo-audio metering), at the time limit
  (15 s) or on a second tap → falling tone, upload. No speech in 5 s → "I didn't hear
  anything", nothing sent. A tap while the answer is spoken stops it; a tap while thinking is
  ignored ("Still thinking"). VoiceOver magic tap (two-finger double-tap) = tap the Ask area.
- feat(mobile): five states — Ready, Listening, Thinking, Speaking, Problem — each with a
  colour (black text on it, contrast ≥ 7:1, WCAG AAA, checked by a test), an icon, a word, a
  sound and a VoiceOver announcement. Text 20 pt and up; it follows the iPhone's text size.
- feat(mobile): streaming starts by itself when the app opens (Stop / Start in the top
  strip, next to a small 9:16 camera preview); the stream's sounds and announcements are held
  while a question is asked or answered. Settings pauses the camera; it restarts on return.
- feat(mobile): Settings in three groups (Server, Asking, Camera); new: silence length
  (1–3 s), microphone level (quiet / normal / noisy) and longest question (10–30 s).
- feat(mobile): the technical numbers moved to the Tests screen ("Tests and numbers"), with a
  microphone level meter to tune the silence detection on the iPhone.
- build(mobile): NativeWind 4.2.7 (Tailwind 3.4) for styling, with Reanimated 4.7.1 (in Expo
  Go; no native module added) and @expo/vector-icons for the icons. Colours in one palette
  (`src/lib/palette.json`) shared by Tailwind and the code.
- docs(eval): decided — the face re-check stays exactly as it is; rare whole-picture blurs
  are accepted as a known limit (privacy first).

## 0.7.1 — unreleased (prompt: OCR is a hint)

- fix(assistant): the prompt tells the model that the OCR text is an automatic reading that
  may be wrong, to read the text in the picture itself and never add text it cannot see.
  Re-run: 18/20 answers correct (17/20 before; the gain is a former 503), no regression.
- feat(eval): `--tag` names a run's files; the script uses the app's one retry after a 503.
- Found: the face re-check sometimes blurs text or a whole picture (a 0.346 "face" covering
  a 600x800 photo); kept as it is, documented in `docs/technical/evaluation.md`.

## 0.7.0 — unreleased (evaluation)

- feat(eval): `scripts/evaluate.py` measures OCR (word recall / precision), objects
  (precision / recall), privacy (no detectable face stored; false blurs by source), search
  (hit@1, hit@5, MRR, en + fr), answers (correct, language, length, safety, "not sure"; mock
  or Gemini, paced, same 503 retry as the app) and speech-to-text (WER, base vs small).
  Writes `eval/results/<date>.md`, `.json` and an answers sheet to grade by hand.
- feat(eval): labelled data in `eval/` (objects, 22 search queries, 20 questions), 6
  synthetic French signs (`make_synthetic_signs.py`), voice clips from the Windows voices
  (`make_voice_clips.ps1`, git-ignored output). Ground truth drafted from the images, to be
  checked by Jason.
- Results Nov 25 (CPU): OCR 71 % of words on 12 real photos; search hit@1 82 %, hit@5 100 %;
  Gemini 17/20 answers correct, 0 safety claims; 0 faces detectable in stored images.
  `docs/technical/evaluation.md`.

## 0.6.2 — unreleased (fixes from the iPhone test)

- fix(mobile): the voice recording is uploaded as an expo-file-system File (expo/fetch refused
  React Native's {uri, name, type} object: "Unsupported FormDataPart implementation").
- fix(mobile): the spoken answer is no longer cut off: the thinking tone is fully stopped (a tick
  under way stays silent), then recording off and the audio mode set, and only then the answer
  is spoken; the camera view is muted.
- feat(processing): every blurred region records its source in `pipeline_events` — face
  (YuNet score), person head area (YOLO confidence, box) or re-check.
- fix(assistant): the history shows how old a picture was when it was used (no more
  "-1 s ago" for live pictures).
- feat(assistant): one retry, only after a Gemini 503 (overloaded) — never on a 429 or another
  error, never a third request; within the time left and the quota; counted in
  `answers.provider_requests` (migration `0006`), shown as "retried after 503".
- fix(processing): no head-area backup for a person box that touches a side edge AND the
  bottom edge with its top in the lower 60 % of the frame — a hand holding a product (15 of
  16 false blurs on Nov 20). Faces are always blurred. `PERSON_HEAD_SKIP_*` in config; the
  live filter uses the same rule.

## 0.6.1 — unreleased (voice follow-up)

- chore(config): `WHISPER_MODEL` defaults to `base` (0.65–1.3 s per question on the office
  CPU; small 2.5 s).
- perf(enrichment): OCR is paused from the moment a question is received until its answer is
  returned (`ocr_skipped_question`); frames are still stored, blurred and embedded. Measured:
  no clear gain (4.8 → 4.9 s median, p95 9.3 → 7.6 s, 4 calls) — a running OCR call cannot be
  interrupted.
- feat(mobile): a soft repeating "thinking" tone when no answer arrives within 1.5 s;
  VoiceOver says "Thinking" once.
- chore(config): Gemini timeout 12 s (was 10 s).

## 0.6.0 — unreleased (search and questions; part B: voice)

- feat(assistant): voice questions — faster-whisper 1.2.1 (`WHISPER_MODEL` base | small, offline,
  DEVICE honoured); `POST /api/questions` takes a multipart .m4a; the app's language is given to
  Whisper when known, otherwise Whisper's detected language chooses the answer language. An
  empty or unsure transcript gets "I didn't catch that" in the app's language without a model
  call. The audio is decoded in memory and never stored.
- feat(database): migration `0005` — `questions.stt`, `answers.client_latency`, intent `none`.
- feat(api): `POST /api/questions/{answer_id}/timings` stores the phone's own timings.
- feat(mobile): hold-to-talk "Ask a question" button (tap to start / tap to send with
  VoiceOver), rising / falling tones, AAC mono 16 kHz recording, answer spoken with expo-speech
  in its language, silent-switch safe, speaker not earpiece; question language setting; phone
  timings shown and sent.
- feat(dashboard): voice details and phone timings in the question history.
- scripts: `ask_voice.py` (Whisper timing; the server chain with real clips).
- Measured (office CPU): Whisper base 0.83 s, small 2.46 s per clip; server chain with base
  and Gemini 2.9 s idle, 4.8 s while streaming (median). `docs/technical/voice.md`.

### part A: text questions

- feat(retrieval): `clip-ViT-B-32-multilingual-v1` text encoder (539 MB, same vector space as the
  stored CLIP image embeddings, English and French); `GET /api/frames/search` ranks visible frames
  by OCR text (pg_trgm), meaning (pgvector) and recency, top 5, newer frame wins a tie, and
  returns the score parts. A frame without OCR text still ranks by meaning and time.
- feat(assistant): `POST /api/questions` (JSON text): language en/fr, routing by keywords only
  (no keyword → "now"); "now" uses the blurred live picture only if at most 2 s old; "past"
  sends at most 5 stored blurred frames with their OCR text, labels and age.
- feat(assistant): `GeminiProvider` (google-genai 3.4, `GEMINI_MODEL`, 10 s, exactly one request
  per question, no retries) and `MockProvider`; only `BlurredJpeg` images can be sent. A 429,
  timeout or error → "I can't answer right now" in the question's language.
- feat(assistant): Gemini quota checked before each call — 15 per minute, `GEMINI_DAILY_LIMIT`
  (500) per Pacific day, honest refusal; `/api/system/status` shows `gemini_requests_today`.
- feat(assistant): mandatory safety filter on every answer (safe/safely/sûr/sans danger/en
  sécurité/آمن and variants); warnings ("unsafe", "not safe") and "pas sûr", "not sure",
  "sûrement" are kept.
- feat(database): migration `0004` — `questions`, `answers` (per-step latency, model text before
  the filter, status), `answer_sources` (frame_id ON DELETE SET NULL; rank and score kept).
  Questions and answers do not expire.
- feat(dashboard): question history panel with an ask box, source thumbnails with their score
  parts, step timings.
- test: 103 new backend tests (safety in English, French and Arabic; routing; quota; search;
  questions end to end with the mock); one real Gemini test, only with `RUN_GEMINI_TESTS=1`.

## 0.5.1 — unreleased (less OCR load on the CPU)

- perf(enrichment): OCR reads a copy with a 960 px long side (`OCR_MAX_SIDE`); boxes are
  scaled back to the stored image. About 1.7× faster on the office PC (15.4 s → 9.1 s under
  load).
- perf(enrichment): OCR only when the scene changed since the last frame sent to OCR — hash
  distance >= `OCR_SCENE_MIN_HAMMING` (16), a different set of object labels, or
  `OCR_MAX_INTERVAL_S` (10 s). Decided when the frame enters the queue; otherwise the picture
  is released at once, `ocr_skipped_unchanged` is recorded and the embedding still runs.
- `enrichment_skipped` records the OCR decision for the dropped frame; `publish_stills.py`
  prints frames read / skipped as unchanged / skipped because the queue was full.
- Measured: the enrichment queue still drops 62–78 % of frames on this CPU; the GPU laptop is
  the next step (`docs/technical/gpu-laptop.md`).

## 0.5.0 — unreleased (image pipeline: enhancement, objects, OCR, embeddings)

- feat(processing): enhancement in the recoverable bands — CLAHE when brightness is 20–40, a
  light unsharp mask when the blur score is 60–100; below 20 or below 60 the frame is still
  rejected. The stored image is the enhanced, blurred one; `frames.enhanced` and the scores
  before and after are recorded (`enhance` step). A dark frame's sharpness is judged after
  CLAHE.
- feat(processing): objects — every class from the single YOLO inference the live filter
  already ran is stored in `detected_objects` (non-person classes from
  `OBJECT_STORE_CONFIDENCE`, 0.4). No second inference.
- feat(workers): enrichment stage on its own worker — EasyOCR (en, fr) on the enhanced
  unblurred picture held in memory only; CLIP ViT-B/32 embedding from the stored blurred image;
  `frames.informative`; `frame.enriched` event. Bounded queue (4): when full, the oldest
  waiting frame is dropped and `enrichment_skipped` is recorded. An OCR or embedding failure
  keeps the frame without that data.
- feat(database): migration `0003` — `detected_objects`, `ocr_results` (trigram index),
  `frame_embeddings` (HNSW cosine index), `frames.informative`; all deleted with their frame.
- feat(api): `GET /api/frames/{id}` returns the texts and objects; `/api/system/status` reports
  `easyocr` / `clip`, the enrichment queue depth and the skipped count.
- feat(dashboard): clicking a timeline frame shows its text and object labels; updates when
  the frame is enriched.
- chore(models): `download_models.py` fetches the EasyOCR and CLIP weights, checks sizes and
  resumes a dropped connection; EasyOCR and CLIP honour `DEVICE`.
- chore(backend): `scripts/enrich_report.py` (scene photos against a ground-truth file);
  `publish_stills.py` reports enrichment busy time, wait and skipped share.
- Measured on the office PC (CPU): OCR about 8 s per 1280×720 frame, so 61 % of stored frames
  were skipped in a 60-second run with a changing scene. Options are in keyframes.md.

## 0.4.0 — unreleased (server-only processing, Expo Go app)

All processing is on the server. Expo Go is used because a custom iPhone build needs a Mac or a
paid Apple Developer account; Expo Go cannot load WebRTC, so the phone sends still pictures over
a WebSocket.

- refactor!: removed `mobile-pwa/`, the WebRTC publish offer (`POST /api/stream/offer`), the
  phone upload (`POST /api/frames`), the `hybrid` / `hybrid_ai` strategies with the `STRATEGY`
  setting, the phone-filter thresholds, `FRAME_MAX_UPLOAD_BYTES` and
  `scripts/measure_keyframes.py`. The server always samples the live stream (1 per second).
  No migration: the `strategy` and `source` columns stay and hold `server_only` / `server`.
  The strategy comparison is dropped; picture size and quality against frame rate and upload
  size are measured instead.

- feat(streaming): `WS /ws/publish` — the phone sends still pictures (JPEG, one at a time,
  acknowledged) that feed a video track, so `LatestFrameGrabber`, server sampling and the
  dashboard's WebRTC viewer work unchanged. EXIF orientation applied, oversized pictures scaled
  down, nothing written to disk. A newer connection replaces the older one at once.
- feat(streaming): each frame carries its capture time and age; `stream.stalled` /
  `stream.resumed` events after 3 s without a frame; `stream.minute` summaries (frames per
  second, mean JPEG size); the stream snapshot adds transport, JPEG size, frame age, stalled.
- feat(streaming): live privacy filter — every live picture is face-blurred on its own worker
  thread before it reaches a viewer; viewers subscribe to the blurred track only. A picture
  that cannot be blurred is withheld (`privacy.unavailable` / `privacy.restored` events, shown
  on the dashboard). `latest_blurred_frame()` is the only live frame allowed to leave the
  server (vision models); the original stays for local processing. `GET /api/stream/state`.
- perf(processing): the storage pipeline reuses the live privacy filter's face and person boxes
  when they come from the exact same picture (same frame object and size), instead of detecting
  again; without a live result it detects by itself, and the re-check on the stored JPEG always
  runs. Measured over 60 s (11 real face photos at 2 per second, live blur and pipeline both
  running): backend CPU 32.9 % → 12.3 % of all cores, live blur 387 → 124 ms, pipeline worker
  busy 563 → 74 ms per second; 28 frames stored, 28 re-checked.
- feat(auth): optional shared token (`API_TOKEN`) required on every HTTP and WebSocket request;
  `Authorization: Bearer` for the app, HttpOnly cookie via `POST /api/auth/login` for the
  dashboard; never in a URL.
- feat(mobile): new Expo SDK 58 app in `mobile/` (Expo Go, Expo Router): capture loop with
  shutter sound and animation off, reconnect with backoff to the same session, server address
  and token in settings, picture size / quality options, sound, haptic and spoken cues, test
  screen for speech in silent mode.
- feat(dashboard): stalled indicator, picture size and frame age in the stream line, minute
  summaries in the event log, token sign-in.
- chore(backend): `scripts/publish_stills.py` plays the phone without a phone.

## 0.3.0 — unreleased (Week 1, Day 3: keyframes, face blur, storage, retention)

- feat(processing): keyframe pipeline — quality check on a 640 px grey image (Laplacian variance,
  brightness, perceptual hash), YuNet face detection (threshold 0.4, full resolution plus a coarse
  pass, boxes padded 25 %), YOLO `person` boxes for the backup head blur, blur kernel scaled to
  the face size. `FramePipeline.ingest` is the only code path that writes to object storage; only
  the blurred image and a thumbnail made from it are stored; a missing or raising detector drops
  the frame. Bounded analysis queue (1 worker, `503` when full), torch/OpenCV thread caps.
- feat(processing): face re-check pass — the exact JPEG about to be stored is decoded and
  searched again at `FACE_RECHECK_THRESHOLD` (0.3); anything found is blurred and the image
  re-encoded, at most 2 rounds, and a frame that still shows a face is dropped
  (`face_recheck_failed`). The thumbnail is made from the final image. New `recheck` step in
  `pipeline_events` (duration, rounds, regions added). Found with real photos: small faces in
  printed photos on a wall scored 0.30–0.42 and stayed detectable in 8 of 11 stored images;
  with the re-check all 11 pass. `FACE_SCORE_THRESHOLD` stays at 0.4.
- feat(api): `POST /api/frames` (existing session, `image/jpeg` only, max 2 MB),
  `GET /api/frames` (only frames with `expires_at > now`), `GET /api/frames/{id}`, and
  `/image` + `/thumb` streamed through the backend (no presigned S3 URLs). Events
  `frame.stored`, `frame.rejected`, `frames.expired`. `/api/system/config` adds
  `frame_max_upload_bytes` and the phone filter settings; `/api/system/status` reports the real
  queue depth and loaded models.
- feat(workers): retention job every 60 s (mark deleted → delete objects → delete rows,
  idempotent); `server_only` sampling of the live track through the same pipeline.
- feat(database): migration `0002` — `frames`, `pipeline_events`.
- feat(mobile-pwa): keyframe filter in a Web Worker (checks a frame every 250 ms, thresholds from
  the server config) and upload of kept frames as full-resolution JPEG with scores and counters.
- feat(dashboard): frame timeline with live thumbnails; one shared events socket.
- chore(backend): `requirements.txt` without torch, `requirements-cpu.txt`,
  `requirements-gpu.txt` (not verified yet); `models/download_models.py`;
  `scripts/measure_keyframes.py`; `backend/tests/fixtures/faces/` git-ignored.
- docs: `docs/technical/keyframes.md`, `docs/diagrams/keyframes.md`.

## 0.2.0 — unreleased (Week 1, Day 2: live streaming)

- feat(streaming): WebRTC with aiortc 1.16 — `POST /api/sessions`, `POST /api/stream/offer`
  (one publisher, a new offer replaces the old one), `POST /api/stream/watch` (any number of
  viewers, each following the current publisher across phone stop/start), `WS /ws/events`
  (publisher/viewer events, fps and resolution every 2 s), `LatestFrameGrabber` (newest
  full-resolution frame in memory only). Viewer copies are downscaled to `VIEWER_MAX_WIDTH`
  (long side, default 640) at `VIEWER_FPS` (default 15). `ICE_SERVERS` configurable, empty by
  default. `/api/system/status` reports backend process CPU.
- fix(streaming): per-viewer scaler — sharing PyAV's frame-cached swscale context between
  viewer threads crashed the backend; frame pacing on a fixed schedule (15 fps, was 12–13.5).
- feat(mobile-pwa): rear camera (ideal 1280×720 @ 30) streamed over WebRTC; Start/Stop button,
  status line, clear messages for insecure page / no camera / permission denied / camera busy;
  auto-reconnect to the same session with backoff; Screen Wake Lock while streaming.
- feat(dashboard): live view with connection state, fps and resolution (getStats), automatic
  reconnect; stream event log from `/ws/events`.
- docs: `docs/technical/streaming.md`, `docs/diagrams/streaming.md`.

## 0.1.0 — unreleased (Week 1, Day 1)

- chore: root config — `.gitattributes` (LF), `.gitignore`, `.env.example`, README.
- feat(infrastructure): Docker Compose with PostgreSQL 17 + pgvector 0.8.7 and a single SeaweedFS
  4.51 container (`weed server -s3`) that creates the `frames` bucket on startup.
- feat(backend): FastAPI skeleton (Python 3.11) with settings, `GET /api/system/status`
  (database + storage checks, CPU/RAM) and `GET /api/system/config`; Alembic migration `0001`
  (extensions `vector`, `pg_trgm`; tables `devices`, `sessions`).
- feat(mobile-pwa): React 19 + Vite 8 + TypeScript 6 (strict) PWA scaffold on port 5173 with
  HTTPS (mkcert) and a proxy to the backend; Day 1 screen checks secure context, camera and server.
- feat(dashboard): React 19 + Vite 8 + TypeScript 6 (strict) dashboard on port 5174 with HTTPS and
  a backend proxy; system status panel (services, CPU/RAM, strategy) polling every 5 s.

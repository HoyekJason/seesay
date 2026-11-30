# Voice questions — technical notes (0.6.0 part B, 0.6.1)

Diagrams: [../diagrams/voice.md](../diagrams/voice.md) · questions, search, Gemini and the
safety filter: [assistant.md](assistant.md)

Since 0.8.0 the user taps the Ask area, speaks, and the question ends on silence or a second tap
(see `mobile/README.md`, "The Ask area"; the hold-to-talk notes below are the 0.6 history).
The phone sends the recording
to the server, which transcribes it with faster-whisper and answers it like a text question;
the phone speaks the answer. **Goal: the answer is heard within about 5 s of releasing the
button.**

## Components

| Where | File | What |
|---|---|---|
| backend | `app/assistant/stt.py` | `WhisperTranscriber`: decode in memory, transcribe, confidence |
| backend | `app/assistant/service.py` | `ask_voice`: transcribe → "didn't catch that" or the normal flow |
| backend | `app/api/questions.py` | multipart `POST /api/questions`; `POST /api/questions/{id}/timings` |
| backend | migration `0005` | `questions.stt`, `answers.client_latency`, intent `none` |
| backend | `scripts/ask_voice.py` | Whisper timing (`stt`), the server chain (`ask`) |
| phone | `src/components/AskArea.tsx`, `src/lib/talk.ts`, `src/lib/silence.ts` | tap to talk, silence detection, cues, speech |
| phone | `src/lib/voice.ts` | recording format, upload, phone timings |
| dashboard | `src/history/` | "voice · Whisper base · en given · 2.4 s of audio", phone timings |

## Speech-to-text (faster-whisper 1.2.1, CTranslate2)

- `WHISPER_MODEL` = `base` (the default since 0.6.1) or `small` (`faster-whisper-<name>` under `models/weights`, MIT,
  huggingface.co/Systran, fetched by `download_models.py`: base 145 MB, small 484 MB). Fully
  offline; int8 on the CPU, float16 with `DEVICE=cuda`; `STT_THREADS` (4) threads; greedy
  decoding (`STT_BEAM_SIZE=1`); voice-activity filter on (drops silence around the question).
- Audio: .m4a/AAC from expo-audio (or anything PyAV reads), decoded **in memory** and dropped
  after transcription — never written. Max `QUESTION_MAX_AUDIO_BYTES` (2 MB, 413 above) and
  `QUESTION_MAX_AUDIO_S` (30 s, 422 above).
- **Language:** if the app sends `lang` (the user chose English, French or Arabic), it is
  given to Whisper. Otherwise Whisper detects it among the three (the most likely of them);
  the language used (given or detected) chooses the answer's language. Arabic is transcribed
  by its own model (0.12.0, below).
- **Hints (0.8.1):** a few typical questions are given to Whisper as context before the audio
  (faster-whisper `hotwords`; `STT_HINTS_EN`, `STT_HINTS_FR`; empty = none), only in the
  question's language. When the language is not given it is detected first
  (`detect_language`), then the audio is transcribed in that language with its hints: mixed
  English + French hints made Whisper write 2 of 12 English clips in French. On the 12
  synthetic English clips: no word wrong with or without hints (given and detected); with the
  language given the time is the same (1.26 s vs 1.23 s median), in Detect mode about 0.3 s
  longer (2.66 s vs 2.36 s, PC busy). Why: on the iPhone (Nov 26) Whisper base heard "press"
  for "pass" and "in" for "is"; whether it now hears them right is to be checked on the
  iPhone (the synthetic clips are clean). "press" and "button" are in the hints so they are
  not lost. `questions.stt.hints` says whether hints were used.
- **"I didn't catch that":** when the transcript is empty, its mean token log-probability is
  below `STT_MIN_AVG_LOGPROB` (−1.0) or Whisper's no-speech probability is above
  `STT_MAX_NO_SPEECH_PROB` (0.6), the answer is "I didn't catch that. Please ask again." /
  "Je n'ai pas compris. Pouvez-vous répéter ?" in the **app's language** (`app_lang`: English
  unless the user chose French) — no routing, no search, no Gemini call. Stored with
  `intent = none`, `status = not_understood`. Room noise gives this in about 0.3 s.
- What is stored per question (`questions.stt`): model, the transcript, language, given or
  detected (+ probability), mean log-probability, no-speech probability, audio length,
  transcription ms. Never the audio.
- One transcription at a time (lock); it runs in a worker thread, never on the event loop.
  Loaded once at startup (`models_loaded.whisper`); without a model, voice questions get 503.

## Arabic (0.12.0)

- **Speech to text, Arabic only:** `oddadmix/whisper-small-arabic-dialectal` (Apache-2.0,
  huggingface.co, pinned revision `2c7d170`). It is OpenAI's whisper-small **fine-tuned** on
  Arabic speech, dialects included (Lebanese among them) — an example of **transfer learning**:
  a model trained on 680 000 hours of many languages is adapted to one language family with
  far less data, keeping what it learned about speech in general. Converted to CTranslate2
  int8 (`whisper-small-arabic-dialectal-ct2`, 248 MB; the 967 MB original was deleted) with
  `download_models.py --arabic`. Folder: `WHISPER_ARABIC_MODEL`; without it Arabic falls back
  to the main model with `language="ar"`. English and French stay on base.
- **Routing:** the app's language (Settings → Language → العربية) is given to Whisper; in
  Detect mode the base model detects among English, French and Arabic, and Arabic audio is
  then transcribed by the Arabic model. `questions.stt.model` says which model wrote it.
- **Measured (Nov 30, office PC, CPU):** 7 synthetic clips made with ElevenLabs (5 in Modern
  Standard Arabic, 2 in Lebanese). Word error rate 0.36 with the dialectal model, 0.66 with
  base and `language="ar"`; all 7 detected as Arabic in Detect mode; time median 2.5 s
  (language given) and 3.1 s (detected), against 0.8 s / 1.5 s for base. The word error
  rate counts spelling variants as errors: "عالباب" heard as "على الباب" (same words) is two
  errors. Synthetic voices are a best case; real Lebanese speech is not measured.
- **Answers:** in Modern Standard Arabic, even for a question asked in a dialect (prompt). The
  fixed sentences ("I'm not sure", "I didn't catch that", ...) and the safety filter's
  fallback have Arabic versions. The safety filter removes Arabic short vowels before
  matching, and also blocks بلا / دون / بدون / لا خطر ("without danger") and مأمون.
- **Arabic style (0.13.2):** Standard (default) or Lebanese, a phone setting reported to the
  server. Lebanese: the prompt asks for "Lebanese Arabic (the spoken Lebanese dialect), written
  in Arabic script, not Modern Standard Arabic and not in Latin letters", still 1 to 2
  sentences; `prompts.variant()` gives "ar-lb" for the fixed sentences, "not sure" (مش متأكد),
  ages ("من شي 5 دقايق"), the safety fallback and the warning phrases. Stored questions keep
  `language = "ar"`. Speech recognition is unchanged (the Whisper model is already dialectal).
- **Voice:** ElevenLabs Flash v2.5 speaks Arabic (`language_code = ar`). The phone's own voice
  (fallback) uses `ar-SA` — to be checked on the iPhone (it needs an Arabic voice installed:
  Settings → Accessibility → Spoken Content → Voices → Arabic).
- **Search:** unchanged — the multilingual CLIP text encoder already maps Arabic queries into
  the image space. It was trained by **knowledge distillation**: a multilingual student model
  learned to give the same vectors as the English CLIP teacher for translated sentences, so
  an Arabic query lands next to the English one (and the images) without any Arabic image
  data.
- **Not covered:** OCR does not read Arabic script (EasyOCR's Latin model); Arabic signs are
  only described by Gemini from the picture.

## API

```
POST /api/questions  multipart/form-data
     audio      the recording (.m4a)              required, ≤ 2 MB, ≤ 30 s
     session_id the stream's session              optional (404 if unknown)
     lang       en | fr                           optional: given to Whisper, else detected
     app_lang   en | fr                           optional: language of "I didn't catch that"
  -> same answer object as a text question, plus input = "voice" and stt {...};
     latency_ms adds upload_read, stt_decode, stt
POST /api/questions/{answer_id}/timings   JSON, all optional, ms (204; 404 unknown; 422 extra field)
     stop_to_file_ms, upload_ms, response_to_speech_ms, speech_ms, stop_to_speech_ms, audio_bytes
```

The JSON text question is unchanged. The access token (Bearer header) applies to both.

## Phone (Expo Go)

- **Hold to talk:** the big "Ask a question" button (160 pt high; Start/Stop is now 110 pt).
  Press → rising tone, recording starts. Release → falling tone, the question is sent. Under
  0.4 s is treated as a slip ("Hold the button while you speak"); recording stops by itself at
  30 s.
- **VoiceOver:** a hold gesture is unreliable with VoiceOver, so while a screen reader runs the
  same button works as tap to start, tap again to send; label and hint change with the state
  ("Ask a question" / "Send question"). "Listening" is shown but not announced — it would be
  recorded.
- **Recording format:** AAC in .m4a, mono, 16 kHz, 32 kbit/s — what Whisper uses, 7–10 kB for a
  2–3 s question.
- **Audio session:** `allowsRecording: true` while recording, then **back to false before
  speaking** — while recording is allowed iOS routes playback to the earpiece.
  `playsInSilentMode: true` throughout, so the answer is heard with the silent switch on.
- **Waiting (0.6.1):** if no answer has arrived 1.5 s after the question was sent, a soft
  "thinking" tone (140 ms, low volume) repeats every 1.2 s until the answer arrives or the
  request fails; VoiceOver says "Thinking" once ("Je réfléchis" in French).
- **Answer:** spoken with expo-speech in the answer's language (`en-US` / `fr-FR`); a new
  question stops the current answer.
- **Question language** (Settings): Detect (default) / English / Français. Detect costs about
  0.7 s more on this PC (see below) — choose the language when it is known.
- **Phone timings:** the app notes the moments (button released, file ready, request sent,
  answer received, speech started, speech finished), shows "answer heard X s after release" and
  sends them to `/timings` after the answer is spoken. They appear in the dashboard history.

## Measurements (office PC, Nov 17; CPU only)

Clips: 6 English questions × 2 Windows voices (David, Zira), converted to the app's format
(AAC mono 16 kHz 32 kbit/s, 7–10 kB, 2.0–2.7 s), plus 2 s of room noise. No French voice is
installed on this PC, so **French is not measured here** — the iPhone test covers it.

### Whisper alone (no other load; 3 runs per clip, 4 threads, greedy)

| Model | Language given | Language detected | Words recognised | Load |
|---|---|---|---|---|
| base | **0.83 s** (p95 0.91) — 0.34 s per s of audio | 1.55 s (p95 1.58) | 12/12 clips, 100 % | 0.8 s |
| small | 2.46 s (p95 2.68) — 1.02 s per s of audio | 4.73 s (p95 4.86) | 12/12 clips, 100 % | 1.6 s |

Room noise: "not understood" with both (no text). Detection costs a second pass here
(+0.7 s base, +2.3 s small).

### The server chain, upload received → answer returned (Whisper base, language given)

| Run | Whisper | Gemini | Everything else | Total median / p95 | n |
|---|---|---|---|---|---|
| mock, frames streaming | 1.60 s | — | 0.3 s | **1.9 / 2.6 s** | 13 |
| Gemini, frames streaming (run 1) | 1.36 s | 6.2 / 10.0 s | 0.4 s | 7.0 / 12.0 s | 13 |
| Gemini, no stream | 0.65 s | 2.0 / 2.2 s | 0.3 s | **2.9 / 3.2 s** | 4 |
| Gemini, frames streaming (run 2) | 1.26 s | 3.1 / 7.5 s | 0.4 s | 4.8 / 9.3 s | 4 |

"Everything else" = decoding (0.28 s under load), embedding 70–80 ms (past only), search
10–20 ms, frames 20–50 ms, quota 15 ms, safety < 1 ms, store 15–25 ms. In run 1, 2 of 12
Gemini calls hit the 10 s timeout ("I can't answer right now"). Gemini answered the target
questions correctly (e.g. "About 3 minutes ago, the sign on the wall read 'akes time., like el
Spolsky'" — the wall quote, partly outside the frame).

**Why the streaming runs are slower:** with frames streaming, the live blur, the storage
pipeline and OCR share the CPU: Whisper takes about twice as long (0.65 → 1.3 s). Gemini was
also slower, but the backend stayed responsive (an in-memory request: 3 ms idle, 4–10 ms while
streaming), so part of Gemini's spread is Google's own latency (1.6–3.2 s for six direct
calls, 10 s timeouts in another run). Two settings were tried on six direct calls and do not
help: minimal "thinking" (this model uses no thinking tokens anyway) and 768 px images (the
token count per image does not change).

Gemini requests used for this report: 26 (12 + 6 + 4 + 4), plus 4 in part A. Each counts in
`gemini_requests_today`.

### The whole chain, button released → answer heard (estimate)

| Step | Idle server | Server streaming | Measured where |
|---|---|---|---|
| recording stop → file ready | ~0.1 s | ~0.1 s | phone — to measure |
| upload 7–10 kB + response over Wi-Fi | ~0.1 s | ~0.1 s | phone (round trip 25–33 ms per picture, Nov 16) |
| Whisper base (language given) | 0.65 s | 1.3 s | server |
| routing, search, safety, storage | 0.3 s | 0.4 s | server |
| Gemini | 2.0 s (p95 2.2) | 3.1 s (p95 7.5) | server |
| answer received → speech starts | ~0.2–0.5 s | ~0.2–0.5 s | phone — to measure |
| **Total** | **≈ 3.4–3.7 s** | **≈ 5.2–5.5 s median, ~10 s at p95** | |

The phone steps are estimates until the iPhone run; the app reports them (`/timings`).

### 0.6.1: OCR paused while a question is answered

From the moment a question request is received until its answer is returned, the
enrichment worker skips OCR (`ocr_skipped_question`); frames are still stored, blurred and
embedded. The Gemini timeout is 12 s (was 10 s). Same 4 spoken past questions as run 2
above, frames streaming, Whisper base, Gemini:

| | Whisper | Gemini | Total median / p95 | n |
|---|---|---|---|---|
| 0.6.0 (run 2) | 1.26 s | 3.1 / 7.5 s | 4.8 / 9.3 s | 4 |
| 0.6.1, OCR paused | 1.21 s | 3.1 / 6.0 s | 4.9 / 7.6 s | 4 |

The pause worked (in that 70 s stream: 24 frames skipped OCR during the questions, 13 were
read outside them, all stored ones embedded unless dropped by the full queue) but **did not
measurably shorten the answer**: an OCR call already running when a question arrives (4–9 s)
cannot be interrupted, and the live blur and storage pipeline keep the CPU busy (backend
40 % of all cores). With 4 calls the difference is within noise. Gemini requests: 4
(28 through the backend today, plus 6 direct test calls).

## Recommendation for this PC

- **`WHISPER_MODEL=base`** (the default since 0.6.1; a local `.env` line overrides it). `small` alone takes 2.5 s (4.7 s with detection) of the 5 s budget
  on this CPU; `base` takes 0.65–1.3 s and recognised every word of the clean English clips.
  Not measured yet: real voices, French and street noise, where `small` is more accurate — check
  with the iPhone test; on the GPU laptop `small` (or larger) is the better choice.
- **Choose the question language in the app when it is known** (saves 0.7 s with base).
- **The 5 s goal is met with an idle server (~3.5 s) and only at the median while streaming
  (~5.3 s); Gemini's slow calls (7–10 s, and timeouts) miss it.** Pausing OCR during a question
  (0.6.1) did not measurably help; the GPU laptop is the remaining step.

## Tests

- `tests/api/test_voice_db.py` (real PostgreSQL, fake Whisper): transcribed then answered; the
  app's language passed to Whisper; detected French → French answer; empty / low-confidence /
  no-speech → "I didn't catch that" in the app's language with no model call; 413, 422 (no
  audio, bad language, undecodable audio), 503 without a model; phone timings stored and shown.
- `tests/assistant/test_whisper_real.py`: the app's m4a format decodes in memory; empty,
  non-audio and too-long audio refused; room noise is "not understood" with the real model.
- Phone: `src/lib/voice.test.ts` — recording format, languages, the multipart fields, upload
  with the token header, error message, timings.

## How to verify on the iPhone (mobile/README.md, section H)

1. Backend with `WHISPER_MODEL=base`; app Settings → Question language: Detect.
2. Start streaming. Hold "Ask a question", say "What is in front of me?", release → rising
   tone, falling tone, then the answer spoken in English; the details line shows "answer heard
   X s after release".
3. "What was written on the wall earlier?" → the answer says how long ago.
4. Same two in French ("Qu'est-ce qu'il y a devant moi ?", "Qu'est-ce qui était écrit sur le
   mur tout à l'heure ?") → answers spoken in French.
5. Hold the button without speaking → "I didn't catch that".
6. Silent switch on → the answer is still heard, through the speaker.
7. VoiceOver on → double-tap to start, double-tap to send.
8. Dashboard → Questions: each question with "voice · Whisper base · …" and the phone timings.

## ElevenLabs voice (0.9.1)

Server side only (`assistant/tts.py`): the key stays in `.env`, never in the app.

- **Model:** `eleven_flash_v2_5` — the lowest-latency ElevenLabs model that speaks English and
  French (32 languages, `fr` included; ~75-100 ms model time per ElevenLabs; 0.5 credit per
  character list price). `eleven_v4_turbo` is as fast per the models page but not cheaper.
  Voice: premade "Sarah" (`EXAVITQu4vr4xnSDxMaL`), `language_code` = the answer's language.
  ElevenLabs lists French for this model; how the French sounds is to be judged by ear.
- **Flow:** the app sends `tts=1` with a voice question when its own voice setting is on.
  After the safety filter the server calls ElevenLabs (timeout `ELEVENLABS_TIMEOUT_S` 3 s, no
  retry) and returns the MP3 as `audio_base64` in the answer, with `voice: "elevenlabs"`. No
  key, an error, a timeout or the daily limit: no audio, `voice: "device"`, `voice_note` says
  why. The app plays the MP3 with expo-audio (speech rate and volume settings applied); if it
  has not started after 3 s or the player fails it speaks with expo-speech. A tap stops either.
  Dashboard text questions never ask for audio.
- **Daily limit:** `ELEVENLABS_DAILY_CHAR_LIMIT` (3000) characters since local midnight, summed
  from `answers.tts_chars` (migration `0008`) and checked before each call. `tts_credits`
  (ElevenLabs' `character-cost` header) and `tts_bytes` are stored; `/api/system/status` and
  the dashboard header show characters today.
- **Measured (Nov 29, `scripts/tts_bench.py`):** 10 real answers from the Nov 29 evaluation (5 en, 5 fr, 34-158 characters), office network, `eleven_flash_v2_5`, `mp3_22050_32`: added delay median **270 ms**, p95 **569 ms**; audio median **19.3 kB** (about 26 kB as base64 in the answer); **0.40 credits per character**, median **32 credits per answer**.
- **Budget:** the free plan's 10,000 credits a month is about 25,000 characters, about 310
  answers. At 3000 characters a day (about 1,200 credits) the month is used up in about 8
  days of full use; about 800 characters a day would last the month. The API key cannot read
  the plan's balance (it lacks the `user_read` permission), so the count is ours.
- **Tests:** `MockTts` in `tests/api/test_questions_db.py` (audio, not asked, error, timeout,
  daily limit); one real call with `RUN_ELEVENLABS_TESTS=1` (`tests/assistant/test_elevenlabs_real.py`).

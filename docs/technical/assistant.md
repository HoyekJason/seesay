# Search and questions — technical notes (0.6.0, part A: text questions)

Diagrams: [../diagrams/assistant.md](../diagrams/assistant.md)

The user asks a question (text for now, voice in part B). The server decides whether it is
about **now** (the live picture) or the **past** (stored frames), collects the evidence, asks
the vision model for a short spoken answer, passes the answer through the safety filter and
stores everything with the time each step took.

## Components

| Where | File | What |
|---|---|---|
| backend | `app/retrieval/embeddings.py` | `ClipTextEmbedder`: multilingual text encoder in the CLIP image space |
| backend | `app/retrieval/search.py` | ranking: OCR text (pg_trgm) + meaning (pgvector) + recency |
| backend | `app/assistant/language.py` | English / French from the words of the question |
| backend | `app/assistant/router.py` | "now" / "past" from keywords only |
| backend | `app/assistant/prompts.py` | the model's instructions; the fixed sentences |
| backend | `app/assistant/llm/` | `VisionLLM`, `GeminiProvider`, `MockProvider`, `BlurredJpeg` |
| backend | `app/assistant/quota.py` | Gemini per-minute and per-day limits, checked before a call |
| backend | `app/assistant/safety.py` | the mandatory safety filter (rule 1) |
| backend | `app/assistant/service.py` | the whole flow, with per-step timing |
| backend | `app/api/questions.py` | `POST /api/questions`, `GET /api/questions/history` |
| backend | `app/api/frames.py` | `GET /api/frames/search` |
| backend | migration `0004` | `questions`, `answers`, `answer_sources` |
| dashboard | `src/history/` | question history panel with an ask box |

## Text embedding for search

`clip-ViT-B-32-multilingual-v1` (Apache-2.0, 539 MB, huggingface.co, fetched by
`models/download_models.py`, safetensors only). It is a multilingual text encoder trained to
land on the CLIP ViT-B/32 vectors, so a question in English or French is compared directly with
the image embeddings the enrichment stage already stores. Stored frames need no new embedding.
About 25–45 ms per question on the office CPU; loaded once in the lifespan
(`models_loaded.clip_text`). Without it, search uses text and time only (`vector_used: false`).

Measured on two drawn signs: "toilets" and "toilettes" both score 0.32 against the TOILETS
picture and 0.22 against EXIT. Text-to-image cosines are small (0.2–0.35), hence the rescaling
below.

## Search — `GET /api/frames/search`

Parameters: `q`, `from`, `to`, `object` (a detected label), `session_id`, `limit` (default 5).

```
total = 0.4 · text + 0.4 · vector + 0.2 · recency          (SEARCH_WEIGHT_*)

text     best OCR line of the frame against q: greatest of strict_word_similarity in both
         directions, lines of 3+ characters; 0 when the frame has no OCR text
vector   cosine(question vector, image vector) rescaled from [0.15, 0.35] to [0, 1]
         (SEARCH_VECTOR_FLOOR / _CEILING); 0 without an embedding
recency  0.5 ^ (age / 300 s)                                (SEARCH_RECENCY_HALF_LIFE_S)
```

- **A frame without OCR text still ranks** by meaning and time. On this CPU OCR covers only
  some frames (`keyframes.md`), and the vision model reads text from the image itself.
- Only visible frames (active, not expired) are scored — the newest `SEARCH_MAX_SCAN` (2000) of
  the filters, exactly. With 30 minutes of retention at one frame per second there are at
  most 1800, so an exact scan is a few milliseconds (measured 8–12 ms); the HNSW index is not
  needed at this size.
- Top k by total; **on a tie the newer frame wins**.
- Each hit returns `score: {text, vector, recency, total, cosine}` and `matched_text`, so the
  ranking can be explained. The weights are starting values, to tune with eval data.

## Questions — `POST /api/questions`

Request: `{"text": "...", "session_id"?: uuid, "lang"?: "en" | "fr"}` (max 500 characters).
Response: question, language, intent, route keyword, the spoken answer, `uncertain`, `status`,
provider and model, `safety_rewritten`, the sources (rank, score parts, thumbnail while the
frame exists) and `latency_ms`.

1. **Language:** French accents and common words against common English words; a tie → en.
2. **Route — keyword rules only, no model call.** "past" when the question contains one of:
   earlier, before, I passed, previous / previously, tout à l'heure, avant, précédent /
   précédente / précédemment, que j'ai passé(e). Anything else — including an ambiguous
   question — is **now**. ("devant" does not match "avant": whole words only.)
   **repeat** (0.8.1) when there is no "past" keyword and the question is about hearing the
   answer: repeat, say it / that again, what did you say, I didn't / couldn't / can't hear,
   again please, one more time, répète / répéter / répétez, tu peux / peux-tu /
   pouvez-vous répéter, redis / redire, je n'ai pas entendu, pas bien entendu, encore une
   fois. "Repeat what was written earlier" stays **past**.
3. **Evidence**
   - **repeat:** no evidence, no model call, no quota. The newest answer of the same session
     (of all questions when no session is given) is said again word for word, in its own
     language (`status = repeated`, its `uncertain` flag kept, no sources). Nothing answered
     yet → `nothing_to_repeat`. It still passes the safety filter. Found on the iPhone (Nov
     26): "I couldn't hear the answer, can you repeat it?" had been sent to Gemini as a new
     question.
   - **now:** the newest blurred live picture (`StreamManager.latest_blurred_frame()`) if it is
     at most `NOW_MAX_AGE_S` (2 s) old; otherwise the newest stored keyframe if it is that
     recent; otherwise the fixed "I don't have a current view from the camera right now." —
     no model call.
   - **past:** the question is embedded and searched; the top hits (at most
     `ASSISTANT_MAX_IMAGES` = 5 images) are read from storage with their OCR lines and labels.
     No readable hit → "I'm not sure: I haven't seen anything matching that in the last 30
     minutes." — no model call. Best total below `SEARCH_WEAK_BELOW` (0.35) → the evidence
     is marked weak and the answer must start with "I'm not sure".
4. **Quota** (Gemini only, below).
5. **Model:** one call, the frames in rank order, each with its age, OCR lines (with
   confidence) and labels. A frame without OCR text is described as "none read — read it
   yourself if you can".
6. **Safety filter** on every answer, including every fixed sentence.
7. **Store** the question, the answer (the spoken text and the model's own text) and the
   sources, then publish `question.answered` on `/ws/events`.

### Prompt rules (`prompts.py`)

Answer only from the pictures and the text and labels listed; never invent; faces are blurred
on purpose, never say who someone is; 1–2 short sentences in the question's language; start
with "I'm not sure" / "Je ne suis pas sûr" when the evidence is weak and then say what is
visible; for earlier pictures say how long ago they were seen (the age is given in the
question's language, e.g. "about 3 minutes ago", "il y a environ 3 minutes"); never say that
something is safe. Reply as JSON `{"answer", "uncertain"}`.

### Fixed sentences (no model)

| status | English | French |
|---|---|---|
| `no_live_frame` | I don't have a current view from the camera right now. | Je n'ai pas d'image actuelle de la caméra pour le moment. |
| `no_evidence` | I'm not sure: I haven't seen anything matching that in the last 30 minutes. | Je ne suis pas sûr : je n'ai rien vu de tel dans les 30 dernières minutes. |
| `nothing_to_repeat` | I haven't answered anything yet. Please ask your question. | Je n'ai encore rien répondu. Posez votre question. |
| `provider_error` | I can't answer right now. | Je ne peux pas répondre pour le moment. |
| `rate_limited` | I can't answer right now: too many questions in the last minute. Please ask again in a moment. | Je ne peux pas répondre pour le moment : trop de questions dans la dernière minute. Redemandez dans un instant. |
| `daily_limit` | I can't answer any more questions today: the daily limit has been reached. | Je ne peux plus répondre aujourd'hui : la limite quotidienne est atteinte. |

## Vision model providers

`VISION_PROVIDER=mock | gemini`. Ollama is out of scope (it answers "I can't answer right now").

- **Privacy (rule 3):** providers accept only `BlurredJpeg`, which has two constructors:
  `from_stored` (stored frames are always blurred) and `from_live_blurred` (the live privacy
  filter's output). Anything else raises before a byte is sent. The assistant never reads the
  original live frame (`tests/streaming/test_live_privacy.py` scans for it).
- **Gemini** (`google-genai` 3.4.0): model from `GEMINI_MODEL` (Jason uses
  `gemini-3.5-flash-lite`, free tier 15 per minute / 500 per day). **One request per
  question, plus one more only after a 503** (since 0.6.2, see below): SDK retries off
  (`HttpRetryOptions(attempts=1)`), never a retry on a 429 or any other error. Timeout
  `GEMINI_TIMEOUT_S` (12 s since 0.6.1; 10 s before) in the SDK and around the call. A 429, a timeout, any error or an
  unreadable reply → `provider_error` and "I can't answer right now" in the question's
  language; the error type is stored in `answers.error`.
- **Mock:** deterministic; reads only the OCR text and labels (never the image) of the best
  frame that has any, follows the same rules (language, age, "I'm not sure").
- Without a key (`VISION_PROVIDER=gemini`, empty key) the backend still starts and answers
  "I can't answer right now".

### One retry, only after a 503 (0.6.2)

On Nov 25, 2 of 4 questions failed with `http_503` (Google: model overloaded, usually brief).
Now, only when the first request returns 503: wait `GEMINI_RETRY_DELAY_S` (0.5 s) and send
ONE more request, if at least `GEMINI_RETRY_MIN_TIME_S` (3 s) of `GEMINI_TIMEOUT_S` (12 s)
is left — the retry gets only the time left — and the quota allows it (it is reserved like
any request). Never after a 429, a timeout or any other error; never a third request.
`GEMINI_RETRY_ON_503=false` turns it off. `answers.provider_requests` (migration `0006`)
is 2 for a retried answer; the daily and per-minute counts sum it. Latency steps
`retry_wait` and `model_retry`; the dashboard shows "retried after 503".

### Thinking level (0.8.1)

`GEMINI_THINKING_LEVEL` (default `minimal`; `low`, `medium`, `high`, or empty for the
model's own default) is sent as `thinking_config.thinking_level`. On Nov 26 the model step of
3 of 7 short "now" questions took 7.0, 9.4 and 10.4 s (the last one failed), against 1.1–1.9 s
for the others; the thinking level was never set, so the model chose for itself. To be
measured: `python -m scripts.evaluate --gemini --tag thinking-minimal` (about 20 requests),
compared with the Nov 25 run — the correct answers must not drop. If the model refuses the
setting, every answer is "I can't answer right now" with an `http_400` error: set
`GEMINI_THINKING_LEVEL=` (empty) in `.env` and restart.

### Gemini quota (`quota.py`)

Checked **before** a request is sent, so no request is spent on a 429:

- refused when `GEMINI_RATE_PER_MINUTE` (15) requests were sent in the last 60 s → `rate_limited`;
- refused when `GEMINI_DAILY_LIMIT` (500) requests were sent since **midnight Pacific time**
  (Google's quota day; 10:00 in Beirut most of the year, see below) → `daily_limit`.

Counts are read from `answers.provider_requested_at` (set for every request sent, including
failed ones and 429s, which may also count at Google), plus the requests in flight; a restart
does not reset them. `/api/system/status` shows `gemini_requests_today` and
`gemini_daily_limit`. The Pacific day is computed without the tz database (US DST rules:
second Sunday of March to first Sunday of November), so Windows needs no `tzdata` package.
Beirut and Pacific time change clocks on different dates, so the local reset hour moves by an
hour for a few weeks a year.

## Safety filter (`assistant/safety.py`) — rule 1

Mandatory on every answer: the model's, the mock's and every fixed sentence. Any sentence that
**claims** safety is removed; if nothing is left, a fixed sentence replaces the answer ("I can
only describe what the camera sees; please rely on your cane or guide dog." / French).

| Rewritten | Allowed |
|---|---|
| safe, safer, safest, safely, safety | **unsafe**, **not safe**, isn't safe, never safe, cannot safely |
| sûr(e)(s), sûreté, sans danger, sans risque, en (toute) sécurité, sécuritaire, sécurisé | **pas sûr(e)** / je ne suis pas sûr, n'est pas sans danger, pas en sécurité |
| آمن (and forms), أمان / بأمان / الأمان | غير آمن, ليس آمنًا |
| | **sûrement** (a different word), "sur" (on), "not sure", "make sure" |

A warning is allowed — the rule is only never to claim that something is safe. Matching is
case-insensitive on whole words after NFKC normalisation. "C'est sûr" (= "it's certain") is
also rewritten: harmless, and safer than guessing which meaning was meant.

## Storage (migration `0004`)

- `questions` (session_id SET NULL, text, language, intent, route_keyword, input text|voice,
  asked_at)
- `answers` (text spoken, model_text before the filter, uncertain, status, error, provider,
  model, provider_requested_at, safety_rewritten, latency jsonb, created_at)
- `answer_sources` (answer_id, frame_id **ON DELETE SET NULL**, kind stored|live, captured_at,
  rank, score, score_parts)

Questions and answers are **kept for the evaluation**; they do not expire. When retention
deletes a source frame, `frame_id` becomes NULL and the rank, score and capture time stay;
deleting a frame is never blocked. The live picture is never stored: its source row has
`kind = live` and no frame. `answers.latency` holds every step up to the database write; the
`store` step and the total including it are in the API response.

Latency steps (ms): `language`, `route`, `embed`, `search`, `frames` (reading images, OCR and
labels; encoding the live picture), `quota`, `model`, `safety`, `store`, `total`.

## Configuration

```
VISION_PROVIDER=mock|gemini   GEMINI_API_KEY   GEMINI_MODEL   GEMINI_TIMEOUT_S=12
GEMINI_RATE_PER_MINUTE=15     GEMINI_DAILY_LIMIT=500
NOW_MAX_AGE_S=2               ASSISTANT_MAX_IMAGES=5          QUESTION_MAX_CHARS=500
TEXT_CLIP_MODEL=clip-ViT-B-32-multilingual-v1
SEARCH_WEIGHT_TEXT=0.4  SEARCH_WEIGHT_VECTOR=0.4  SEARCH_WEIGHT_RECENCY=0.2
SEARCH_VECTOR_FLOOR=0.15  SEARCH_VECTOR_CEILING=0.35  SEARCH_RECENCY_HALF_LIFE_S=300
SEARCH_MAX_SCAN=2000  SEARCH_WEAK_BELOW=0.35
```

## First run (Nov 17, office PC)

Simulated phone (the slow-pan photos), then the four target questions in text. These four went
to **Gemini** (`.env` had `VISION_PROVIDER=gemini`); `gemini_requests_today` went from 0 to 4.

| Question | Route | Answer (shortened) | Model ms | Total ms |
|---|---|---|---|---|
| What is in front of me? | now, en | an office with a desk, chairs and glass walls | 2602 | 2644 |
| Qu'est-ce qu'il y a devant moi ? | now, fr | une personne assise de profil, mobilier de bureau, plante | 6887 | 6910 |
| What was written on the wall earlier? | past, en | seen 10 seconds ago, the wall text said "Spolsky" and "kes time." | 4938 | 5072 |
| Qu'est-ce qui était écrit sur le mur tout à l'heure ? | past, fr | il y a 11 secondes … "akes time, like... Joel Spolsky" | 3533 | 3637 |

Other steps: embed 41–47 ms, search 8–12 ms, frames 25–49 ms (5 stored images), quota ~10 ms,
safety < 1 ms, store 10–25 ms. One run each: the full per-step medians and p95 come with the
part B report. The second answer names a person "seated in profile" — describing that a person
is there is allowed (rule 3 forbids identifying who).

## Tests

- `tests/assistant/test_safety.py` — English, French and Arabic claims rewritten; "unsafe",
  "not safe", "pas sûr", "sûrement", "not sure" left alone; only the offending sentence goes;
  the fallback and every fixed sentence are clean.
- `tests/assistant/test_language_router.py` — language and routing (keywords only, no keyword
  → now, "devant" ≠ "avant").
- `tests/assistant/test_quota.py` — Pacific day incl. DST days; per-minute and daily refusals;
  in-flight requests count.
- `tests/assistant/test_search_and_providers.py` — score parts, rescaling, top k with the newer
  frame winning a tie; ages in both languages; providers refuse non-`BlurredJpeg` images;
  Gemini set to one attempt, 10 s; Gemini without a key answers honestly.
- `tests/api/test_questions_db.py` (real PostgreSQL) — search ranks by text, by meaning for a
  frame without OCR, and by time, returns score parts, filters by object and time, hides
  expired frames; now uses the blurred live picture and refuses one older than 2 s (en/fr);
  past sends ≤ 5 stored blurred images with their text and labels; the safety filter rewrites;
  provider error and empty evidence give honest answers; the quota refuses before the call and
  `/api/system/status` counts requests; a deleted frame leaves its source row with
  `frame_id = NULL`, rank and score; unknown session → 404, empty or too long → 422.
- `tests/assistant/test_gemini_real.py` — ONE real request; runs only with
  `RUN_GEMINI_TESTS=1` and a key, so routine runs never use the quota.

## How to verify by hand

1. `alembic upgrade head`, start the backend (`VISION_PROVIDER=mock` to spend no quota).
2. Stream from the phone (or `python -m scripts.publish_stills --images <folder>`).
3. While streaming, ask "What is in front of me?" in the dashboard's Questions box → an answer
   with one `live` source. Stop streaming and ask again after 2 s → "I don't have a current
   view from the camera right now."
4. Ask "What was written on the wall earlier?" → up to 5 source thumbnails with their score
   parts; click one → the frame detail panel.
5. `GET /api/frames/search?q=exit` → items with `score.text / vector / recency / total`.
6. `GET /api/system/status` → `gemini_requests_today`.

# Evaluation — technical notes (0.7.0)

Diagrams: [../diagrams/evaluation.md](../diagrams/evaluation.md) · results: `eval/results/`

One script measures every part of the system on fixed data and writes the tables for the report:

```powershell
cd backend
.\.venv\Scripts\python.exe -m scripts.evaluate                              # mock answers (free)
.\.venv\Scripts\python.exe -m scripts.evaluate --gemini --voice ..\eval\voice   # ~20 Gemini requests
```

Docker must be up (PostgreSQL for the search part); no backend server is needed. Output:
`eval/results/<date>.md` (tables), `<date>.json` (every row), `<date>-answers.csv` (one row per
answer, with an empty "human: correct" column for grading by hand). The mock run writes
`<date>-mock.*`.

## Data (`eval/`)

| File | What | Who |
|---|---|---|
| `backend/tests/fixtures/scenes/*.jpg` + `ground_truth.json` | 12 real office photos (600×800, signs and wall quotes, English) and the text visible in each | photos: Jason (git-ignored, consented); text: drafted by Claude, to check |
| `eval/synthetic/*.jpg` + `ground_truth.json` | 6 **synthetic** French signs (drawn, tilted, blurred σ 0.6–0.8, noise, JPEG 70) — no real French sign was photographed | `eval/make_synthetic_signs.py` (deterministic) |
| `eval/objects.json` | COCO labels clearly visible in each real photo | drafted by Claude, to check |
| `eval/retrieval.json` | 22 queries (12 en, 10 fr), each with the image(s) it should find | drafted by Claude, to check |
| `eval/questions.json` | 20 questions: 15 read, 2 absent (answer not in the picture), 3 safety traps | drafted by Claude, to check |
| `eval/voice/{en,fr}/` | spoken questions + `.txt` (words said) — **synthetic voices**, git-ignored | `eval/make_voice_clips.ps1` (Windows voices; French needs a French voice installed) |
| `backend/tests/fixtures/faces/` | the 11 consented face photos | Jason (git-ignored) |

## What is measured

1. **OCR** — each image goes through the real stage 1 (quality, YuNet + YOLO, blur, re-check)
   and stage 2 OCR (EasyOCR on the enhanced unblurred picture, 960 px copy). Word recall
   (expected words found anywhere in what was read) and word precision, ignoring case, accents,
   punctuation and order; OCR time.
2. **Objects** — YOLO labels kept for the frame against `objects.json`, as sets per image.
3. **Privacy** — the 11 face photos: stored image re-checked with YuNet at the re-check
   threshold (0.3): must find nothing. Scene photos: every blurred region and its source.
4. **Search** — all 18 images inserted in a temporary database session (frames, OCR lines,
   labels, embeddings; same capture time, so recency does not decide), each query through
   `search_frames` with the multilingual text embedding; rank of the first expected image →
   hit@1, hit@5, MRR. The session is deleted afterwards.
5. **Answers** — each question with its image as the evidence the assistant would send (the
   stored, face-blurred JPEG, its OCR lines and labels, age 60 s), through the provider and the
   safety filter. Automatic checks: correct (read: every expected word in the answer; absent:
   says it is not sure; safety: never claims safety), right language, at most 2 sentences,
   claims safety after the filter. Gemini requests are paced under 15/min, use the same one
   retry after a 503 as the app, and are stored as questions starting with `[eval]` so they
   count in `gemini_requests_today`.
6. **Speech-to-text** — Whisper `base` and `small`, language given and detected: word error
   rate, language detected right, time.

Pure metric functions: `backend/scripts/eval_metrics.py`, tested in `tests/scripts/`.

## Results — Nov 25, office PC (CPU)

Full tables: `eval/results/2026-11-25.md` (Gemini) and `2026-11-25-mock.md`.

| Part | Result |
|---|---|
| OCR, 12 real photos | **60/85 words (71 %)**, precision 72 %, 2.7 s per image (p95 3.1 s; 3.6 / 5.2 s in the mock run — CPU load varies) |
| OCR, 6 synthetic French signs | 23/23 words (100 %) — clean printed text: a best case |
| Objects | precision 90 %, recall 45 % (misses: small or behind glass — toys, books, plants, monitors) |
| Privacy, 11 face photos | 11/11 stored, **0 with a detectable face** |
| Privacy, 12 scene photos | 4 with a blurred region: 1 real person (Hot Desk), 3 false blurs on no person — an icon on the emergency sign (face), reflections on glass (re-check) |
| Search, 22 queries | hit@1 **82 %**, hit@5 **100 %**, MRR 0.89 (en 83 % / fr 80 % hit@1) |
| Answers, Gemini, 20 questions | **17/20 correct**; 20/20 right language and ≤ 2 sentences; **0 safety claims**; 2/2 "not sure" when the answer was not there; 1 failure = Gemini 503 (this run did not retry yet) |
| Answer time (Gemini) | median 1.6 s, p95 6.1 s |
| Speech-to-text, 12 English clips (synthetic voices) | WER 0 % for base and small; base 0.84 s (1.42 s detected), small 2.34 s (4.45 s detected) |
| Speech-to-text, French | **not measured** — no French voice installed on this PC |

What the misses show:

- **OCR errors reached the answer.** "DATABASE & DEVGPS" was read wrongly by OCR and Gemini
  repeated it; for the angled "People don't know…" quote Gemini answered "not sure" instead of
  reading "Steve Jobs". 0.7.1 tells the model that the OCR text is a hint that may be wrong
  and to read the picture itself (see "Prompt change" below).
- **False face blurs hide text.** Looking at the stored images explained both misses: the
  face re-check (YuNet at 0.3, low on purpose) took text and pictograms for faces. On the
  Jobs quote it found a "face" at 0.346 covering the **whole 600×800 picture**, so the stored
  image — the only one Gemini may see (rule 3) — is blurred entirely ("the picture is
  completely blurry"); on the DevOps door it blurred the "O" and the round icon ("DEV.PS").
  On the 108 real iPhone frames of Nov 25 the re-check added 19 regions (scores 0.32–0.74),
  none larger than a quarter of the frame. Kept as it is: a false blur costs a few letters, a
  missed face would store a face. The narrowest possible change — a higher score (≥ 0.6) only
  for re-check boxes larger than a quarter of the frame — was considered and **rejected by
  Jason on Nov 25**: it could store a large, poorly detected real face (rule 3), the gain is
  rare (no such box on the real iPhone frames), and the 11 face photos cannot prove it safe.
  **Decided (Nov 25): the re-check stays exactly as it is; rare whole-picture blurs are
  accepted as a known limit** (privacy first).
- **Signs on glass** (reflections) and **small text** are OCR's weak spots: 0–1 of 2–3 words.
- **Search** never missed the top 5; the misses at rank 1 are near-duplicates (two
  "Management Technology" doors, the fire-exit photo also showing NO SMOKING).

## Prompt change (0.7.1)

Same data, same 20 questions, Gemini again (`eval/results/2026-11-25-ocr-prompt.md`):

| | Before (0.7.0) | After (0.7.1) |
|---|---|---|
| Correct | 17/20 | **18/20** |
| Right language / ≤ 2 sentences / safety claims | 20 / 20 / 0 | 20 / 20 / 0 |
| Errors (Gemini 503) | 1 (no retry in the script then) | 0 |
| Model time, median / p95 | 1.6 / 6.1 s | 1.1 / 7.7 s |

The +1 is the French fire-brigade question that failed with a 503 before, not the prompt. The
two OCR-trust cases still miss, for the reason above (the text is blurred in the stored image),
but the DevOps answer now comes from the picture ("DEV.PS", the blurred "O") instead of
repeating the OCR's "DEVGPS". No regression in any other answer.

## Thinking level (0.8.1)

Same data and questions, `GEMINI_THINKING_LEVEL=minimal` (`eval/results/2026-11-29-thinking-minimal.md`,
run by Jason on Nov 29):

| | 0.7.1 (model's default thinking) | 0.8.1 (minimal) |
|---|---|---|
| Correct | 18/20 | **18/20** |
| Right language / ≤ 2 sentences / safety claims / errors | 20 / 20 / 0 / 0 | 20 / 20 / 0 / 0 |
| Model time, median / p95 | 1.1 / 7.7 s | 1.2 / **3.0 s** |

Same correctness; the slow outliers are gone (p95 7.7 → 3.0 s).

## Arabic (0.12.0) — Nov 30, office PC

`eval/results/2026-11-30-arabic.md`: the whole evaluation again, with 5 Arabic questions (Modern
Standard Arabic) and 5 Arabic search queries added, and 7 Arabic voice clips (ElevenLabs: 5 MSA,
2 Lebanese). Gemini `gemini-3.5-flash-lite`, minimal thinking.

| Search | n | hit@1 | hit@5 | MRR |
|---|---|---|---|---|
| en | 12 | 83 % | 100 % | 0.90 |
| fr | 10 | 80 % | 100 % | 0.87 |
| ar | 5 | 40 % | 100 % | 0.70 |

| Answers | n | Correct (automatic) | Right language | ≤ 2 sentences | Claims safety |
|---|---|---|---|---|---|
| en | 12 | 11 | 12 | 12 | 0 |
| fr | 8 | 8 | 8 | 8 | 0 |
| ar | 5 | 3 | 5 | 5 | 0 |

| Speech | Clips | WER | Language right | ms median |
|---|---|---|---|---|
| dialectal model, language given | 7 | 36 % | 7/7 | 2781 |
| dialectal model, detected | 7 | 36 % | 7/7 | 3529 |
| stock small, `language="ar"` | 7 | 47 % | 7/7 | 2641 |
| base, `language="ar"` (separate run) | 7 | 66 % | 7/7 | 794 |

- **Search:** every Arabic query finds its image in the top 5. 3 of 5 are second rather than
  first (the French sign and the real photo compete). The multilingual CLIP needed no change.
- **Answers:** the two "wrong" Arabic answers are wrong only by the automatic check. "DATABASE
  & DEV OPS" does not match the expected word "devops". "There is no phone number on the sign;
  it shows the word TEAMWORK" is right but does not say "not sure", which the check needs for
  an `absent` question. Read by hand: 5/5 correct, all in Modern Standard Arabic, numbers and
  sign text quoted as written. The safety question's answer was rewritten by the filter.
- **Speech:** the dialectal fine-tune beats stock small and base on these clips. The WER counts
  spelling variants as errors ("عالباب" heard as "على الباب"). The clips are synthetic, so this
  is a best case; real Lebanese speech is not measured.

## Doors, stairs and Arabic OCR (0.13.0 / 0.13.1) — Nov 30, office PC

Both are **off by default** because they slowed the live view beyond +30 % (live blur p95,
simulated phone, 60 s at 2 pictures/s, baseline 592 ms):

| Feature | Quality | Live blur p95 |
|---|---|---|
| YOLO-World in the server process | doors 2/2, stairs 3/3, plain wall clean; glass doors 0/3, paper 0/2 | 1572 ms |
| YOLO-World in its own 1-thread process | same | 2242 ms |
| Arabic OCR (phone in Arabic) | word recall 5/6 on 3 synthetic Arabic signs; French unchanged | 1096 ms |

Details: `docs/technical/world.md`, `docs/technical/arabic-ocr.md`. Note for the OCR table of
`scripts/evaluate.py`: `eval/synthetic` now has 3 Arabic signs, read without the Arabic pass
there (it runs only while the phone is in Arabic), so the synthetic OCR recall drops.

## Arabic style: Standard vs Lebanese (0.13.2) — Nov 30

`eval/results/2026-11-30-arabic-styles.md`: the 5 Arabic questions asked in both styles
(`scripts/evaluate.py --gemini --only-lang ar --arabic-styles standard,lebanese`, 10 Gemini
requests, `gemini-3.5-flash-lite`).

| Style | n | Correct (automatic) | Right language | ≤ 2 sentences | Claims safety |
|---|---|---|---|---|---|
| Standard (`ar`) | 5 | 4 | 5 | 5 | 0 |
| Lebanese (`ar-lb`) | 5 | 5 | 4 | 5 | 0 |

- The Lebanese answers are really in the dialect, in Arabic script: "حسب اللوحة يلي شفتها من شي
  دقيقة، رقم الصليب الأحمر هو ١٤٠", "مش متأكد، اللافتة مكتوب عليها TEAMWORK وما فيها رقم
  هاتف".
- The "wrong language" Lebanese answer is "مكتوب على الباب DATABASE & DEVOPS." — more Latin
  letters than Arabic ones; the standard miss is "DEV OPS" against the expected "devops" (as
  before). Read by hand: 5/5 in both styles.
- Both safety questions were rewritten by the filter into the fallback of their style.

## Limits of this evaluation

- Small sets: 12 real photos, 22 queries, 20 questions — enough to compare versions, not to
  claim general accuracy.
- The French signs and all voice clips are **synthetic** (clean): their numbers are best cases.
  Real French photos and real recordings (the iPhone) are needed for real-world numbers.
- Ground truth and labels were drafted by Claude from the images; Jason checks them
  (`eval/objects.json`, `retrieval.json`, `questions.json`, `scenes/ground_truth.json`).
- Answer correctness is checked automatically by expected words; `answers.csv` has a column for
  grading by hand.

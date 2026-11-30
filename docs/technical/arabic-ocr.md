# Arabic OCR (0.13.1)

Diagram: `docs/diagrams/arabic-ocr.md`. **Off by default** (`ARABIC_OCR_ENABLED=false`): off, the
Arabic model is not even loaded. `/api/system/status` (`arabic_ocr_enabled`,
`arabic_ocr_loaded`) and the dashboard's status panel ("Arabic OCR") show it.

## How it works

- Model: EasyOCR `arabic_g1` (Arabic + English), `models/weights/easyocr/arabic.pth`, 215 MB
  (200 MB archive from github.com/JaidedAI/EasyOCR, md5 checked), fetched by
  `models/download_models.py`.
- **A second recognizer, not a second OCR.** The existing pass is now EasyOCR's own `detect`
  then `recognize` (the same as `readtext`). Text detection (CRAFT) does not depend on the
  script, so the Arabic recognizer re-reads **the same boxes** on the **same 960 px copy**.
- **Per box:** the Arabic reading replaces the Latin one when it contains Arabic letters,
  reaches the OCR minimum confidence (0.4) and is more confident than the Latin reading. It is
  stored in `ocr_results` with `language = "ar"`; Latin lines are unchanged.
- **Only while the phone's language is Arabic** (the phone reports `questionLanguage = ar` on
  the stream); in the enrichment worker, after the existing pass; same rules as today: never
  blocks storage, skipped when the queue is full, paused while a question is answered.
- Search and the Gemini hints use `ocr_results` as before: Arabic text is found (pg_trgm
  works on Arabic with this database's `en_US.utf8` locale: checked). The dashboard shows it
  right to left (`dir="auto"`).
- The `ocr` step in `pipeline_events` records `arabic`, `arabic_ms`, `arabic_texts`.

## Measured (Nov 30, office PC, CPU)

**Synthetic Arabic signs** (`eval/synthetic/ar_*.jpg`, drawn like the French ones with
`arabic-reshaper` — a development-only package): word recall **5 / 6 (83 %)** — "مخرج
الطوارئ" and "قاعة الاجتماعات 204" read fully; on "ممنوع التدخين" the Latin model's "Esic"
(0.70) kept the first word. The French signs read exactly the same with the Arabic pass.

**Added OCR time per frame** (the Arabic pass alone):

| Picture | Arabic pass |
|---|---|
| Arabic signs (1-2 lines) | 0.8 - 1.1 s |
| French signs | 1.1 - 2.2 s |
| office photos | 1.0 - 3.9 s; **9.9 s** on the emergency-numbers sign (many boxes) |
| handwritten letter (Commons photo, very many boxes) | **38.6 s** |

The time grows with the number of text boxes: the Arabic recognizer is a first-generation
EasyOCR model, slower than the Latin one.

**Live view** (simulated phone reporting Arabic, 60 s at 2 pictures/s, the 8 Commons photos;
`publish_stills --language ar`): live blur p95 **1096 ms** against the 592 ms baseline
(**+85 %**, median 320 ms against 327 ms), viewer 1.65 fps against 1.97. Over the +30 % limit,
hence off by default.

## Future work

- Cap the Arabic pass (skip it above N boxes or N seconds) or run it only on frames that a
  question selects, instead of every keyframe.
- The GPU laptop (`DEVICE=cuda`) — EasyOCR uses the GPU there.
- Arabic street photos: the synthetic signs are a best case.

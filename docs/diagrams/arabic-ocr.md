# Arabic OCR — diagram (0.13.1)

Details: `docs/technical/arabic-ocr.md`. Off unless `ARABIC_OCR_ENABLED=true`.

```
enrichment worker, one keyframe (unblurred, memory only)
        │ 960 px copy
        ▼
 CRAFT text detection (once) ──► boxes
        │
        ├─► Latin recognizer (latin_g2) ──────────────► Latin readings
        │
        └─► phone language = ar?  ──no──► (Latin only, as before)
                 │ yes
                 ▼
          Arabic recognizer (arabic_g1) on the SAME boxes ─► Arabic readings
                 │
                 ▼
   per box: Arabic letters, ≥ 0.4 and more confident than Latin? ─► keep Arabic ("ar")
                 │                                               └─► else keep Latin
                 ▼
         ocr_results ─► search (pg_trgm) · Gemini hints · dashboard (right to left)
```

# Search and questions — diagrams

Technical notes: [../technical/assistant.md](../technical/assistant.md)

## One question, from text to the spoken answer

```
 POST /api/questions {"text"}            (part B: .m4a audio → faster-whisper → text)
    │
    ▼
 language   en / fr from the words ───────────────────────────────────────────┐
 route      keyword rules only                                                 │
    │                                                                          │
    ├── "repeat" (0.8.1: repeat, say it again, I didn't hear, répète, redis…)  │
    │     the session's last answer, word for word, its own language          │
    │     (no evidence, no model call, no quota) ──► safety filter ──► store  │
    │                                                                          │
    ├── "now"  (no past and no repeat keyword: also every ambiguous question)  │
    │     latest_blurred_frame() ≤ 2 s old ── yes ──► 1 live picture (blurred) │
    │        │ no                                                              │
    │     newest stored frame ≤ 2 s old ─── yes ──► 1 stored picture          │
    │        │ no                                                              │
    │        └──► "I don't have a current view…"  (no model call) ───────┐     │
    │                                                                    │     │
    └── "past" (earlier, before, I passed, previous, tout à l'heure, …)  │     │
          question ──► multilingual CLIP text vector (≈ 40 ms)           │     │
          search: text (pg_trgm) + meaning (pgvector) + recency          │     │
          top 5 stored frames (blurred) + their OCR lines + labels       │     │
             │ none readable ──► "I'm not sure: I haven't seen…" ────────┤     │
             ▼                                                           │     │
 quota (Gemini only)  ≥ 15 in 60 s / ≥ 500 today ──► honest refusal ─────┤     │
    │                                                                    │     │
    ▼                                                                    │     │
 VisionLLM.answer()   ONE request, 10 s, no retry; BlurredJpeg only      │     │
    │ error / 429 / timeout ──► "I can't answer right now" ──────────────┤     │
    ▼                                                                    ▼     ▼
 safety filter (every answer, fixed sentences too) ◄─────────────────────┘
    │
    ▼
 questions + answers + answer_sources (latency per step)  ──►  question.answered event
    │
    ▼
 response: answer, uncertain, status, sources with score parts, latency_ms
```

## Search score

```
              OCR lines of the frame            image embedding of the frame
                     │                                   │
 q ── strict_word_similarity (both ways) ──►  text  0..1 │
 q ── multilingual CLIP ── cosine ───────────────────────┴──► rescale 0.15..0.35 → vector 0..1
 captured_at ── 0.5 ^ (age / 300 s) ─────────────────────────► recency 0..1

 total = 0.4·text + 0.4·vector + 0.2·recency      top 5, newer frame wins a tie
 (no OCR text → text = 0: the frame still ranks by meaning and time)
```

## What may reach the vision model (rule 3)

```
 original live picture ── local processing only (quality, OCR, objects) ──X── never to a model
 live privacy filter ──► latest_blurred_frame() ──► BlurredJpeg.from_live_blurred ──┐
 FramePipeline (blurs) ──► SeaweedFS ──► stored JPEG ──► BlurredJpeg.from_stored ────┤
                                                                                     ▼
                                                  check_blurred() ──► Gemini / mock
```

## Kept for the evaluation; frames expire

```
 questions 1 ── n answers 1 ── n answer_sources ── frame_id ──► frames
                                     │                 ON DELETE SET NULL
                                     └ rank, score, score_parts, captured_at stay
```

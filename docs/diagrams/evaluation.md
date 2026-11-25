# Evaluation — diagrams

Technical notes: [../technical/evaluation.md](../technical/evaluation.md)

```
 real scene photos ──┐                         ┌─► OCR: words read vs ground_truth.json
 (fixtures/scenes)   │   stage 1 (detect, blur,│
 synthetic French ───┼─► re-check) + stage 2 ──┼─► objects: YOLO labels vs objects.json
 signs (eval/        │   OCR, embedding        │
 synthetic)          │   — in memory           ├─► privacy: blurred regions + their source
 face photos ────────┘                         │   (faces: re-detect on the stored image = 0)
                                               │
                                               ├─► search: temporary DB session ──► queries
                                               │   (retrieval.json, en + fr) ──► hit@1/5, MRR
                                               │
                                               └─► answers: question + stored blurred image +
                                                   OCR + labels ──► Gemini / mock ──► safety
                                                   filter ──► checks (questions.json)

 voice clips (eval/voice, + .txt) ──► Whisper base / small, given / detected ──► WER

 ──► eval/results/<date>.md  (tables)   <date>.json   <date>-answers.csv (grade by hand)
```

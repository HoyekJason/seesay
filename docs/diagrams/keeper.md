# Keeper exception — diagrams (0.10.0)

Technical details: `docs/technical/keeper.md`.

## Each face in a picture

```
YuNet face (box, 5 landmarks, score)
        │
        ▼
exception on? keeper enrolled? SFace loaded? ──no──► BLUR
        │ yes
        ▼
score ≥ 0.8 and width ≥ 60 px? ────────────────no──► BLUR
        │ yes
        ▼
SFace embedding (memory only) ──► cosine vs enrolled faces ──► embedding discarded
        │
        ▼
≥ 0.50 against ≥ 2 enrolled faces? ────────────no──► BLUR
        │ yes
        ▼
KEEPER: left unblurred (viewer copy / stored image), name kept for the answer
```

## Where the copies go

```
live picture ──► live filter ──┬─► viewer copy: keeper unblurred ─────► dashboard (WebRTC)
                               └─► model copy: keeper blurred too ────► Gemini (+ name as text)

sampled frame ─► pipeline: step 4 (keeper rule on the original)
                         ► step 5 re-check (same rule on the final JPEG)
                         ► SeaweedFS: keeper unblurred, keeper_boxes in the frames row
                                │
                                └─► question "past": keeper_boxes blurred + re-check ─► Gemini

DELETE /api/keeper ─► gate emptied ─► keeper + embeddings deleted ─► keeper_visible frames
                      deleted (objects, then rows) ─► second pass after 2 s
```

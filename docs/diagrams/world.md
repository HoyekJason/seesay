# YOLO-World on keyframes — diagram (0.13.0)

Details: `docs/technical/world.md`. Off unless `WORLD_DETECTION_ENABLED=true`.

```
live picture ─► live filter (YuNet + YOLO) ─► dashboard view          (unchanged)
                     │
       sampler, 1/s  ▼
     storage pipeline ─► SeaweedFS (blurred JPEG) ─► enrichment (OCR, CLIP)
                     │
                     └─► WorldQueue (queue of ONE; newer replaces waiting)
                               │ stored blurred JPEG
                               ▼
                         YOLO-World s (offline vocabulary, ≥ 0.2)
                          ├─► detected_objects source='world' ─► text search "door"/"stairs"
                          └─► door / stairs / pole ─► own ObstacleMonitor (Part 1 rules)
                                    │ keyframe age ≤ 4 s?
                                    ▼
                    obstacle.warning {source: keyframe, age_s, phrases en/fr/ar}
                          ├─► /ws/events (dashboard)   └─► phone (same rules as Part 1)
```

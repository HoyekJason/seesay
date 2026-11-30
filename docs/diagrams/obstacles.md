# Obstacle warnings — diagram (0.11.0)

Details: `docs/technical/obstacles.md`.

```
live picture ─► live privacy filter (YuNet + YOLO, once) ─► blurred view for the dashboard
                                   │
                                   ▼ same YOLO objects
                       ObstacleMonitor.observe
                 hazard class, confidence ≥ 0.4, largest box
                 ├─ ≥ 15 % of frame and centre in middle third ──► close
                 └─ area +30 % vs 3 pictures ago (seen each time) ► approaching
                                   │ cooldown 8 s per class
                                   ▼
             obstacle.warning {label, reason, phrases en/fr/ar (safety-filtered)}
                 ├──────────► /ws/events ──► dashboard "Obstacle warnings" panel
                 └──────────► WS /ws/publish ──► phone
                                                  │ off, asking/answering, SOS? ─► dropped
                                                  ▼
                                   obstacle sound ─► VoiceOver reads the phrase
                                                     (or the phone's voice says it)
```

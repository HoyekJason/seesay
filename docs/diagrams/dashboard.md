# Dashboard — diagrams (0.9.0)

Technical notes: [../technical/dashboard.md](../technical/dashboard.md)

## Control room layout (laptop 1366×768 and wider)

```
┌──────────────────────────────────────────────────────────────────────────────────┐
│ ▓▓ SOS at 19:32:16 — newest picture … [blurred picture]           [ Seen ] ▓▓   │ ← only during an alert
├──────────────────────────────────────────────────────────────────────────────────┤
│ SeeSay [Control room][Evaluation]  ● Phone live 1.9 fps  👁 Privacy filter on     │
│                                    Gemini today 47/500  server_only  v0.9.0  ☾ A+ │
├────────────────────┬──────────────────────────────────────┬──────────────────────┤
│ LIVE VIEW (9:16)   │ QUESTIONS  [ask box]                 │ PRIVACY              │
│ ┌────────────────┐ │ "Can I pass …?"            19:07:24  │ blurred today    76  │
│ │ ⚠ Stalled …    │ │ → The door appears to be open.       │ frames stored    39  │
│ │                │ │ en voice now  · heard 3.5 s          │ next deletion 3:06   │
│ │  blurred live  │ │ [stt|frames|model ▇▇▇▇▇▇▇▇▇▇]        │ retention    30 min  │
│ │                │ │ sources: [thumb #1 0.57 text/mean…]  ├──────────────────────┤
│ └────────────────┘ │ …                                    │ PHONE SETTINGS       │
│ 720×1280 · 1.9 fps │                                      │ language, silence, … │
│                    │                                      ├──────────────────────┤
│                    │                                      │ SYSTEM               │
├────────────────────┴──────────────────────────────────────┴──────────────────────┤
│ FRAME TIMELINE  [▢][▢ 👁1][▢ 📝][▢] …  ← → Enter                 → drawer        │
├──────────────────────────────────────────────────────────────────────────────────┤
│ ▸ Stream events (collapsible)                                                    │
└──────────────────────────────────────────────────────────────────────────────────┘
```

Below 1280 px the three columns stack (live view, questions, side panels).

## Phone settings change

```
 dashboard                    server                               phone (Expo Go)
    │ PUT /api/phone/settings    │                                       │
    │ {"changes": {...}} ───────►│ token set and missing → 401            │
    │                            │ phone connected? no → 409             │
    │                            │ settings.set {id, changes} ──────────►│ applyChanges()
    │                            │      (on the /ws/publish socket)      │ save, use at once
    │                            │◄────── settings.applied {id, settings}│ (or {id, error})
    │◄── 200 {settings} ─────────│ event phone.settings → every dashboard│
    │    (504 after 5 s)         │                                       │
```

## SOS

```
 POST /api/sos ──► AlertBook (memory) + newest stored frame (blurred) ──► event sos.raised
                                                                         │
          every dashboard: red banner + alarm every 2 s ◄────────────────┘
          "Seen" ──► POST /api/sos/{id}/seen ──► event sos.seen ──► banner hidden everywhere
```

# Voice questions — diagrams

Technical notes: [../technical/voice.md](../technical/voice.md)

## From the button to the spoken answer

```
 PHONE (Expo Go)                                  SERVER
 ───────────────                                  ──────
 press "Ask a question"
   rising tone, audio mode: recording on
   record AAC .m4a, mono 16 kHz 32 kbit/s
 release  ── stopPressed
   falling tone, file ready
   audio mode: recording OFF (speaker, not earpiece), play in silent mode ON
   POST /api/questions (multipart) ───────────►  read upload (≤ 2 MB)
     audio, session_id, lang?, app_lang          decode m4a in memory (≤ 30 s) ─ bad ─► 422
                                                 Whisper (base): lang given, or detected
                                                   (not en/fr → the more likely of the two)
                                                 empty / unsure? ── yes ──► "I didn't catch that"
                                                   │ no                     (app_lang, no model)
                                                   ▼
                                                 the text-question flow (assistant.md):
                                                 route → evidence → quota → Gemini → safety
                                                 store question (+stt), answer, sources
   answer received ◄────────────────────────────  answer + latency_ms
   expo-speech, answer's language (en-US / fr-FR)
   speech started ... speech done
   POST /api/questions/{id}/timings ──────────►  answers.client_latency
```

## Where the time goes (office PC, Whisper base, language given)

```
 release ─┬─ file ~0.1 ─┬─ upload ~0.1 ─┬─ Whisper 0.65 (1.3 streaming) ─┬─ route/search/store 0.3 ─┬─ Gemini 2.0 (3.1, p95 7.5) ─┬─ speech starts ~0.3
          phone          Wi-Fi           server                           server                      Google                         phone
 total ≈ 3.5 s idle, ≈ 5.3 s while streaming (median)
```

## Gestures

```
 VoiceOver off:  press ──── hold (listening) ──── release = send
 VoiceOver on:   double-tap = start listening ... double-tap = send
 shorter than 0.4 s: "Hold the button while you speak" (nothing sent)
 30 s: stops and sends by itself
```

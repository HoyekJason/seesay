# Dashboard — technical notes (0.9.0)

Diagram: [../diagrams/dashboard.md](../diagrams/dashboard.md)

React 19, Vite 8, TypeScript 6 strict, **Tailwind CSS v4** (`@tailwindcss/vite`) and
**shadcn/ui** components (copied into `src/components/ui/`, built on Radix: card, badge,
button, sheet, switch, table, tabs, tooltip, scroll-area, separator). Icons: lucide-react.
Same endpoints as before, plus the 0.9.0 additions below. Two pages: `#/` (control room) and
`#/evaluation`; hash links, no router package.

## Control room

| Area | Data | Notes |
|---|---|---|
| Header | `/api/system/status` (5 s poll), `/ws/events` | SeeSay; phone state (live fps / stalled / no phone / server offline); privacy filter (on / unavailable / idle); Gemini today / limit; strategy `server_only`; version; dark and large-text switches |
| Live view | WebRTC viewer (`/api/stream/watch`) | 9:16 frame; a stalled stream covers the picture with an amber banner ("Stalled — showing the last frame (N s old)"); privacy filter unavailable hides it behind a red panel |
| Questions | `/api/questions/history`, `question.answered` | question, answer, language, input, route, status badges, phone timing, stacked step-time bar (`timingSegments`), source frames with score parts; ask box; the newest answer is read by screen readers (`aria-live`) |
| Privacy | status `faces_blurred_today`, `/api/system/config`, frame list | regions blurred today (pipeline_events, so it counts deleted frames), frames stored, next deletion countdown, retention, live pictures withheld |
| Phone settings | `GET/PUT /api/phone/settings`, `phone.settings` | see below |
| System | status poll | uptime, provider, CPU/RAM, queues, models, services |
| Filmstrip | `/api/frames` + `frame.*` events | oldest → newest, opens on the newest; badges: regions blurred, text/objects, enhanced; ← → move, Enter opens the drawer (blurred image, text with confidence, objects) |
| Stream events | `/ws/events` | collapsible log |
| SOS banner | `/api/sos`, `sos.*` events | top of every page, see below |

One WebSocket (`useEventStream`), one status poll (`useSystemStatus`) and one frame list
(`useFrames`) feed every panel.

## Phone settings (0.9.0)

The app reports its settings over `WS /ws/publish` when it connects and after every change
(`{"type": "settings"}`) — never the server address or the token. `PUT /api/phone/settings`
sends `settings.set` to the phone, which applies the change at once, saves it and answers
`settings.applied` (or an error); the PUT returns the confirmed values (504 after 5 s without
an answer, 409 with no phone, 422 for a value the app does not offer). **Token required:** the
PUT is refused (403) when `API_TOKEN` is not set on the server. Changeable: language, picture
quality, silence length, microphone level, longest question, voice on/off, speech rate, volume
(picture size is shown, changed on the phone). Kept in memory (`streaming/phone_settings.py`).

## SOS alerts (0.9.0)

`POST /api/sos` (the phone's trigger is 0.9.2) records an alert in memory with the newest
**stored** frame at that moment (already face-blurred; the live picture is never recorded for
an alert) and publishes `sos.raised`. Every dashboard shows a large red banner with the time,
the picture's age and the picture, and plays a two-tone alarm every 2 s until someone clicks
**Seen** (`POST /api/sos/{id}/seen` → `sos.seen`, every dashboard hides it). Browsers play sound
only after the page has been clicked once. A server restart clears the alerts.

## Evaluation page

`import.meta.glob('../../../eval/results/*.json')` bundles the runs at build time (no endpoint);
a new run appears after the dev server reloads. Shows answers (correct, language, safety claims,
errors, model time), OCR, search (hit@1, hit@5, MRR), privacy (face photos stored with a
detectable face) and objects; a picker selects earlier runs. `vite.config.ts` allows that folder
(`server.fs.allow`).

## Accessibility

Skip link to the live view; every panel has a heading; Radix handles the drawer's focus and
Escape; arrow keys in the filmstrip; switches and selects are labelled; states are words and
icons, never colour alone; visible focus ring; reduced motion respected. Theme colours are
`#rrggbb` variables in `src/index.css`; `src/lib/contrast.test.ts` checks every text colour
against its background at **4.5:1 (AA)** in both themes. Large text raises the root font size
from 16 to 20 px (projector).

## Tests

`npm test` (Vitest, 56): the 0.6–0.8 logic tests unchanged, plus header and privacy states,
timing segments, evaluation summaries, SOS events, phone settings requests, theme contrast.

## How to verify by hand

1. `npm.cmd run dev` → https://localhost:5174. Dark theme; switch to light and large text.
2. Stream from the phone: header "Phone live", live view portrait; switch Wi-Fi off on the
   phone: amber "Stalled" banner within 3 s.
3. Click a filmstrip frame (or ← → and Enter): the drawer shows the text and objects.
4. With `API_TOKEN` set on the server and in the app: change "Silence ends a question" in
   Phone settings: "Applied on the phone." and the app's Settings shows the new value.
5. SOS without the phone trigger:
   `curl.exe -k -X POST https://localhost:8000/api/sos -H "Authorization: Bearer <token>" -H "Content-Type: application/json" -d "{}"`
   → red banner and alarm on every open dashboard until **Seen**.

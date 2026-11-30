// Tap-to-talk: the states of the main screen's Ask area and what a tap does in each.
//
//   Ready ──tap──► Listening ──tap / silence / limit──► Thinking ──answer──► Speaking ──end──► Ready
//                     │ no speech in 5 s → Ready ("I didn't hear anything", nothing sent)
//   Speaking ──tap──► Ready (the answer stops)       Thinking ──tap──► ignored ("Still thinking")
//   any failure ──► Problem ──tap──► Listening
//
// Each state has a colour (black text on it, contrast ≥ 7:1), an icon, a word, an instruction,
// a sound and a VoiceOver announcement, so it can be told apart without seeing the colour.
// Pure logic: the component (components/AskArea.tsx) runs the audio.
import { colors } from './theme'

export type TalkPhase = 'ready' | 'listening' | 'thinking' | 'speaking' | 'problem'

export interface TalkState {
  phase: TalkPhase
  /** Problem: the reason. Speaking: the answer text. Ready: a note ("I didn't hear anything"). */
  detail: string | null
}

export const INITIAL_TALK: TalkState = { phase: 'ready', detail: null }

export type TalkEvent =
  | { type: 'listening' }
  | { type: 'sent' }
  | { type: 'answer'; text: string }
  | { type: 'done' }
  | { type: 'nothing-heard'; text: string }
  | { type: 'problem'; reason: string }

/** Events that do not fit the current state are ignored (a late callback cannot jump back). */
export function talkReducer(state: TalkState, event: TalkEvent): TalkState {
  switch (event.type) {
    case 'listening':
      return state.phase === 'ready' || state.phase === 'problem' || state.phase === 'speaking'
        ? { phase: 'listening', detail: null }
        : state
    case 'sent':
      return state.phase === 'listening' ? { phase: 'thinking', detail: null } : state
    case 'answer':
      return state.phase === 'thinking' ? { phase: 'speaking', detail: event.text } : state
    case 'done':
      return state.phase === 'speaking' ? { phase: 'ready', detail: null } : state
    case 'nothing-heard':
      // Also while thinking: a quick tap-tap was sent and the server could not read it (0.9.3).
      return state.phase === 'listening' || state.phase === 'thinking'
        ? { phase: 'ready', detail: event.text }
        : state
    case 'problem':
      return { phase: 'problem', detail: event.reason }
  }
}

/** Listening, thinking or speaking: no other sound may start (it would be recorded or cut the
 * answer off), so the main screen holds its stream cues and announcements. */
export function isBusy(phase: TalkPhase): boolean {
  return phase === 'listening' || phase === 'thinking' || phase === 'speaking'
}

export type TapAction = 'listen' | 'send' | 'stop-speech' | 'still-thinking'

/** What one tap on the Ask area (or the VoiceOver magic tap) does. */
export function tapAction(phase: TalkPhase): TapAction {
  switch (phase) {
    case 'ready':
    case 'problem':
      return 'listen'
    case 'listening':
      return 'send'
    case 'thinking':
      return 'still-thinking'
    case 'speaking':
      return 'stop-speech'
  }
}

export type TalkIcon = 'mic' | 'ear' | 'hourglass' | 'volume-high' | 'warning'

export interface TalkLook {
  color: string
  icon: TalkIcon
  word: string
  /** The instruction under the word. */
  line: string
  /** Accessibility hint for the Ask area in this state. */
  hint: string
}

const COLORS: Record<TalkPhase, string> = {
  ready: colors.ready,
  listening: colors.listening,
  thinking: colors.thinking,
  speaking: colors.speaking,
  problem: colors.problem,
}

const ICONS: Record<TalkPhase, TalkIcon> = {
  ready: 'mic',
  listening: 'ear',
  thinking: 'hourglass',
  speaking: 'volume-high',
  problem: 'warning',
}

const WORDS = {
  en: {
    ready: ['Ready', 'Tap to ask a question', 'Starts listening'],
    listening: ['Listening', 'Speak, then pause or tap to send', 'Sends your question now'],
    thinking: ['Thinking', 'Your answer is coming', 'Nothing happens while the answer is prepared'],
    speaking: ['Speaking', 'Tap to stop', 'Stops the answer'],
    problem: ['Problem', 'Tap to try again', 'Starts listening again'],
  },
  fr: {
    ready: ['Prêt', 'Touchez pour poser une question', 'Commence l’écoute'],
    listening: ['J’écoute', 'Parlez, puis faites une pause ou touchez pour envoyer', 'Envoie votre question'],
    thinking: ['Je réfléchis', 'La réponse arrive', 'Rien ne se passe pendant la préparation de la réponse'],
    speaking: ['Je parle', 'Touchez pour arrêter', 'Arrête la réponse'],
    problem: ['Problème', 'Touchez pour réessayer', 'Recommence l’écoute'],
  },
} as const

/** Arabic (0.12.0): what VoiceOver reads only — the words on screen stay in English. */
const SPOKEN_AR: Record<TalkPhase, readonly [string, string, string]> = {
  ready: ['جاهز', 'المس لطرح سؤال', 'يبدأ الاستماع'],
  listening: ['أستمع', 'تكلّم، ثم توقّف أو المس للإرسال', 'يرسل سؤالك الآن'],
  thinking: ['أفكر', 'الجواب في الطريق', 'لا يحدث شيء أثناء تحضير الجواب'],
  speaking: ['أتكلم', 'المس للإيقاف', 'يوقف الجواب'],
  problem: ['مشكلة', 'المس للمحاولة مرة أخرى', 'يبدأ الاستماع من جديد'],
}

/** Lebanese (0.13.2): what VoiceOver reads with the Lebanese style. */
const SPOKEN_LB: Record<TalkPhase, readonly [string, string, string]> = {
  ready: ['جاهز', 'كبس لتسأل سؤال', 'بيبلّش يسمع'],
  listening: ['عم إسمع', 'احكي، وبعدين وقّف أو كبس لتبعت', 'بيبعت سؤالك هلق'],
  thinking: ['عم فكّر', 'الجواب جايي', 'ما بيصير شي وقت عم حضّر الجواب'],
  speaking: ['عم إحكي', 'كبس لتوقّف', 'بيوقّف الجواب'],
  problem: ['في مشكلة', 'كبس لتجرّب مرة تانية', 'بيرجع يسمع'],
}

/** The VoiceOver hint of the Ask area in the app's language. */
export function talkHint(phase: TalkPhase, language: 'en' | 'fr' | 'ar' | 'ar-lb'): string {
  if (language === 'ar-lb') return SPOKEN_LB[phase][2]
  return language === 'ar' ? SPOKEN_AR[phase][2] : talkLook(phase, language).hint
}

const ARABIC_LETTER = /[\u0600-\u06FF]/g
const LATIN_LETTER = /[A-Za-zÀ-ÿ]/g

/** 'rtl' for text that is mostly Arabic (an Arabic answer on screen), else 'ltr'. */
export function textDirection(text: string): 'rtl' | 'ltr' {
  const arabic = text.match(ARABIC_LETTER)?.length ?? 0
  const latin = text.match(LATIN_LETTER)?.length ?? 0
  return arabic > 0 && arabic >= latin ? 'rtl' : 'ltr'
}

export function talkLook(phase: TalkPhase, language: 'en' | 'fr' | 'ar' | 'ar-lb'): TalkLook {
  const [word, line, hint] = WORDS[language === 'fr' ? 'fr' : 'en'][phase]
  return { color: COLORS[phase], icon: ICONS[phase], word, line, hint }
}

/** The full spoken label of the Ask area: the state word, then the detail when there is one. */
export function talkLabel(state: TalkState, language: 'en' | 'fr' | 'ar' | 'ar-lb'): string {
  const spoken = language === 'ar-lb' ? SPOKEN_LB : language === 'ar' ? SPOKEN_AR : null
  const [word, line] = spoken ? spoken[state.phase] : (() => {
    const look = talkLook(state.phase, language)
    return [look.word, look.line] as const
  })()
  return state.detail ? `${word}. ${state.detail}` : `${word}. ${line}`
}

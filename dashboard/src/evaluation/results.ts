// The evaluation runs written by backend/scripts/evaluate.py (eval/results/<date>[-tag].json),
// read at build time with import.meta.glob: no backend endpoint. A new run appears after the dev
// server reloads (or the next build). Only the summaries are shown.

export interface OcrGroup {
  images: number
  words_found: number
  words_expected: number
  recall: number | null
  precision_mean: number | null
  ocr_ms_median: number
  ocr_ms_p95: number
}

export interface AnswerGroup {
  n: number
  correct: number | null
  language_ok: number
  short: number
  claims_safety: number
  rewritten_by_filter: number
  errors: number
}

export interface SearchGroup {
  n: number
  hit1: number
  hit5: number
  mrr: number
}

export interface EvaluationRun {
  /** File name without ".json", e.g. "2026-11-29-thinking-minimal". */
  name: string
  date: string
  setup: string
  ocr: Record<string, OcrGroup> | null
  objects: { images: number; precision: number | null; recall: number | null } | null
  privacy: { photos: number; stored: number; with_detectable_face: number } | null
  search: Record<string, SearchGroup> | null
  answers: ({ provider: string; model_ms_median?: number; model_ms_p95?: number } & Record<string, unknown>) | null
}

type Json = Record<string, unknown>

const summary = (part: unknown): Json | null =>
  part && typeof part === 'object' && 'summary' in part ? ((part as Json).summary as Json) : null

/** One run from its JSON file. Missing parts (a run without Gemini, without voice) are null. */
export function toRun(path: string, data: Json): EvaluationRun {
  const name = path.split('/').pop()?.replace(/\.json$/, '') ?? path
  const privacy = data.privacy as Json | undefined
  const faces = privacy?.faces as Json | undefined
  return {
    name,
    date: typeof data.date === 'string' ? data.date : name.slice(0, 10),
    setup: typeof data.setup === 'string' ? data.setup : '',
    ocr: summary(data.ocr) as EvaluationRun['ocr'],
    objects: summary(data.objects) as EvaluationRun['objects'],
    privacy: faces
      ? {
          photos: Number(faces.photos ?? 0),
          stored: Number(faces.stored ?? 0),
          with_detectable_face: Number(faces.with_detectable_face ?? 0),
        }
      : null,
    search: summary(data.search) as EvaluationRun['search'],
    answers: summary(data.answers) as EvaluationRun['answers'],
  }
}

/** All runs, newest first (by file name: the date comes first). */
export function toRuns(modules: Record<string, unknown>): EvaluationRun[] {
  return Object.entries(modules)
    .map(([path, data]) => toRun(path, data as Json))
    .sort((a, b) => b.name.localeCompare(a.name))
}

export function percent(value: number | null | undefined): string {
  return value == null ? '—' : `${Math.round(value * 100)} %`
}

/** The answer groups of a run (read, absent, safety, all, …), without the scalar fields. */
export function answerGroups(answers: EvaluationRun['answers']): [string, AnswerGroup][] {
  if (!answers) return []
  return Object.entries(answers).filter(
    (entry): entry is [string, AnswerGroup] =>
      typeof entry[1] === 'object' && entry[1] !== null && 'n' in (entry[1] as object),
  )
}

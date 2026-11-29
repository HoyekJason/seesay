import { describe, expect, it } from 'vitest'
import { answerGroups, percent, toRuns } from './results.ts'

const RUN = {
  date: '2026-11-29',
  setup: 'Office PC',
  ocr: { rows: [], summary: { real: { images: 12, words_found: 60, words_expected: 85, recall: 0.706 } } },
  privacy: { faces: { photos: 11, stored: 11, with_detectable_face: 0, rows: [] }, scenes: {} },
  search: { rows: [], summary: { all: { n: 22, hit1: 0.82, hit5: 1, mrr: 0.89 } } },
  answers: {
    rows: [],
    summary: {
      provider: 'gemini (x)',
      asked: 20,
      all: { n: 20, correct: 18, language_ok: 20, short: 20, claims_safety: 0, rewritten_by_filter: 1, errors: 0 },
      model_ms_median: 1152,
    },
  },
}

describe('evaluation runs', () => {
  it('lists the runs newest first and keeps only the summaries', () => {
    const runs = toRuns({
      '../../../eval/results/2026-11-25.json': { ...RUN, date: '2026-11-25' },
      '../../../eval/results/2026-11-29-thinking-minimal.json': RUN,
    })
    expect(runs.map((r) => r.name)).toEqual(['2026-11-29-thinking-minimal', '2026-11-25'])
    const latest = runs[0]
    expect(latest?.ocr?.real?.words_found).toBe(60)
    expect(latest?.privacy).toEqual({ photos: 11, stored: 11, with_detectable_face: 0 })
    expect(latest?.search?.all?.hit5).toBe(1)
  })

  it('a run without some parts (no Gemini, no voice) shows what it has', () => {
    const [run] = toRuns({ 'x/2026-11-25-mock.json': { date: '2026-11-25', ocr: RUN.ocr } })
    expect(run?.answers).toBeNull()
    expect(run?.search).toBeNull()
    expect(run?.ocr).not.toBeNull()
  })

  it('separates the answer groups from the scalar fields', () => {
    const [run] = toRuns({ 'a/r.json': RUN })
    expect(answerGroups(run?.answers ?? null).map(([kind]) => kind)).toEqual(['all'])
    expect(answerGroups(null)).toEqual([])
  })

  it('formats shares as whole percents', () => {
    expect(percent(0.706)).toBe('71 %')
    expect(percent(null)).toBe('—')
  })
})

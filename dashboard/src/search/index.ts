// Frame search (GET /api/frames/search): OCR text (and YOLO-World labels) + meaning (CLIP) +
// recency, top 5 with the score parts. Pure helpers are tested in search.test.ts.
import type { FrameItem } from '../timeline/frames.ts'

export interface SearchScore {
  text: number
  vector: number
  recency: number
  total: number
  cosine: number | null
}

export interface SearchHit {
  frame: FrameItem
  age_s: number
  score: SearchScore
  matched_text: string | null
}

export interface SearchResults {
  q: string
  vector_used: boolean
  items: SearchHit[]
}

export async function searchFrames(q: string, fetchImpl: typeof fetch = fetch): Promise<SearchResults> {
  const params = new URLSearchParams({ q: q.trim(), limit: '5' })
  const res = await fetchImpl(`/api/frames/search?${params}`, { headers: { Accept: 'application/json' } })
  if (!res.ok) throw new Error(`Server answered ${res.status}`)
  return (await res.json()) as SearchResults
}

/** "text 0.92 · meaning 0.40 · recent 0.81" — why a frame ranked where it did. */
export function describeScore(score: SearchScore): string {
  return `text ${score.text.toFixed(2)} · meaning ${score.vector.toFixed(2)} · recent ${score.recency.toFixed(2)}`
}

/** "45 s ago" / "3 min ago". */
export function describeAge(ageS: number): string {
  return ageS < 60 ? `${Math.round(ageS)} s ago` : `${Math.round(ageS / 60)} min ago`
}

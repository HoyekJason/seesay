// Frame search box (above the filmstrip): type words ("exit", "door", "مخرج") and get the 5 best
// stored frames by text read, meaning and recency, with why each one ranked. A result opens the
// same detail drawer as a filmstrip frame.
import { useState, type FormEvent } from 'react'
import { Search } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { describeAge, describeScore, searchFrames, type SearchResults } from './index.ts'

export function FrameSearch({ onOpen }: { onOpen: (frameId: string) => void }) {
  const [query, setQuery] = useState('')
  const [results, setResults] = useState<SearchResults | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!query.trim() || busy) return
    setBusy(true)
    setError(null)
    try {
      setResults(await searchFrames(query))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section aria-labelledby="frame-search-title" className="mb-3 space-y-2">
      <h3 id="frame-search-title" className="visually-hidden">
        Search the stored frames
      </h3>
      <form className="flex gap-2" role="search" onSubmit={(e) => void submit(e)}>
        <label htmlFor="frame-search" className="visually-hidden">
          Words to search for in the stored frames
        </label>
        <input
          id="frame-search"
          dir="auto"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search frames: exit, door, مخرج…"
          className="h-9 min-w-0 flex-1 rounded-md border bg-background px-3 text-sm"
        />
        <Button type="submit" size="sm" disabled={busy || !query.trim()}>
          <Search className="size-4" aria-hidden />
          {busy ? 'Searching…' : 'Search'}
        </Button>
        {results && (
          <Button type="button" size="sm" variant="outline" onClick={() => setResults(null)}>
            Clear
          </Button>
        )}
      </form>
      {error && (
        <p role="alert" className="text-sm text-bad">
          Search failed: {error}
        </p>
      )}
      {results && (
        <div aria-live="polite">
          {results.items.length === 0 ? (
            <p className="text-sm text-muted-foreground">No stored frame matches “{results.q}”.</p>
          ) : (
            <ol className="flex gap-2 overflow-x-auto pb-1" aria-label={`Search results for ${results.q}`}>
              {results.items.map((hit, rank) => (
                <li key={hit.frame.id} className="shrink-0">
                  <button
                    type="button"
                    onClick={() => onOpen(hit.frame.id)}
                    className="flex w-44 flex-col gap-1 rounded-md border p-1 text-left text-xs hover:border-primary"
                  >
                    <img src={hit.frame.thumb_url} alt="" className="h-24 w-full rounded object-cover" />
                    <span className="font-medium">
                      #{rank + 1} · score {hit.score.total.toFixed(2)} · {describeAge(hit.age_s)}
                    </span>
                    {hit.matched_text && (
                      <bdi dir="auto" className="truncate">
                        “{hit.matched_text}”
                      </bdi>
                    )}
                    <span className="text-muted-foreground">{describeScore(hit.score)}</span>
                  </button>
                </li>
              ))}
            </ol>
          )}
          {!results.vector_used && (
            <p className="text-xs text-muted-foreground">Meaning search is off (text model not loaded): text and time only.</p>
          )}
        </div>
      )}
    </section>
  )
}

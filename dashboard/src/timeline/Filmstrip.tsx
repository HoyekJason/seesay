// The stored keyframes as a filmstrip, oldest left, newest right (scrolled to the newest).
// Each thumbnail shows its time and badges: regions blurred, informative (text or objects),
// enhanced. Arrow keys move between thumbnails, Enter opens the detail drawer. Every image is
// the stored, face-blurred version; frames disappear when their retention time passes.
import { useEffect, useRef, useState, type KeyboardEvent } from 'react'
import { EyeOff, FileText, Sparkles } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { cn } from '@/lib/utils'
import { FrameSearch } from '../search/FrameSearch.tsx'
import { FrameDetailSheet } from './FrameDetailSheet.tsx'
import type { FramesState } from './useFrames.ts'

export function Filmstrip({ state }: { state: FramesState }) {
  const { frames, counts, error, enrichedTick } = state
  const [selected, setSelected] = useState<string | null>(null)
  const stripRef = useRef<HTMLOListElement>(null)
  const ordered = [...frames].reverse() // oldest → newest, left → right

  // Open on the newest frame, and keep it in view as frames arrive (unless the user scrolled back).
  const newestId = frames[0]?.id
  const shownOnce = useRef(false)
  useEffect(() => {
    const strip = stripRef.current
    if (!strip) return
    const nearEnd = strip.scrollWidth - strip.clientWidth - strip.scrollLeft < 200
    if (nearEnd || !shownOnce.current) strip.scrollLeft = strip.scrollWidth
    shownOnce.current = true
  }, [newestId])

  const onKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    const step = event.key === 'ArrowRight' ? 1 : event.key === 'ArrowLeft' ? -1 : 0
    if (step === 0) return
    event.preventDefault()
    const buttons = stripRef.current?.querySelectorAll<HTMLButtonElement>('button[data-frame]')
    buttons?.[Math.min(Math.max(index + step, 0), (buttons?.length ?? 1) - 1)]?.focus()
  }

  return (
    <Card className="gap-3 py-4" aria-labelledby="filmstrip-title">
      <CardHeader className="px-4">
        <CardTitle className="flex flex-wrap items-center gap-2 text-lg">
          <h2 id="filmstrip-title">Frame timeline</h2>
          <Badge variant="outline">{frames.length} stored</Badge>
          <span className="text-sm font-normal text-muted-foreground">
            {error
              ? `Could not load frames: ${error}`
              : `Since this page opened: ${counts.stored} kept, ${counts.rejected} rejected` +
                (counts.lastReason ? ` (last: ${counts.lastReason})` : '') +
                '. Use ← → to move, Enter to open.'}
          </span>
        </CardTitle>
      </CardHeader>
      <CardContent className="px-4">
        <FrameSearch onOpen={setSelected} />
        {frames.length === 0 ? (
          <p className="text-muted-foreground">No stored frames yet.</p>
        ) : (
          <ol ref={stripRef} className="flex gap-2 overflow-x-auto pb-2" aria-label="Stored frames, oldest first">
            {ordered.map((frame, index) => {
              const time = new Date(frame.captured_at).toLocaleTimeString()
              const parts = [
                `Frame at ${time}`,
                frame.faces_blurred > 0 ? `${frame.faces_blurred} regions blurred` : 'nothing blurred',
                frame.informative ? 'has text or objects' : null,
                frame.enhanced ? 'enhanced' : null,
              ].filter(Boolean)
              return (
                <li key={frame.id} className="shrink-0">
                  <button
                    type="button"
                    data-frame
                    aria-label={parts.join(', ')}
                    aria-pressed={selected === frame.id}
                    onClick={() => setSelected(frame.id)}
                    onKeyDown={(event) => onKeyDown(event, index)}
                    className={cn(
                      'relative block w-24 overflow-hidden rounded-md border-2 bg-black',
                      selected === frame.id ? 'border-primary' : 'border-transparent hover:border-border',
                    )}
                  >
                    <img src={frame.thumb_url} alt="" loading="lazy" className="aspect-[9/16] w-full object-cover" />
                    <span className="absolute inset-x-0 bottom-0 flex flex-wrap gap-1 bg-black/75 p-1 text-[0.7rem] font-semibold text-white">
                      {frame.faces_blurred > 0 && (
                        <span className="flex items-center gap-0.5">
                          <EyeOff className="size-3" aria-hidden />
                          {frame.faces_blurred}
                        </span>
                      )}
                      {frame.informative && <FileText className="size-3" aria-hidden />}
                      {frame.enhanced && <Sparkles className="size-3" aria-hidden />}
                    </span>
                  </button>
                  <time dateTime={frame.captured_at} className="block text-center text-xs text-muted-foreground">
                    {time}
                  </time>
                </li>
              )
            })}
          </ol>
        )}
        <p className="mt-1 flex flex-wrap gap-4 text-xs text-muted-foreground">
          <span className="flex items-center gap-1">
            <EyeOff className="size-3" aria-hidden /> regions blurred
          </span>
          <span className="flex items-center gap-1">
            <FileText className="size-3" aria-hidden /> text or objects found
          </span>
          <span className="flex items-center gap-1">
            <Sparkles className="size-3" aria-hidden /> enhanced
          </span>
        </p>
      </CardContent>
      <FrameDetailSheet frameId={selected} refreshKey={enrichedTick} onClose={() => setSelected(null)} />
    </Card>
  )
}

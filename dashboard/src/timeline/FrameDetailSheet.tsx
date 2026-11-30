// What the server knows about one stored frame, in a side drawer: the blurred image, the text
// read in it (with confidence) and the objects found. Reloads when the frame is enriched (text
// arrives a moment after storage). The drawer is a Radix dialog: focus moves into it, Escape
// closes it and focus returns to the thumbnail.
import { useEffect, useState } from 'react'
import { Badge } from '@/components/ui/badge'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { fetchFrameDetail, summariseObjects, type FrameDetail } from './frames.ts'

interface Props {
  frameId: string | null
  /** Changes when a `frame.enriched` event arrives: reload. */
  refreshKey: number
  onClose: () => void
}

export function FrameDetailSheet({ frameId, refreshKey, onClose }: Props) {
  const [detail, setDetail] = useState<FrameDetail | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!frameId) return
    let cancelled = false
    fetchFrameDetail(frameId)
      .then((loaded) => {
        if (cancelled) return
        setDetail(loaded)
        setError(null)
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : String(err))
      })
    return () => {
      cancelled = true
    }
  }, [frameId, refreshKey])

  const shown = detail && detail.id === frameId ? detail : null
  return (
    <Sheet open={frameId !== null} onOpenChange={(open) => !open && onClose()}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-lg">
        <SheetHeader>
          <SheetTitle>
            Frame {shown ? `captured at ${new Date(shown.captured_at).toLocaleTimeString()}` : 'details'}
          </SheetTitle>
          <SheetDescription>The stored picture (faces blurred), the text read in it and its objects.</SheetDescription>
        </SheetHeader>
        <div className="space-y-4 px-4 pb-6">
          {error && (
            <p role="alert" className="text-bad">
              {error}
            </p>
          )}
          {!error && !shown && <p>Loading…</p>}
          {shown && !error && (
            <>
              <a href={shown.image_url} target="_blank" rel="noreferrer" className="block">
                <img
                  src={shown.image_url}
                  alt="Stored frame, faces blurred"
                  className="mx-auto max-h-[50vh] rounded-md object-contain"
                />
              </a>
              <div className="flex flex-wrap gap-2">
                <Badge variant="outline">
                  {shown.width}×{shown.height}
                </Badge>
                <Badge variant="outline">{shown.faces_blurred} blurred</Badge>
                {shown.enhanced && <Badge variant="outline">enhanced</Badge>}
                <Badge variant="outline" className={shown.informative ? 'text-ok' : ''}>
                  {shown.informative ? 'informative' : 'not informative'}
                </Badge>
              </div>
              <section aria-labelledby="frame-text">
                <h3 id="frame-text" className="mb-1 font-semibold">
                  Text read
                </h3>
                {shown.texts.length === 0 ? (
                  <p className="text-muted-foreground">No text (or not read yet).</p>
                ) : (
                  <ul className="space-y-1">
                    {shown.texts.map((line, index) => (
                      <li key={`${index}-${line.text}`}>
                        <bdi dir="auto" lang={line.language ?? undefined}>
                          {line.text}
                        </bdi>{' '}
                        <span className="text-sm text-muted-foreground">
                          {Math.round(line.confidence * 100)}%{line.confidence < 0.6 ? ' · uncertain' : ''}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
              <section aria-labelledby="frame-objects">
                <h3 id="frame-objects" className="mb-1 font-semibold">
                  Objects
                </h3>
                {shown.objects.length === 0 ? (
                  <p className="text-muted-foreground">No objects found.</p>
                ) : (
                  <p>{summariseObjects(shown.objects).join(', ')}</p>
                )}
              </section>
            </>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}

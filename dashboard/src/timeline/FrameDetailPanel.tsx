// What the server knows about one stored frame: the blurred image, the text read in it and
// the objects found. Reloads when the frame is enriched (text arrives a moment after storage).
import { useEffect, useState } from 'react'
import { fetchFrameDetail, summariseObjects, type FrameDetail } from './frames.ts'

interface Props {
  frameId: string
  /** Changes when a `frame.enriched` event arrives: reload. */
  refreshKey: number
  onClose: () => void
}

export function FrameDetailPanel({ frameId, refreshKey, onClose }: Props) {
  const [detail, setDetail] = useState<FrameDetail | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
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

  const shown = detail?.id === frameId ? detail : null
  return (
    <aside className="frame-detail" aria-label="Frame details">
      <div className="frame-detail-head">
        <h3>Frame {shown ? `captured at ${new Date(shown.captured_at).toLocaleTimeString()}` : 'details'}</h3>
        <button type="button" onClick={onClose}>
          Close
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {!error && !shown && <p>Loading…</p>}
      {shown && !error && (
        <div className="frame-detail-body">
          <a href={shown.image_url} target="_blank" rel="noreferrer">
            <img src={shown.image_url} alt="Stored frame (faces blurred)" />
          </a>
          <div>
            <p className="frame-detail-badges">
              <span className="badge">
                {shown.width}×{shown.height}
              </span>
              {shown.faces_blurred > 0 && <span className="badge">{shown.faces_blurred} blurred</span>}
              {shown.enhanced && <span className="badge">enhanced</span>}
              <span className={`badge ${shown.informative ? 'ok' : ''}`}>
                {shown.informative ? 'informative' : 'not informative'}
              </span>
            </p>
            <h4>Text read</h4>
            {shown.texts.length === 0 ? (
              <p className="timeline-empty">No text (or not read yet).</p>
            ) : (
              <ul className="frame-texts">
                {shown.texts.map((line, index) => (
                  <li key={`${index}-${line.text}`}>
                    <span lang={line.language ?? undefined}>{line.text}</span>{' '}
                    <span className="timeline-caption">
                      {Math.round(line.confidence * 100)}%{line.confidence < 0.6 ? ' · uncertain' : ''}
                    </span>
                  </li>
                ))}
              </ul>
            )}
            <h4>Objects</h4>
            {shown.objects.length === 0 ? (
              <p className="timeline-empty">No objects found.</p>
            ) : (
              <p>{summariseObjects(shown.objects).join(', ')}</p>
            )}
          </div>
        </div>
      )}
    </aside>
  )
}

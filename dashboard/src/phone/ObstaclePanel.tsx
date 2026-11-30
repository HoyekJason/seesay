// Recent obstacle warnings (0.11.0): what the server warned the phone about, newest first.
// Loaded from GET /api/obstacles/recent (memory only on the server), then kept current from the
// `obstacle.warning` events. Whether the phone said it depends on its own setting and state.
import { useEffect, useState } from 'react'
import { TriangleAlert } from 'lucide-react'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { addObstacle, fetchRecentObstacles, type ObstacleWarning } from '../api/phone.ts'
import type { EventStream } from '../status/events.ts'

function time(at: string): string {
  const date = new Date(at)
  return Number.isNaN(date.getTime()) ? at : date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

export function ObstaclePanel({ events }: { events: EventStream }) {
  const { subscribe, connected } = events
  const [items, setItems] = useState<ObstacleWarning[]>([])

  useEffect(() => {
    let cancelled = false
    fetchRecentObstacles()
      .then((loaded) => {
        if (!cancelled) setItems(loaded)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [connected])

  useEffect(() => subscribe((event) => setItems((list) => addObstacle(list, event))), [subscribe])

  return (
    <Card className="gap-3 py-4" aria-labelledby="obstacles-title">
      <CardHeader className="px-4">
        <CardTitle className="flex items-center gap-2 text-lg">
          <TriangleAlert className="size-5" aria-hidden />
          <h2 id="obstacles-title">Obstacle warnings</h2>
        </CardTitle>
      </CardHeader>
      <CardContent className="px-4 text-sm">
        {items.length === 0 ? (
          <p className="text-muted-foreground">No warning yet.</p>
        ) : (
          <ul className="space-y-1" aria-live="polite">
            {items.map((item, index) => (
              <li key={`${item.at}-${index}`} className="flex justify-between gap-2">
                <span>
                  {item.phrases.en ?? item.label}{' '}
                  <span className="text-muted-foreground">
                    ({item.reason === 'close' ? `${Math.round(item.area * 100)} % of the view` : `grew ${Math.round((item.growth ?? 0) * 100)} %`}
                    {item.source === 'keyframe' ? `, keyframe ${item.age_s?.toFixed(1) ?? '?'} s old` : ''})
                  </span>
                </span>
                <time className="text-muted-foreground tabular-nums" dateTime={item.at}>
                  {time(item.at)}
                </time>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  )
}

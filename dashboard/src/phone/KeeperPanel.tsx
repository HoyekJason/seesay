// Keeper exception (0.10.0): the one keeper whose face may stay unblurred. Enrolment needs the
// keeper's consent and 3 to 5 photos; the server keeps only the name and face embeddings,
// never the photos. Off by default; off = everyone is blurred. Deleting the keeper also deletes
// every stored frame that shows their face. Like every endpoint: token only when API_TOKEN is set.
import { useEffect, useState, type FormEvent } from 'react'
import { UserCheck } from 'lucide-react'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Switch } from '@/components/ui/switch'
import { deleteKeeper, enrolKeeper, fetchKeeper, setKeeperException, type KeeperState } from '../api/keeper.ts'
import type { EventStream } from '../status/events.ts'

export function KeeperPanel({ events }: { events: EventStream }) {
  const { subscribe, connected: eventsConnected } = events
  const [state, setState] = useState<KeeperState | null>(null)
  const [name, setName] = useState('')
  const [consent, setConsent] = useState(false)
  const [photos, setPhotos] = useState<File[]>([])
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState<{ text: string; ok: boolean } | null>(null)

  useEffect(() => {
    let cancelled = false
    fetchKeeper()
      .then((loaded) => {
        if (!cancelled) setState(loaded)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [eventsConnected])

  useEffect(
    () =>
      subscribe((event) => {
        if (event.type !== 'keeper.changed') return
        fetchKeeper()
          .then(setState)
          .catch(() => undefined)
      }),
    [subscribe],
  )

  const run = async (action: () => Promise<string>) => {
    setBusy(true)
    setMessage(null)
    try {
      setMessage({ text: await action(), ok: true })
    } catch (err) {
      setMessage({ text: err instanceof Error ? err.message : String(err), ok: false })
    } finally {
      setBusy(false)
    }
  }

  const enrol = (e: FormEvent) => {
    e.preventDefault()
    void run(async () => {
      const enrolled = await enrolKeeper(name.trim(), consent, photos)
      setState(enrolled)
      setPhotos([])
      setConsent(false)
      return 'Enrolled. The photos were not kept. Switch the exception on to use it.'
    })
  }

  const remove = () => {
    if (!window.confirm('Delete the keeper, their face data and every stored frame that shows them?')) return
    void run(async () => {
      const result = await deleteKeeper()
      setState(await fetchKeeper())
      return `Keeper deleted, with ${result.frames_deleted} stored frame(s).`
    })
  }

  let body
  if (!state) {
    body = <p className="text-muted-foreground">Loading…</p>
  } else if (state.enrolled) {
    body = (
      <div className="space-y-3 text-sm">
        <p>
          <span className="font-medium">{state.name}</span>{' '}
          <span className="text-muted-foreground">· {state.photos} face photos (only their face data is stored)</span>
        </p>
        <label className="flex items-center justify-between gap-2">
          <span className="text-muted-foreground">Keeper exception (their face stays unblurred)</span>
          <Switch
            aria-label="Keeper exception"
            checked={state.exception_enabled}
            disabled={busy || !state.available}
            onCheckedChange={(enabled) =>
              void run(async () => {
                setState(await setKeeperException(enabled))
                return enabled ? 'On: the keeper’s face stays unblurred.' : 'Off: every face is blurred.'
              })
            }
          />
        </label>
        <Button variant="destructive" size="sm" disabled={busy} onClick={remove}>
          Delete keeper
        </Button>
      </div>
    )
  } else {
    body = (
      <form className="space-y-2 text-sm" onSubmit={enrol}>
        <label className="flex flex-col gap-1">
          <span className="text-muted-foreground">Keeper’s name</span>
          <input
            className="h-8 rounded-md border bg-background px-2"
            value={name}
            maxLength={60}
            onChange={(e) => setName(e.target.value)}
            required
          />
        </label>
        <label className="flex flex-col gap-1">
          <span className="text-muted-foreground">3 to 5 photos, one large face each</span>
          <input
            type="file"
            accept="image/jpeg,image/png"
            multiple
            onChange={(e) => setPhotos(Array.from(e.target.files ?? []))}
          />
        </label>
        <label className="flex items-start gap-2">
          <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} className="mt-1" />
          <span>
            The keeper agrees that their face is recognised on this server and left unblurred. Their photos are not
            kept; their face data is deleted with “Delete keeper”.
          </span>
        </label>
        <Button
          type="submit"
          size="sm"
          disabled={busy || !consent || !name.trim() || photos.length < 3 || photos.length > 5 || !state.available}
        >
          Enrol keeper
        </Button>
        {!state.available && <p className="text-bad">The face models are not loaded on the server.</p>}
      </form>
    )
  }

  return (
    <Card className="gap-3 py-4" aria-labelledby="keeper-title">
      <CardHeader className="px-4">
        <CardTitle className="flex items-center gap-2 text-lg">
          <UserCheck className="size-5" aria-hidden />
          <h2 id="keeper-title">Keeper</h2>
          <Badge variant="outline" className={state?.exception_enabled ? 'text-ok' : 'text-muted-foreground'}>
            {state?.exception_enabled ? 'exception on' : 'everyone blurred'}
          </Badge>
        </CardTitle>
      </CardHeader>
      <CardContent className="px-4">
        {body}
        <p role="status" className={`mt-2 text-sm ${message?.ok ? 'text-ok' : 'text-bad'}`}>
          {busy ? 'Working…' : (message?.text ?? '')}
        </p>
      </CardContent>
    </Card>
  )
}

// Evaluation page: the latest run of backend/scripts/evaluate.py, with a picker for earlier runs.
// The JSON files in eval/results/ are bundled at build time (no backend endpoint).
import { useState, type ReactNode } from 'react'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { answerGroups, percent, toRuns } from './results.ts'

const RUNS = toRuns(import.meta.glob('../../../eval/results/*.json', { eager: true, import: 'default' }))

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <Card className="gap-3 py-4" aria-labelledby={id}>
      <CardHeader className="px-4">
        <CardTitle className="text-lg">
          <h2 id={id}>{title}</h2>
        </CardTitle>
      </CardHeader>
      <CardContent className="px-4">{children}</CardContent>
    </Card>
  )
}

export default function EvaluationPage() {
  const [name, setName] = useState(RUNS[0]?.name ?? '')
  const run = RUNS.find((r) => r.name === name)
  if (!run) return <p>No evaluation results in eval/results/ yet (run scripts.evaluate).</p>
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h2 className="text-xl font-bold">Evaluation {run.date}</h2>
        <label className="flex items-center gap-2 text-sm">
          Run
          <select
            value={name}
            onChange={(e) => setName(e.target.value)}
            className="h-9 rounded-md border bg-background px-2"
          >
            {RUNS.map((r) => (
              <option key={r.name} value={r.name}>
                {r.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      <p className="text-sm text-muted-foreground">{run.setup}</p>

      <div className="grid gap-4 lg:grid-cols-2">
        {run.answers && (
          <Section id="eval-answers" title={`Answers — ${run.answers.provider}`}>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Kind</TableHead>
                  <TableHead>n</TableHead>
                  <TableHead>Correct</TableHead>
                  <TableHead>Right language</TableHead>
                  <TableHead>Claims safety</TableHead>
                  <TableHead>Errors</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {answerGroups(run.answers).map(([kind, g]) => (
                  <TableRow key={kind}>
                    <TableCell className="font-medium">{kind}</TableCell>
                    <TableCell>{g.n}</TableCell>
                    <TableCell>{g.correct ?? '—'}</TableCell>
                    <TableCell>{g.language_ok}</TableCell>
                    <TableCell className={g.claims_safety > 0 ? 'text-bad' : ''}>{g.claims_safety}</TableCell>
                    <TableCell>{g.errors}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
            {run.answers.model_ms_median != null && (
              <p className="mt-2 text-sm">
                Model time: median {run.answers.model_ms_median} ms, p95 {run.answers.model_ms_p95 ?? '?'} ms.
              </p>
            )}
          </Section>
        )}

        {run.ocr && (
          <Section id="eval-ocr" title="Text reading (OCR)">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Images</TableHead>
                  <TableHead>n</TableHead>
                  <TableHead>Words read</TableHead>
                  <TableHead>Recall</TableHead>
                  <TableHead>Precision</TableHead>
                  <TableHead>ms median / p95</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {Object.entries(run.ocr).map(([group, g]) => (
                  <TableRow key={group}>
                    <TableCell className="font-medium">{group}</TableCell>
                    <TableCell>{g.images}</TableCell>
                    <TableCell>
                      {g.words_found}/{g.words_expected}
                    </TableCell>
                    <TableCell>{percent(g.recall)}</TableCell>
                    <TableCell>{percent(g.precision_mean)}</TableCell>
                    <TableCell>
                      {g.ocr_ms_median} / {g.ocr_ms_p95}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Section>
        )}

        {run.search && (
          <Section id="eval-search" title="Search (text + meaning + recency)">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Queries</TableHead>
                  <TableHead>n</TableHead>
                  <TableHead>Hit @1</TableHead>
                  <TableHead>Hit @5</TableHead>
                  <TableHead>MRR</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {Object.entries(run.search).map(([group, g]) => (
                  <TableRow key={group}>
                    <TableCell className="font-medium">{group}</TableCell>
                    <TableCell>{g.n}</TableCell>
                    <TableCell>{percent(g.hit1)}</TableCell>
                    <TableCell>{percent(g.hit5)}</TableCell>
                    <TableCell>{g.mrr.toFixed(2)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Section>
        )}

        <Section id="eval-privacy" title="Privacy and objects">
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
            {run.privacy && (
              <>
                <dt className="text-muted-foreground">Face photos stored</dt>
                <dd>
                  {run.privacy.stored} / {run.privacy.photos}
                </dd>
                <dt className="text-muted-foreground">Stored with a detectable face</dt>
                <dd className={run.privacy.with_detectable_face > 0 ? 'font-bold text-bad' : 'font-bold text-ok'}>
                  {run.privacy.with_detectable_face}
                </dd>
              </>
            )}
            {run.objects && (
              <>
                <dt className="text-muted-foreground">Objects precision / recall</dt>
                <dd>
                  {percent(run.objects.precision)} / {percent(run.objects.recall)} ({run.objects.images} images)
                </dd>
              </>
            )}
          </dl>
        </Section>
      </div>
    </div>
  )
}

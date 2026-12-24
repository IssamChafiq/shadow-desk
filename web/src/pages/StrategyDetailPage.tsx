import { FileQuestion, FlaskConical, Search } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link, useParams } from 'react-router'

import { useListRuns } from '@/api/generated/endpoints/runs/runs'
import { useGetStrategy, useScreenPairs } from '@/api/generated/endpoints/strategies/strategies'
import { useListUniverses } from '@/api/generated/endpoints/universes/universes'
import type { PairsScreenOut, StrategyOut } from '@/api/generated/model'
import { EmptyState } from '@/components/EmptyState'
import { Markdown } from '@/components/Markdown'
import { PageHeader } from '@/components/PageHeader'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { FAMILY_LABEL } from '@/features/strategies/families'
import { ParityBadge } from '@/features/engines/ParityBadge'
import { useEngineLabel } from '@/features/engines/useEngineLabel'
import { TrialNote } from '@/features/validation/TrialNote'
import { formatDateTime, formatNumber } from '@/lib/format'
import { type JsonSchema, boundsText, fieldSpecs } from '@/lib/schemaForm/schema'

/** One strategy's page: rationale, rules, parameters, references, parity, runs. */
export function StrategyDetailPage() {
  const { strategyId = '' } = useParams()
  const query = useGetStrategy(strategyId)
  const strategy = query.data?.status === 200 ? query.data.data : null

  if (query.isLoading) return <Skeleton className="h-96" />
  if (!strategy) {
    return (
      <EmptyState icon={FileQuestion} title="Unknown strategy">
        No strategy is registered as <span className="font-mono">{strategyId}</span>. <Link to="/strategies" className="underline">Back to the library</Link>.
      </EmptyState>
    )
  }
  return <StrategyView strategy={strategy} />
}

function StrategyView({ strategy }: { strategy: StrategyOut }) {
  const specs = useMemo(() => fieldSpecs(strategy.params_schema as JsonSchema), [strategy])
  const engineLabel = useEngineLabel()
  return (
    <>
      <PageHeader title={strategy.name} description={strategy.summary} />
      <div className="mb-4 flex flex-wrap items-center gap-2 text-sm">
        <Badge variant="outline">{FAMILY_LABEL[strategy.family] ?? strategy.family}</Badge>
        {strategy.can_short && <Badge variant="outline">can short</Badge>}
        <span className="text-muted-foreground">
          Default universe <span className="font-mono">{strategy.default_universe}</span>
        </span>
        <Button asChild size="sm" className="ml-auto">
          <Link to="/lab">
            <FlaskConical className="size-4" aria-hidden /> Try it in the Lab
          </Link>
        </Button>
      </div>
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Why it might work</CardTitle>
          </CardHeader>
          <CardContent className="text-sm">
            <Markdown source={strategy.rationale_md} />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Rules</CardTitle>
          </CardHeader>
          <CardContent className="text-sm">
            <Markdown source={strategy.rules_md} />
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Parameters</CardTitle>
          </CardHeader>
          <CardContent>
            {specs.length === 0 ? (
              <p className="text-sm text-muted-foreground">No parameters.</p>
            ) : (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Parameter</TableHead>
                    <TableHead>Meaning</TableHead>
                    <TableHead className="text-right">Default</TableHead>
                    <TableHead className="text-right">Range</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {specs.map((s) => (
                    <TableRow key={s.name}>
                      <TableCell className="font-mono text-xs">{s.name}</TableCell>
                      <TableCell className="text-xs">{s.description ?? s.label}</TableCell>
                      <TableCell className="text-right font-mono text-xs">{JSON.stringify(s.default ?? null)}</TableCell>
                      <TableCell className="text-right font-mono text-xs">{boundsText(s) ?? (s.options.length ? s.options.join(' | ') : '')}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            )}
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>When it loses</CardTitle>
          </CardHeader>
          <CardContent className="grid gap-4 text-sm">
            <ul className="list-disc pl-5">
              {strategy.failure_modes.map((f) => (
                <li key={f}>{f}</li>
              ))}
            </ul>
            <div>
              <h3 className="mb-1 font-medium">References</h3>
              <ul className="list-disc pl-5 text-xs text-muted-foreground">
                {strategy.references.map((r) => (
                  <li key={r.title}>
                    {r.authors} ({r.year}).{' '}
                    {r.link ? (
                      <a href={r.link} target="_blank" rel="noreferrer" className="underline">
                        {r.title}
                      </a>
                    ) : (
                      r.title
                    )}
                  </li>
                ))}
              </ul>
            </div>
            <div>
              <h3 className="mb-1 font-medium">Engine parity</h3>
              <p className="mb-2 text-xs text-muted-foreground">Same trades as the reference engine on three test markets.</p>
              <Table aria-label="Engine parity">
                <TableHeader>
                  <TableRow>
                    <TableHead>Engine</TableHead>
                    <TableHead>Parity</TableHead>
                    <TableHead>Note</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(strategy.parity ?? []).map((p) => (
                    <TableRow key={p.engine}>
                      <TableCell className="text-xs">{engineLabel(p.engine)}</TableCell>
                      <TableCell>
                        <ParityBadge parity={p} />
                      </TableCell>
                      <TableCell className="text-xs whitespace-normal">{p.note}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </CardContent>
        </Card>
      </div>
      {strategy.id === 'pairs_coint' && <PairsScreenPanel />}
      <StrategyRuns strategyId={strategy.id} />
    </>
  )
}

function StrategyRuns({ strategyId }: { strategyId: string }) {
  const runs = useListRuns({ uses: strategyId, limit: 20 })
  const page = runs.data?.status === 200 ? runs.data.data : null
  const engineLabel = useEngineLabel({ enabled: page?.items.some((r) => r.engine !== 'reference') ?? false })
  return (
    <Card className="mt-4">
      <CardHeader>
        <CardTitle>Runs that use it</CardTitle>
        <CardDescription>Alone or as a sleeve of a stack.</CardDescription>
      </CardHeader>
      <CardContent>
        {page && page.items.length === 0 && <p className="text-sm text-muted-foreground">No run yet.</p>}
        {page && page.items.length > 0 && (
          <Table aria-label="Runs that use it">
            <TableHeader>
              <TableRow>
                <TableHead>Run</TableHead>
                <TableHead>Created</TableHead>
                <TableHead>As</TableHead>
                <TableHead className="text-right">Sharpe</TableHead>
                <TableHead>Research family</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {page.items.map((r) => (
                <TableRow key={r.run_id}>
                  <TableCell>
                    <Link to={`/runs/${r.run_id}`} className="font-mono text-xs underline">
                      {r.run_id}
                    </Link>
                  </TableCell>
                  <TableCell className="text-xs">{formatDateTime(r.created_at)}</TableCell>
                  <TableCell className="text-xs">
                    {r.sleeves?.length ? `sleeve of ${r.sleeves.join(' + ')}` : 'alone'}
                    {r.engine !== 'reference' && <div className="text-[11px] text-muted-foreground">{engineLabel(r.engine)}</div>}
                  </TableCell>
                  <TableCell className="text-right font-mono text-xs">
                    {formatNumber(r.sharpe)}
                    <div>
                      <TrialNote trials={r.trials} trialNumber={r.trial_count} />
                    </div>
                  </TableCell>
                  <TableCell className="font-mono text-xs">{r.research_family}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  )
}

function PairsScreenPanel() {
  const universes = useListUniverses()
  const withPairs = (universes.data?.status === 200 ? universes.data.data : []).filter((u) => u.pairs.length > 0)
  const [universe, setUniverse] = useState('')
  const chosen = universe || withPairs[0]?.name || ''
  const screen = useScreenPairs()
  const [result, setResult] = useState<PairsScreenOut | null>(null)
  const [error, setError] = useState<string | null>(null)

  const run = async () => {
    setError(null)
    const response = await screen.mutateAsync({ data: { universe: chosen } })
    if (response.status === 200) setResult(response.data)
    else setError(response.data.errors?.map((e) => e.msg).join('; ') ?? response.data.detail ?? 'The screen failed.')
  }

  return (
    <Card className="mt-4">
      <CardHeader>
        <CardTitle>Pairs screen</CardTitle>
        <CardDescription>
          The test the strategy runs every session: Engle-Granger p-value, half-life and z-score over the formation window. A pair trades only when
          it passes.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3">
        <div className="flex items-end gap-2">
          <div className="grid gap-1.5">
            <Label htmlFor="pairs-universe">Candidate pairs from</Label>
            <Select value={chosen} onValueChange={setUniverse}>
              <SelectTrigger id="pairs-universe" className="w-72">
                <SelectValue placeholder="A universe with pairs" />
              </SelectTrigger>
              <SelectContent>
                {withPairs.map((u) => (
                  <SelectItem key={u.name} value={u.name}>
                    {u.name} · {u.pairs.length} pairs
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <Button type="button" onClick={() => void run()} disabled={!chosen || screen.isPending}>
            <Search className="size-4" aria-hidden /> {screen.isPending ? 'Screening…' : 'Screen'}
          </Button>
        </div>
        {error && (
          <p role="alert" className="text-sm text-destructive">
            {error}
          </p>
        )}
        {result && (
          <Table aria-label="Pairs screen result">
            <TableHeader>
              <TableRow>
                <TableHead>Pair</TableHead>
                <TableHead>Verdict</TableHead>
                <TableHead className="text-right">p-value</TableHead>
                <TableHead className="text-right">Half-life</TableHead>
                <TableHead className="text-right">β</TableHead>
                <TableHead className="text-right">z</TableHead>
                <TableHead>Why</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {result.pairs.map((p) => (
                <TableRow key={`${p.y}-${p.x}`}>
                  <TableCell className="font-mono text-xs">
                    {p.y} / {p.x}
                  </TableCell>
                  <TableCell>
                    <Badge variant={p.passed ? 'secondary' : 'outline'}>{p.passed ? 'passes' : 'fails'}</Badge>
                  </TableCell>
                  <TableCell className="text-right font-mono text-xs">{formatNumber(p.pvalue, 3)}</TableCell>
                  <TableCell className="text-right font-mono text-xs">{formatNumber(p.half_life, 1)}</TableCell>
                  <TableCell className="text-right font-mono text-xs">{formatNumber(p.beta, 3)}</TableCell>
                  <TableCell className="text-right font-mono text-xs">{formatNumber(p.zscore, 2)}</TableCell>
                  <TableCell className="text-xs">{p.reasons.join('; ')}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
        {result && (
          <p className="text-xs text-muted-foreground">
            As of {result.as_of}, formation {result.formation} sessions.
          </p>
        )}
      </CardContent>
    </Card>
  )
}

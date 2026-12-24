import type { WalkForwardOut, WalkForwardResult } from '@/api/generated/model'
import { useChartTheme } from '@/components/charts/chartTheme'
import { EChart } from '@/components/charts/EChart'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { useEngineLabel } from '@/features/engines/useEngineLabel'
import { formatMetric, metricLabel } from '@/features/runs/metricFormat'
import { useBaseRun } from '@/features/sweeps/useBaseRun'
import { axisLabel, formatAxisValue, type Scalar } from '@/features/validation/axes'
import { TrialNote } from '@/features/validation/TrialNote'
import { walkForwardCurveOption } from '@/features/walkforward/curveOption'
import { OBJECTIVE_LABEL, ratioPercent, ratioSentence } from '@/features/walkforward/ratio'
import { formatInteger, formatRatio, formatSession, formatSignedPercent } from '@/lib/format'

type Finished = WalkForwardOut & { result: WalkForwardResult }

const BASIS_LABEL: Record<string, string> = { adjusted: 'Adjusted prices', raw_with_actions: 'Raw prices + dividends' }

const range = (first: string | undefined, last: string | undefined) => `${formatSession(first)} → ${formatSession(last)}`
const years = (n: number) => `${formatInteger(n)} ${n === 1 ? 'year' : 'years'}`

/** A finished walk-forward: only what the parameters did on data they were not chosen on. */
export function WalkForwardReport({ data }: { data: Finished }) {
  const { result, request, study, trials } = data
  const base = useBaseRun(study.base_run_id)
  const objective = request.objective ?? 'sharpe'
  const name = OBJECTIVE_LABEL[objective]
  const headline: ('cagr' | 'max_drawdown' | 'calmar')[] = ['cagr', 'max_drawdown']
  if (objective === 'calmar') headline.push('calmar')

  return (
    <div className="grid gap-5">
      <section aria-label="Out-of-sample result" className="grid gap-2">
        <p className="flex flex-wrap items-baseline gap-2">
          <span className="text-lg font-semibold">Out-of-sample Sharpe {formatMetric('sharpe', result.metrics.sharpe)}</span>
          <TrialNote trials={trials} />
        </p>
        <dl className="num flex flex-wrap gap-x-6 gap-y-1 text-sm">
          {headline.map((key) => (
            <Item key={key} term={`Out-of-sample ${metricLabel(key)}`} value={formatMetric(key, result.metrics[key])} />
          ))}
          <Item term="Degradation ratio" value={result.degradation === null ? 'n/a' : ratioPercent(result.degradation)} />
        </dl>
        <p className="text-sm">{ratioSentence(result, objective)}</p>
        <p className="num text-sm text-muted-foreground">
          Average in-sample {name} {formatRatio(result.in_sample_mean)} (not corrected for the number of tries) · out-of-sample {name}{' '}
          {formatRatio(result.out_of_sample)}
        </p>
      </section>

      {result.warnings.length > 0 && (
        <Alert>
          <AlertTitle>Warnings</AlertTitle>
          <AlertDescription>
            <ul className="list-disc pl-4">
              {result.warnings.map((warning, i) => (
                <li key={i}>{warning}</li>
              ))}
            </ul>
          </AlertDescription>
        </Alert>
      )}

      <Curve result={result} />

      <section aria-label="Windows" className="grid gap-2">
        <h3 className="text-sm font-medium">Windows</h3>
        <p className="text-sm text-muted-foreground">
          The {name} values in this table are per window and are not corrected for the number of tries. The DSR above is for the whole
          out-of-sample curve.
        </p>
        <div className="max-h-96 overflow-auto rounded-md border">
          <Table aria-label="Walk-forward windows">
            <TableHeader>
              <TableRow>
                <TableHead>Window</TableHead>
                <TableHead>In sample</TableHead>
                <TableHead>Out of sample</TableHead>
                <TableHead>Chosen parameters</TableHead>
                <TableHead className="text-right">In-sample {name}</TableHead>
                <TableHead className="text-right">Out-of-sample {name}</TableHead>
                <TableHead className="text-right">Out-of-sample return</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {result.windows.map((w) => (
                <TableRow key={w.index}>
                  <TableCell className="num">{w.index + 1}</TableCell>
                  <TableCell className="num">{range(w.in_sample_start, w.in_sample_end)}</TableCell>
                  <TableCell className="num">{range(w.out_of_sample_start, w.out_of_sample_end)}</TableCell>
                  <TableCell className="num">
                    {w.chosen === null
                      ? 'None: stayed in cash'
                      : request.axes
                          .map((a) => `${axisLabel(a.path, base.options)} ${formatAxisValue((w.chosen![a.path] as Scalar | undefined) ?? null)}`)
                          .join(', ')}
                  </TableCell>
                  <TableCell className="num text-right">{formatRatio(w.in_sample)}</TableCell>
                  <TableCell className="num text-right">{formatRatio(w.out_of_sample)}</TableCell>
                  <TableCell className="num text-right">{formatSignedPercent(w.out_of_sample_return)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      </section>

      <Assumptions data={data} base={base} />
    </div>
  )
}

function Item({ term, value }: { term: string; value: string }) {
  return (
    <div className="flex gap-1">
      <dt className="text-muted-foreground">{term}</dt>
      <dd className="font-medium">{value}</dd>
    </div>
  )
}

function Curve({ result }: { result: WalkForwardResult }) {
  const theme = useChartTheme()
  if (result.equity.length === 0) return <p className="text-sm">There is no out-of-sample curve to draw.</p>
  return (
    <section aria-label="Out-of-sample equity" className="grid gap-2">
      <h3 className="text-sm font-medium">Stitched out-of-sample equity</h3>
      <p className="text-sm text-muted-foreground">Dashed vertical lines mark where each out-of-sample window starts (W1 is window 1).</p>
      <EChart
        option={walkForwardCurveOption(theme, result.sessions, result.equity, result.windows)}
        label={`Out-of-sample equity from ${range(result.sessions[0], result.sessions.at(-1))}, with a line at the start of each window`}
        className="h-80"
      />
    </section>
  )
}

/**
 * What the numbers rest on. Not the run's assumptions strip: its trial number is the base
 * run's, and the engine here is always the reference one, whatever made the base run.
 */
function Assumptions({ data, base }: { data: Finished; base: ReturnType<typeof useBaseRun> }) {
  const engineLabel = useEngineLabel()
  const { request, result, trials } = data
  const a = base.run?.assumptions
  const items: [string, string][] = [
    ['Engine', engineLabel('reference')],
    ...(a
      ? ([
          ['Price basis', BASIS_LABEL[a.price_basis] ?? a.price_basis],
          ['Fills', a.fill_timing_label],
          ['Commission', a.commission],
          ['Slippage', a.slippage],
        ] as [string, string][])
      : []),
    ['Windows', `${years(request.in_sample_years ?? 3)} in sample, ${years(request.out_of_sample_years ?? 1)} out of sample, ${request.anchored ? 'anchored' : 'rolling'}`],
    ['Objective', OBJECTIVE_LABEL[request.objective ?? 'sharpe']],
    ['Period', range(result.windows[0]?.in_sample_start, result.windows.at(-1)?.out_of_sample_end)],
    ['Trials', `${formatInteger(trials.trial_count)} in ${trials.family}`],
  ]
  return (
    <section aria-label="Assumptions and limits" className="grid gap-2">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md border bg-muted/30 px-3 py-2 text-xs">
        <dl aria-label="Assumptions" className="contents">
          {items.map(([term, value]) => (
            <Item key={term} term={term} value={value} />
          ))}
        </dl>
        {a?.frictionless && (
          <Badge variant="destructive" title="No commission or slippage: results are optimistic">
            Frictionless
          </Badge>
        )}
        {a?.fill_timing === 'same_close' && (
          <Badge variant="destructive" title="Fills at the close the decision was computed from: optimistic">
            Same-close fills
          </Badge>
        )}
      </div>
      {!a && (
        <p role="status" className="text-sm text-muted-foreground">
          {base.notFound || base.failed
            ? 'Price basis, fill timing and costs are unavailable: the base run could not be loaded.'
            : 'Loading the assumptions of the base run…'}
        </p>
      )}
      <p className="text-sm text-muted-foreground">
        Each out-of-sample window starts in cash with the equity the previous one ended with. The cost of selling everything at the end of a
        window is not charged, so results are slightly optimistic.
      </p>
    </section>
  )
}

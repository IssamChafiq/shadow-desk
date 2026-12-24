import type { ReactNode } from 'react'

import type { SensitivityPoint, TrialContext } from '@/api/generated/model'
import { useChartTheme } from '@/components/charts/chartTheme'
import { EChart } from '@/components/charts/EChart'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { sensitivityOption } from '@/features/robustness/sensitivityOption'
import { shiftLabel, startRangeSentence } from '@/features/robustness/words'
import { formatMetric, metricLabel } from '@/features/runs/metricFormat'
import { TrialNote } from '@/features/validation/TrialNote'
import { formatInteger, formatSession } from '@/lib/format'

const METRICS = ['sharpe', 'cagr', 'max_drawdown'] as const

interface Base {
  trials: TrialContext
  trialNumber: number
}

function Section({ name, title, trials, trialNumber, children }: Base & { name: string; title: string; children: ReactNode }) {
  return (
    <section aria-label={name} className="grid gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-medium">{title}</h3>
        <TrialNote trials={trials} trialNumber={trialNumber} />
      </div>
      {children}
    </section>
  )
}

interface PointsTableProps {
  label: string
  heads: string[]
  points: SensitivityPoint[]
  lead: (point: SensitivityPoint) => string[]
}

/** The figures of each variation; one that failed shows why in place of them. */
function PointsTable({ label, heads, points, lead }: PointsTableProps) {
  return (
    <div className="overflow-auto rounded-md border">
      <Table aria-label={label}>
        <TableHeader>
          <TableRow>
            {heads.map((head) => (
              <TableHead key={head}>{head}</TableHead>
            ))}
            {METRICS.map((key) => (
              <TableHead key={key} className="text-right">
                {metricLabel(key)}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {points.map((point, i) => (
            <TableRow key={i}>
              {lead(point).map((text, j) => (
                <TableCell key={j} className="num">
                  {text}
                </TableCell>
              ))}
              {point.error !== null ? (
                <TableCell colSpan={METRICS.length} className="whitespace-normal">
                  {point.error}
                </TableCell>
              ) : (
                METRICS.map((key) => (
                  <TableCell key={key} className="num text-right">
                    {formatMetric(key, point[key])}
                  </TableCell>
                ))
              )}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}

/** Costs: whether the result survives frictions higher than assumed, and what they take at all. */
export function CostSection({ costs, ...base }: Base & { costs: SensitivityPoint[] }) {
  const theme = useChartTheme()
  const factors = costs.map((p) => p.factor ?? 0)
  const times = (p: SensitivityPoint) => `${formatInteger(p.factor)}×${p.factor === 1 ? ' (as run)' : ''}`
  return (
    <Section name="Cost sensitivity" title="Cost sensitivity" {...base}>
      {costs.length === 0 ? (
        <p className="text-sm">The cost sensitivity could not be computed. See the warnings.</p>
      ) : (
        <>
          <p className="text-sm text-muted-foreground">
            Every trading and borrowing cost multiplied by {formatInteger(Math.min(...factors))} to {formatInteger(Math.max(...factors))}.
          </p>
          <PointsTable label="Cost sensitivity" heads={['Costs']} points={costs} lead={(p) => [times(p)]} />
          <EChart
            option={sensitivityOption(theme, 'Cost factor', costs.map(times), costs.map((p) => p.sharpe))}
            label="Sharpe by cost factor"
            className="h-64"
          />
        </>
      )}
    </Section>
  )
}

interface StartSectionProps extends Base {
  starts: SensitivityPoint[]
  commonStart: string | null
  lastSession: string
}

/** Start date: how much the result owes to the day the strategy happened to begin. */
export function StartSection({ starts, commonStart, lastSession, ...base }: StartSectionProps) {
  const theme = useChartTheme()
  const failed = starts.filter((p) => p.error !== null)
  return (
    <Section name="Start-date sensitivity" title="Start-date sensitivity" {...base}>
      {starts.length === 0 ? (
        <p className="text-sm">The start-date sensitivity was not computed. See the warnings.</p>
      ) : (
        <>
          <p className="num text-sm">{startRangeSentence(starts)}</p>
          <p className="num text-sm text-muted-foreground">
            All figures are measured only on the period every start date has in common, {formatSession(commonStart)} to{' '}
            {formatSession(lastSession)}. So even the original start differs here from the run's own Sharpe.
          </p>
          <EChart
            option={sensitivityOption(
              theme,
              'Sessions later',
              starts.map((p) => formatInteger(p.shift)),
              starts.map((p) => p.sharpe),
            )}
            label="Sharpe by start date"
            className="h-64"
          />
          {failed.length > 0 && (
            <ul aria-label="Start dates without figures" className="list-disc pl-4 text-sm">
              {failed.map((p) => (
                <li key={p.shift}>
                  No figures for the start on {formatSession(p.start)} ({shiftLabel(p.shift ?? 0)}): {p.error}
                </li>
              ))}
            </ul>
          )}
          <details>
            <summary className="cursor-pointer text-sm">All start dates</summary>
            <PointsTable
              label="Start-date sensitivity"
              heads={['Start', 'Shift']}
              points={starts}
              lead={(p) => [formatSession(p.start), shiftLabel(p.shift ?? 0)]}
            />
          </details>
        </>
      )}
    </Section>
  )
}

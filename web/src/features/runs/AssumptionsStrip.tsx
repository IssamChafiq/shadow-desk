import type { RunAssumptions } from '@/api/generated/model'
import { Badge } from '@/components/ui/badge'
import { useEngineLabel } from '@/features/engines/useEngineLabel'
import { formatSession } from '@/lib/format'

interface AssumptionsStripProps {
  assumptions: RunAssumptions
  firstSession: string
  lastSession: string
}

const BASIS_LABEL: Record<string, string> = {
  adjusted: 'Adjusted prices',
  raw_with_actions: 'Raw prices + dividends',
}

/**
 * The labels every result is shown with: engine, price basis, costs,
 * fill timing, period and trial count. A number without them is not shown.
 */
export function AssumptionsStrip({ assumptions: a, firstSession, lastSession }: AssumptionsStripProps) {
  const engineLabel = useEngineLabel()
  const items: [string, string][] = [
    ['Engine', engineLabel(a.engine)],
    ['Price basis', BASIS_LABEL[a.price_basis] ?? a.price_basis],
    ['Fills', a.fill_timing_label],
    ['Commission', a.commission],
    ['Slippage', a.slippage],
    ...((a.gross_cap ?? 1) > 1 ? ([['Leverage', `gross cap ${a.gross_cap}x, margin ${a.margin}`]] as [string, string][]) : []),
    ['Period', `${formatSession(firstSession)} → ${formatSession(lastSession)}`],
    ['Trial', `#${a.trial_count} in ${a.research_family}`],
  ]
  return (
    <dl aria-label="Assumptions" className="flex flex-wrap items-center gap-x-4 gap-y-1 rounded-md border bg-muted/30 px-3 py-2 text-xs">
      {items.map(([term, value]) => (
        <div key={term} className="flex gap-1">
          <dt className="text-muted-foreground">{term}</dt>
          <dd className="font-medium">{value}</dd>
        </div>
      ))}
      {a.frictionless && (
        <Badge variant="destructive" title="No commission or slippage: results are optimistic">
          Frictionless
        </Badge>
      )}
      {a.fill_timing === 'same_close' && (
        <Badge variant="destructive" title="Fills at the close the decision was computed from: optimistic">
          Same-close fills
        </Badge>
      )}
    </dl>
  )
}

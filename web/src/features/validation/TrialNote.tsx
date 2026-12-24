import { useId } from 'react'

import type { TrialContext } from '@/api/generated/model'
import { Badge } from '@/components/ui/badge'
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip'
import { formatInteger, formatPercent, formatRatio } from '@/lib/format'

/** A whole percentage that never rounds an uncertain probability to certainty. */
function formatDsr(dsr: number | null): string {
  if (dsr === null) return 'n/a'
  const text = formatPercent(dsr, 0)
  if (dsr < 1 && text === formatPercent(1, 0)) return '>99 %'
  if (dsr > 0 && text === formatPercent(0, 0)) return '<1 %'
  return text
}

function explain({ dsr, expected_max_sharpe, post_vault }: TrialContext, trialNumber?: number): string[] {
  const benchmark = expected_max_sharpe === null ? '' : ` Here that luck benchmark is an annualised Sharpe of ${formatRatio(expected_max_sharpe)}.`
  const missing = dsr === null ? ' It cannot be computed (yet) for this result.' : ''
  return [
    'Trials: how many configurations were tried in this research family, up to now. The more are tried, the better the best one looks by luck alone.',
    ...(trialNumber === undefined ? [] : [`This run was trial #${formatInteger(trialNumber)} of its family when it was made.`]),
    `DSR (Deflated Sharpe Ratio): the probability that the true Sharpe is above the best Sharpe luck alone would give among that many trials.${benchmark}${missing}`,
    ...(post_vault ? ['Post-vault: the run was made after the hold-out period was opened, so it is no longer an untouched test.'] : []),
  ]
}

/**
 * What goes next to every Sharpe ratio: how many configurations were tried and the
 * Deflated Sharpe Ratio that corrects for it. The tooltip explains both.
 * ``trialNumber`` is the count a run had when it was made (its ``trial_count``).
 * It brings its own tooltip provider, and lets clicks through to a clickable row.
 */
export function TrialNote({ trials, trialNumber }: { trials: TrialContext; trialNumber?: number }) {
  const descriptionId = useId()
  const lines = explain(trials, trialNumber)
  const count = `${formatInteger(trials.trial_count)} ${trials.trial_count === 1 ? 'trial' : 'trials'}`
  return (
    <TooltipProvider delayDuration={200}>
      <Tooltip>
        <TooltipTrigger asChild>
          <span
            tabIndex={0}
            aria-describedby={descriptionId}
            className="inline-flex cursor-help items-center gap-1.5 rounded-sm font-sans text-[11px] font-normal whitespace-nowrap text-muted-foreground tabular-nums focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none"
          >
            <span className="underline decoration-dotted underline-offset-2">
              {count} · DSR {formatDsr(trials.dsr)}
            </span>
            {trials.post_vault && <Badge variant="outline">post-vault</Badge>}
          </span>
        </TooltipTrigger>
        <TooltipContent className="max-w-xs flex-col items-start">
          {lines.map((line) => (
            <p key={line}>{line}</p>
          ))}
        </TooltipContent>
      </Tooltip>
      {/* Hidden, so that it describes the note without becoming part of a table cell's name. */}
      <span id={descriptionId} hidden>
        {lines.join(' ')}
      </span>
    </TooltipProvider>
  )
}

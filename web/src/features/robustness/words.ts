/** The robustness figures put into sentences. */
import type { BootstrapResult, SensitivityPoint } from '@/api/generated/model'
import { formatInteger, formatRatio, formatSession } from '@/lib/format'

/**
 * Which of the Sharpe and CAGR intervals contain zero. Max drawdown is left out:
 * it is never positive, so zero says nothing about it. An interval above zero is
 * no proof of an edge, so nothing of the sort is said.
 */
export function zeroSentence({ sharpe, cagr }: BootstrapResult): string {
  const known = (
    [
      ['Sharpe', sharpe],
      ['CAGR', cagr],
    ] as const
  ).flatMap(([name, { low, high }]) => (low === null || high === null ? [] : [{ name, zero: low <= 0 && high >= 0 }]))
  if (known.length === 0) return ''
  const inside = known.filter((k) => k.zero).map((k) => k.name)
  if (inside.length === 2) return `Here the ${inside.join(' and ')} intervals contain zero.`
  if (inside.length === 1) return `Here the ${inside[0]} interval contains zero.`
  if (known.length === 2) return 'Here neither the Sharpe nor the CAGR interval contains zero.'
  return `Here the ${known[0]!.name} interval does not contain zero.`
}

export const shiftLabel = (shift: number): string => (shift === 0 ? 'the original start' : `${formatInteger(shift)} sessions later`)

/** Lowest and highest Sharpe over the start dates: the size of the timing luck. */
export function startRangeSentence(starts: SensitivityPoint[]): string {
  const known = starts.flatMap((p) => (p.sharpe === null || p.shift === null ? [] : [{ ...p, sharpe: p.sharpe, shift: p.shift }]))
  if (known.length === 0) return 'No start date gave a Sharpe.'
  const describe = (p: (typeof known)[number]) => `${formatRatio(p.sharpe)} (start ${formatSession(p.start)}, ${shiftLabel(p.shift)})`
  if (known.length === 1) return `Only one start date gave a Sharpe: ${describe(known[0]!)}.`
  const lowest = known.reduce((a, b) => (b.sharpe < a.sharpe ? b : a))
  const highest = known.reduce((a, b) => (b.sharpe > a.sharpe ? b : a))
  // Compared as shown: "from 0.41 to 0.41" would say nothing.
  if (formatRatio(lowest.sharpe) === formatRatio(highest.sharpe))
    return `Sharpe is ${formatRatio(lowest.sharpe)} for all ${formatInteger(known.length)} start dates with a figure.`
  return `Sharpe ranges from ${describe(lowest)} to ${describe(highest)}.`
}

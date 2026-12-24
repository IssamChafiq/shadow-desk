import type { WalkForwardRequestObjective, WalkForwardResult } from '@/api/generated/model'
import { formatPercent, formatRatio } from '@/lib/format'

export const OBJECTIVE_LABEL: Record<WalkForwardRequestObjective, string> = { sharpe: 'Sharpe', calmar: 'Calmar' }

/** The degradation ratio as a whole percentage; rounding never turns "almost" into "all" or "none". */
export function ratioPercent(ratio: number): string {
  const text = formatPercent(ratio, 0)
  if (ratio > 0 && ratio < 1 && text === formatPercent(1, 0)) return '>99 %'
  if (ratio > 0 && text === formatPercent(0, 0)) return '<1 %'
  if (ratio > 1 && text === formatPercent(1, 0)) return '>100 %'
  return text
}

/**
 * The degradation ratio in words: how much of the objective the parameters were chosen for
 * was still there on data they had not seen. Without a ratio, the reason why.
 */
export function ratioSentence(
  { degradation, in_sample_mean, out_of_sample }: Pick<WalkForwardResult, 'degradation' | 'in_sample_mean' | 'out_of_sample'>,
  objective: WalkForwardRequestObjective,
): string {
  const name = OBJECTIVE_LABEL[objective]
  if (degradation === null) {
    if (in_sample_mean === null) return `There is no degradation ratio: no window had a ${name} in sample.`
    if (in_sample_mean <= 0)
      return `There is no degradation ratio: the average in-sample ${name} is not positive (${formatRatio(in_sample_mean)}), so there was nothing to keep.`
    if (out_of_sample === null) return `There is no degradation ratio: the stitched out-of-sample curve has no ${name}.`
    return 'There is no degradation ratio.'
  }
  if (degradation < 0) {
    const value = formatRatio(out_of_sample)
    // A value that rounds to zero would read as "not negative".
    const shown = value === '-0.00' ? 'just below 0' : value
    return `The in-sample ${name} did not survive: out of sample the ${name} was negative (${shown}).`
  }
  if (degradation === 0) return `Out of sample, the strategy kept nothing of its in-sample ${name}.`
  const percent = ratioPercent(degradation).replace('>', 'more than ').replace('<', 'less than ')
  if (degradation > 1) return `The strategy did better out of sample than in sample: its ${name} was ${percent} of the in-sample ${name}.`
  return `Out of sample, the strategy kept ${percent} of its in-sample ${name}.`
}

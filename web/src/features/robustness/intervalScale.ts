/** Positions in an interval chart, as fractions of its width. Null: nothing to draw there. */
export interface IntervalScale {
  low: number | null
  high: number | null
  estimate: number | null
  zero: number | null
}

/**
 * The scale of one interval chart. Each metric has its own, because a CAGR and a
 * Sharpe share no unit. Zero is placed only when it falls inside the drawn range.
 */
export function intervalScale(low: number | null, high: number | null, estimate: number | null): IntervalScale | null {
  const known = [low, high, estimate].filter((v): v is number => v !== null && Number.isFinite(v))
  if (known.length === 0) return null
  const min = Math.min(...known)
  const max = Math.max(...known)
  // A single value still needs a width around it.
  const pad = max > min ? (max - min) * 0.1 : Math.abs(max) * 0.5 || 1
  const from = min - pad
  const span = max + pad - from
  const at = (v: number | null) => (v === null || !Number.isFinite(v) ? null : (v - from) / span)
  const zero = at(0)!
  return { low: at(low), high: at(high), estimate: at(estimate), zero: zero >= 0 && zero <= 1 ? zero : null }
}

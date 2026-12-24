import { describe, expect, it } from 'vitest'

import type { BootstrapResult, Interval, SensitivityPoint } from '@/api/generated/model'
import { sensitivityOption } from '@/features/robustness/sensitivityOption'
import { startRangeSentence, zeroSentence } from '@/features/robustness/words'

const interval = (low: number | null, high: number | null): Interval => ({ estimate: 0, low, high })
const boot = (sharpe: Interval, cagr: Interval): BootstrapResult => ({
  sharpe,
  cagr,
  max_drawdown: interval(-0.4, 0),
  confidence: 0.95,
  paths: 1000,
  block_length: 5,
})
const start = (shift: number, sharpe: number | null): SensitivityPoint => ({
  shift,
  sharpe,
  start: `2016-01-${String(4 + shift).padStart(2, '0')}`,
  factor: null,
  cagr: null,
  max_drawdown: null,
  error: null,
})

describe('zeroSentence', () => {
  const across = interval(-0.1, 0.5)
  const above = interval(0.1, 0.5)

  it('names the intervals that contain zero, bounds included, and ignores max drawdown', () => {
    expect(zeroSentence(boot(across, across))).toBe('Here the Sharpe and CAGR intervals contain zero.')
    expect(zeroSentence(boot(above, interval(0, 0.2)))).toBe('Here the CAGR interval contains zero.')
    expect(zeroSentence(boot(above, above))).toBe('Here neither the Sharpe nor the CAGR interval contains zero.')
  })

  it('ignores a missing interval', () => {
    const none = interval(null, null)
    expect(zeroSentence(boot(above, none))).toBe('Here the Sharpe interval does not contain zero.')
    expect(zeroSentence(boot(none, none))).toBe('')
  })
})

describe('startRangeSentence', () => {
  it('gives the lowest and highest Sharpe with their start', () => {
    expect(startRangeSentence([start(0, 0.6), start(5, null), start(20, 0.41)])).toBe(
      'Sharpe ranges from 0.41 (start 2016-01-24, 20 sessions later) to 0.60 (start 2016-01-04, the original start).',
    )
  })

  it('handles equal values, one value and none', () => {
    expect(startRangeSentence([start(0, 0.411), start(5, 0.409)])).toBe('Sharpe is 0.41 for all 2 start dates with a figure.')
    expect(startRangeSentence([start(0, 0.5), start(5, null)])).toBe(
      'Only one start date gave a Sharpe: 0.50 (start 2016-01-04, the original start).',
    )
    expect(startRangeSentence([start(0, null)])).toBe('No start date gave a Sharpe.')
  })
})

describe('sensitivityOption', () => {
  it('draws the Sharpes and keeps a gap for a missing one', () => {
    const theme = { dark: false, colorBlind: false, text: '#000', muted: '#666', grid: '#ccc', up: '#0a0', down: '#a00', series: ['#00f'], benchmark: '#888' }
    expect(sensitivityOption(theme, 'Cost factor', ['0×', '1×'], [0.5, null])).toMatchObject({
      xAxis: { name: 'Cost factor', data: ['0×', '1×'] },
      series: [{ data: [0.5, null], connectNulls: false }],
    })
  })
})

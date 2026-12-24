import { describe, expect, it } from 'vitest'

import { ratioPercent, ratioSentence } from '@/features/walkforward/ratio'

const say = (degradation: number | null, in_sample_mean: number | null = 1, out_of_sample: number | null = 0.45) =>
  ratioSentence({ degradation, in_sample_mean, out_of_sample }, 'sharpe')

describe('ratioSentence', () => {
  it('says what share was kept', () => {
    expect(say(0.45)).toBe('Out of sample, the strategy kept 45 % of its in-sample Sharpe.')
    expect(say(1)).toBe('Out of sample, the strategy kept 100 % of its in-sample Sharpe.')
    expect(ratioSentence({ degradation: 0.5, in_sample_mean: 2, out_of_sample: 1 }, 'calmar')).toContain('in-sample Calmar')
  })

  it('does not round to all or to nothing', () => {
    expect(say(0.999)).toBe('Out of sample, the strategy kept more than 99 % of its in-sample Sharpe.')
    expect(say(0.001)).toBe('Out of sample, the strategy kept less than 1 % of its in-sample Sharpe.')
    expect(say(1.001)).toContain('its Sharpe was more than 100 % of')
    expect(ratioPercent(0.999)).toBe('>99 %')
    expect(ratioPercent(0.001)).toBe('<1 %')
  })

  it('handles better, nothing and negative', () => {
    expect(say(1.3)).toBe('The strategy did better out of sample than in sample: its Sharpe was 130 % of the in-sample Sharpe.')
    expect(say(0, 1, 0)).toBe('Out of sample, the strategy kept nothing of its in-sample Sharpe.')
    expect(say(-0.2, 1, -0.2)).toBe('The in-sample Sharpe did not survive: out of sample the Sharpe was negative (-0.20).')
    expect(say(-0.001, 1, -0.001)).toContain('negative (just below 0)')
  })

  it('names why there is no ratio', () => {
    expect(say(null, null, 0.5)).toBe('There is no degradation ratio: no window had a Sharpe in sample.')
    expect(say(null, -0.1, 0.5)).toBe(
      'There is no degradation ratio: the average in-sample Sharpe is not positive (-0.10), so there was nothing to keep.',
    )
    expect(say(null, 0, 0.5)).toContain('not positive (0.00)')
    expect(say(null, 1, null)).toBe('There is no degradation ratio: the stitched out-of-sample curve has no Sharpe.')
  })
})

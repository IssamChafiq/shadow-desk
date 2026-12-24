import { describe, expect, it } from 'vitest'

import { intervalScale } from '@/features/robustness/intervalScale'

describe('intervalScale', () => {
  it('places the ends, the estimate and zero in a padded range', () => {
    const scale = intervalScale(-1, 3, 1)!
    expect(scale.low).toBeCloseTo(0.4 / 4.8)
    expect(scale.high).toBeCloseTo(4.4 / 4.8)
    expect(scale.estimate).toBeCloseTo(0.5)
    expect(scale.zero).toBeCloseTo(1.4 / 4.8)
  })

  it('leaves zero out when it is outside the drawn range', () => {
    expect(intervalScale(0.5, 1, 0.7)!.zero).toBeNull()
    expect(intervalScale(-0.3, -0.1, -0.2)!.zero).toBeNull()
  })

  it('is safe with equal ends and with missing values', () => {
    expect(intervalScale(2, 2, 2)).toEqual({ low: 0.5, high: 0.5, estimate: 0.5, zero: null })
    expect(intervalScale(0, 0, 0)).toEqual({ low: 0.5, high: 0.5, estimate: 0.5, zero: 0.5 })
    expect(intervalScale(null, null, 1)).toMatchObject({ low: null, high: null, estimate: 0.5 })
    expect(intervalScale(null, null, null)).toBeNull()
  })
})

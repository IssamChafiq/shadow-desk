import { describe, expect, it } from 'vitest'

import type { SymbolChart } from '@/api/generated/model'
import { monthlyCells } from '@/components/charts/options'
import { buildPriceData } from '@/components/charts/priceData'
import { bestIndexes, formatMetric } from '@/features/runs/metricFormat'

describe('bestIndexes', () => {
  it('picks the best value by direction', () => {
    expect(bestIndexes([0.5, 1.2, 0.9], 'higher')).toEqual([1])
    expect(bestIndexes([0.2, 0.1, 0.3], 'lower')).toEqual([1])
    // Drawdowns are negative: closer to zero is better ("higher").
    expect(bestIndexes([-0.3, -0.1], 'higher')).toEqual([1])
  })

  it('marks ties, ignores missing values and neutral metrics', () => {
    expect(bestIndexes([1, 1, 0.5], 'higher')).toEqual([0, 1])
    expect(bestIndexes([null, 0.4, undefined, 0.2], 'higher')).toEqual([1])
    expect(bestIndexes([0.4, null], 'higher')).toEqual([])
    expect(bestIndexes([0.4, 0.4], 'higher')).toEqual([])
    expect(bestIndexes([1, 2], 'neutral')).toEqual([])
  })
})

describe('formatMetric', () => {
  it('shows units', () => {
    expect(formatMetric('cagr', 0.0552)).toBe('+5.52 %')
    expect(formatMetric('max_drawdown', -0.258)).toBe('-25.80 %')
    expect(formatMetric('sharpe', 0.531)).toBe('0.53')
    expect(formatMetric('turnover', 2)).toBe('2.00× / y')
    expect(formatMetric('sharpe', null)).toBe('—')
  })
})

describe('monthlyCells', () => {
  it('places months in columns 0-11 and the year in column 12', () => {
    const { years, cells } = monthlyCells(
      [
        { year: 2023, month: 12, value: 0.01 },
        { year: 2024, month: 1, value: -0.02 },
      ],
      [
        { year: 2023, value: 0.01 },
        { year: 2024, value: -0.02 },
      ],
    )
    expect(years).toEqual(['2023', '2024'])
    expect(cells).toEqual([
      [11, 0, 0.01],
      [0, 1, -0.02],
      [12, 0, 0.01],
      [12, 1, -0.02],
    ])
  })
})

describe('buildPriceData', () => {
  const chart: SymbolChart = {
    symbol: 'FAKEA',
    price_basis: 'adjusted',
    data_changed: false,
    candles: [
      { session: '2024-01-02', open: 10, high: 11, low: 9, close: 10.5, volume: 100 },
      { session: '2024-01-03', open: null, high: null, low: null, close: null, volume: null },
      { session: '2024-01-04', open: 10.5, high: 12, low: 10, close: 11, volume: 200 },
    ],
    trades: [
      { session: '2024-01-04', side: 'sell', quantity: 5, fill_price: 10.4, reason: 'exit' },
      { session: '2024-01-02', side: 'buy', quantity: 5, fill_price: 10.1, reason: 'entry' },
    ],
    indicators: [{ name: 'sma_fast', pane: 'price', values: [null, 10.2, 10.6] }],
    weights: [1, 1, 0],
  }
  const data = buildPriceData(chart, { up: 'green', down: 'red', grid: 'grey' })

  it('keeps gaps as whitespace and sorts markers by time', () => {
    expect(data.candles[1]).toEqual({ time: '2024-01-03' })
    expect(data.volume).toHaveLength(2)
    expect(data.markers.map((m) => [m.time, m.shape, m.color])).toEqual([
      ['2024-01-02', 'arrowUp', 'green'],
      ['2024-01-04', 'arrowDown', 'red'],
    ])
    expect(data.lines[0]!.points).toEqual([{ time: '2024-01-02' }, { time: '2024-01-03', value: 10.2 }, { time: '2024-01-04', value: 10.6 }])
  })
})

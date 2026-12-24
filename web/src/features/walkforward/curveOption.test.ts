import { describe, expect, it } from 'vitest'

import type { WalkForwardWindow } from '@/api/generated/model'
import type { ChartTheme } from '@/components/charts/chartTheme'
import { walkForwardCurveOption } from '@/features/walkforward/curveOption'

const theme: ChartTheme = { dark: false, colorBlind: false, text: '#000', muted: '#666', grid: '#ddd', up: '#0a0', down: '#a00', series: ['#00f'], benchmark: '#777' }
const window = (index: number, start: string): WalkForwardWindow => ({
  index,
  in_sample_start: '2015-01-02',
  in_sample_end: '2017-12-29',
  out_of_sample_start: start,
  out_of_sample_end: '2020-12-31',
  chosen: null,
  in_sample: null,
  out_of_sample: null,
  out_of_sample_return: null,
})

describe('walkForwardCurveOption', () => {
  it('draws the equity with a labelled line at each window start that is a session', () => {
    const sessions = ['2018-01-02', '2018-01-03', '2019-01-02']
    const option = walkForwardCurveOption(theme, sessions, [100, 101, 102], [window(0, '2018-01-02'), window(1, '2019-01-02'), window(2, '2020-01-02')])
    const [series] = option.series as { data: number[]; markLine: { data: unknown[] } }[]
    expect(series!.data).toEqual([100, 101, 102])
    expect(series!.markLine.data).toEqual([
      { name: 'W1', xAxis: '2018-01-02' },
      { name: 'W2', xAxis: '2019-01-02' },
    ])
    expect(option.xAxis).toMatchObject({ type: 'category', data: sessions })
  })
})

import { describe, expect, it } from 'vitest'

import type { SweepPoint } from '@/api/generated/model'
import { buildGrid, type Grid, plateauCells } from '@/features/sweeps/plateau'

const grid = (cells: (number | null)[][]): Grid => ({
  x: { path: 'x', values: cells[0]!.map((_, i) => i) },
  y: cells.length > 1 ? { path: 'y', values: cells.map((_, i) => i) } : null,
  cells,
})
const found = (cells: (number | null)[][]) => plateauCells(grid(cells)).map((c) => `${c.row},${c.column}`)

describe('plateauCells', () => {
  it('rejects a single peak', () => {
    expect(found([[0.1, 0.2, 0.1], [0.3, 2, 0.25], [0.1, 0.2, 0.1]])).toEqual([])
  })

  it('finds a flat top, exactly 70 % included', () => {
    // The 1s beside the 0.7s are backed by them; the low row breaks the row next to it.
    expect(found([[1, 1, 0.7], [1, 1, 0.7], [0.7, 0.7, 0.2]])).toEqual(['0,0', '0,1', '1,0'])
  })

  it('needs values above 0', () => {
    expect(found([[-1, -1], [-1, -1]])).toEqual([])
    expect(found([[0, 0]])).toEqual([])
  })

  it('judges corners and edges by the neighbours inside the grid', () => {
    expect(found([[1, 0.9, 0.1], [0.9, 0.9, 0.1], [0.1, 0.1, 0.1]])).toEqual(['0,0'])
    expect(found([[1, 1, 1], [0.8, 0.8, 0.8], [0, 0, 0]])).toEqual(['0,0', '0,1', '0,2'])
  })

  it('takes missing neighbours as no evidence, and asks for half of them', () => {
    expect(found([[1, 1], [null, null]])).toEqual([])
    expect(found([[1, 0.9], [null, 0.1]])).toEqual([])
    expect(found([[1, 0.9], [null, null]])).toEqual([])
    expect(found([[1, 0.9], [0.9, null]])).toEqual(['0,0'])
    expect(found([[1]])).toEqual([])
  })

  it('works along one axis with two neighbours', () => {
    expect(found([[0.2, 1, 1.1, 1, 0.2, 0.1]])).toEqual(['0,2'])
    expect(found([[1, null, 1]])).toEqual([])
  })
})

const point = (a: number, b: number, c: number, sharpe: number | null, error: string | null = null): SweepPoint => ({
  index: 0,
  values: { a, b, c },
  config_hash: 'h',
  sharpe,
  cagr: null,
  calmar: null,
  max_drawdown: null,
  volatility: null,
  turnover: null,
  psr: null,
  trades: 0,
  error,
})

describe('buildGrid', () => {
  it('sorts numeric values and takes the median over the other axis', () => {
    const axes = [
      { path: 'a', values: [20, 5] },
      { path: 'b', values: [2, 1] },
      { path: 'c', values: [1, 2, 3, 4] },
    ]
    const points = [point(5, 1, 1, 1), point(5, 1, 2, 3), point(5, 1, 3, 10), point(5, 1, 4, null), point(20, 2, 1, 1), point(20, 2, 2, 2), point(20, 1, 1, 9, 'refused')]
    const result = buildGrid(points, axes, 'a', 'b', 'sharpe')
    expect(result.x.values).toEqual([5, 20])
    expect(result.y!.values).toEqual([1, 2])
    expect(result.cells).toEqual([[3, null], [null, 1.5]])
    expect(buildGrid(points, axes, 'a', null, 'sharpe').cells).toEqual([[3, 1.5]])
  })

  it('keeps the listed order of other values', () => {
    expect(buildGrid([], [{ path: 'm', values: ['z', 'a'] }], 'm', null, 'sharpe').x.values).toEqual(['z', 'a'])
  })
})

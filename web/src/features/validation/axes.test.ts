import { describe, expect, it } from 'vitest'

import type { OverlayOut, ProblemDetail, RunConfig, StrategyOut } from '@/api/generated/model'
import {
  type AxisDraft,
  type AxisOption,
  axisLabel,
  axisOptions,
  draftValues,
  emptyDraft,
  gridSize,
  pointCount,
  splitAxisErrors,
} from '@/features/validation/axes'

const schema = (properties: object) => ({ type: 'object', properties })
const STRATEGIES = [
  {
    id: 'sma_cross',
    name: 'SMA cross',
    params_schema: schema({
      fast: { type: 'integer', title: 'Fast', default: 50, minimum: 2, maximum: 250 },
      slow: { type: 'integer', title: 'Slow', default: 200 },
      weird: { type: 'object', title: 'Weird' },
    }),
  },
] as unknown as StrategyOut[]
const OVERLAYS = [
  { id: 'vol_target', name: 'Volatility target', params_schema: schema({ target_vol: { type: 'number', title: 'Target vol', default: 0.1 } }) },
] as unknown as OverlayOut[]

const config = (extra: Partial<RunConfig> = {}): RunConfig => ({ strategy: 'sma_cross', start: '2015-01-01', end: '2024-12-31', ...extra })

const option = (kind: AxisOption['spec']['kind'], extra: Partial<AxisOption['spec']> = {}): AxisOption => ({
  path: 'params.x',
  label: 'X',
  group: 'G',
  current: null,
  spec: { name: 'x', label: 'X', kind, options: [], nullable: false, ...extra },
})
const list = (text: string): AxisDraft => ({ ...emptyDraft(), list: text })
const range = (from: string, to: string, step: string): AxisDraft => ({ ...emptyDraft(), mode: 'range', from, to, step })

describe('axisOptions', () => {
  it('offers a single strategy, skipping unsupported fields', () => {
    const options = axisOptions(config({ params: { fast: 10 } }), STRATEGIES, OVERLAYS)
    expect(options.map((o) => [o.path, o.label, o.current])).toEqual([
      ['params.fast', 'Fast', 10],
      ['params.slow', 'Slow', 200],
    ])
  })

  it('offers sleeves and overlays of a stack, not the run parameters', () => {
    const stack = config({
      strategy: 'stack',
      sleeves: [{ strategy: 'sma_cross' }, { strategy: 'sma_cross', params: { fast: 5 } }],
      overlays: [{ id: 'vol_target', params: { target_vol: 0.2 } }],
    })
    const options = axisOptions(stack, STRATEGIES, OVERLAYS)
    expect(options.map((o) => o.path)).toEqual([
      'sleeves.0.params.fast',
      'sleeves.0.params.slow',
      'sleeves.1.params.fast',
      'sleeves.1.params.slow',
      'overlays.0.params.target_vol',
    ])
    expect(new Set(options.map((o) => o.label)).size).toBe(5)
    expect(options[2]).toMatchObject({ label: 'Fast (sleeve 2, SMA cross)', group: 'Sleeve 2: SMA cross', current: 5 })
    expect(options[4]).toMatchObject({ label: 'Target vol (Volatility target)', current: 0.2 })
    expect(axisLabel('overlays.0.params.target_vol', options)).toBe('Target vol (Volatility target)')
    expect(axisLabel('params.gone', options)).toBe('params.gone')
  })

  it('offers overlays of a single strategy', () => {
    const options = axisOptions(config({ overlays: [{ id: 'vol_target' }] }), STRATEGIES, OVERLAYS)
    expect(options.map((o) => o.path)).toEqual(['params.fast', 'params.slow', 'overlays.0.params.target_vol'])
  })
})

describe('draftValues', () => {
  const int = option('integer', { minimum: 2, maximum: 250 })

  it('reads a list and a range', () => {
    expect(draftValues(list('5, 10,20,'), int)).toEqual({ values: [5, 10, 20], error: null })
    expect(draftValues(range('5', '20', '5'), int).values).toEqual([5, 10, 15, 20])
  })

  it('has no float noise', () => {
    expect(draftValues(range('0.1', '0.5', '0.1'), option('number')).values).toEqual([0.1, 0.2, 0.3, 0.4, 0.5])
    expect(draftValues(range('-0.3', '0.1', '0.1'), option('number')).values).toEqual([-0.3, -0.2, -0.1, 0, 0.1])
  })

  it.each([
    [list('1'), /at least 2/],
    [list('300'), /at most 250/],
    [list('2.5'), /whole number/],
    [list('abc'), /A value/],
    [list(''), /at least one/],
    [list('5,5.0'), /listed twice/],
    [list(Array.from({ length: 51 }, (_, i) => i + 2).join(',')), /At most 50/],
    [range('2', '1000000000000', '1'), /At most 50/],
    [range('2', '10', '0'), /step must be above 0/],
    [range('10', '2', '1'), /below/],
    [range('', '2', '1'), /Enter numbers/],
    [range('2', '252', '50'), /at most 250/i],
  ])('refuses %o', (draft, message) => {
    const result = draftValues(draft, int)
    expect(result.values).toEqual([])
    expect(result.error).toMatch(message)
  })

  it('reads booleans and enums, and refuses a range for them', () => {
    expect(draftValues(list('true,false'), option('boolean')).values).toEqual([true, false])
    const choice = option('enum', { options: ['a', 'b'] })
    expect(draftValues(list('b,a'), choice).values).toEqual(['b', 'a'])
    expect(draftValues(list('c'), choice).error).not.toBeNull()
    expect(draftValues(range('1', '2', '1'), choice).error).toMatch(/numeric/)
  })
})

describe('point counts', () => {
  const axes = [
    { path: 'a', values: [1, 2, 3] },
    { path: 'b', values: [1, 2, 3, 4] },
  ]

  it('multiplies the grid and caps a random draw', () => {
    expect(gridSize(axes)).toBe(12)
    expect(gridSize([])).toBe(0)
    expect(pointCount(axes, 'grid', 5)).toBe(12)
    expect(pointCount(axes, 'random', 5)).toBe(5)
    expect(pointCount(axes, 'random', 100)).toBe(12)
  })
})

describe('splitAxisErrors', () => {
  const problem = (...locs: (string | number)[][]): ProblemDetail => ({
    title: 'Invalid',
    status: 422,
    errors: locs.map((loc, i) => ({ loc, msg: `Value error, m${i}`, type: 'x' })),
  })

  it('maps both loc shapes and loses no message', () => {
    const split = splitAxisErrors(
      problem(['body', 'axes.0'], ['body', 'axes', 0, 'values'], ['body', 'axes', 1, 'path'], ['body', 'axes'], ['body', 'end'], ['body', 'start'], ['body', 'run_id']),
    )
    expect(split).toEqual({ axes: { 0: 'm0; m1', 1: 'm2' }, fields: { end: 'm4', start: 'm5' }, form: ['axes: m3', 'run_id: m6'] })
  })

  it('takes more named fields, and falls back to the detail', () => {
    expect(splitAxisErrors(problem(['body', 'max_points']), (p) => p === 'max_points').fields).toEqual({ max_points: 'm0' })
    expect(splitAxisErrors({ title: 'T', status: 409, detail: 'Busy' }).form).toEqual(['Busy'])
  })
})

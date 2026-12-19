import { describe, expect, it } from 'vitest'

import { mapProblem } from '@/lib/schemaForm/problems'
import { boundsText, defaultValues, fieldSpecs, zodFor } from '@/lib/schemaForm/schema'

// Shapes as Pydantic v2 emits them (copied from the API's schemas).
const SMA = {
  additionalProperties: false,
  properties: {
    fast: { default: 50, description: 'Fast moving-average length (sessions)', maximum: 250, minimum: 2, title: 'Fast', type: 'integer' },
    slow: { default: 200, description: 'Slow moving-average length (sessions)', maximum: 500, minimum: 3, title: 'Slow', type: 'integer' },
  },
  title: 'SmaCrossParams',
  type: 'object',
}

const EXECUTION = {
  $defs: { FillTiming: { description: 'When an order is executed.', enum: ['next_open', 'same_close'], title: 'FillTiming', type: 'string' } },
  properties: {
    fill_timing: { $ref: '#/$defs/FillTiming', default: 'next_open', title: 'Fill timing', description: 'Next open is honest.' },
    allow_short: { default: false, title: 'Allow shorting', type: 'boolean' },
    gross_cap: { default: 1.0, exclusiveMinimum: 0, maximum: 1.0, title: 'Gross exposure cap', type: 'number' },
    lookback: { anyOf: [{ type: 'integer', minimum: 1 }, { type: 'null' }], default: null },
    weights: { type: 'array', items: { type: 'number' } },
  },
  type: 'object',
}

describe('fieldSpecs', () => {
  it('reads titles, descriptions, bounds and defaults', () => {
    const [fast] = fieldSpecs(SMA)
    expect(fast).toMatchObject({ name: 'fast', label: 'Fast', kind: 'integer', minimum: 2, maximum: 250, default: 50, nullable: false })
    expect(fast!.description).toMatch(/Fast moving-average/)
    expect(defaultValues(fieldSpecs(SMA))).toEqual({ fast: 50, slow: 200 })
  })

  it('resolves $ref enums, optional fields and unsupported types', () => {
    const specs = Object.fromEntries(fieldSpecs(EXECUTION).map((s) => [s.name, s]))
    expect(specs.fill_timing).toMatchObject({ kind: 'enum', options: ['next_open', 'same_close'], label: 'Fill timing' })
    expect(specs.allow_short!.kind).toBe('boolean')
    expect(specs.gross_cap).toMatchObject({ kind: 'number', exclusiveMinimum: 0, maximum: 1 })
    expect(specs.lookback).toMatchObject({ kind: 'integer', nullable: true, minimum: 1, label: 'Lookback' })
    expect(specs.weights!.kind).toBe('unsupported')
    expect(boundsText(specs.gross_cap!)).toBe('>0 – 1')
    expect(boundsText(specs.lookback!)).toBe('≥ 1')
  })
})

describe('zodFor', () => {
  const sma = zodFor(fieldSpecs(SMA))
  const execution = zodFor(fieldSpecs(EXECUTION))

  it('accepts valid values and enforces bounds and integers', () => {
    expect(sma.safeParse({ fast: 20, slow: 100 }).success).toBe(true)
    const tooSmall = sma.safeParse({ fast: 1, slow: 100 })
    expect(tooSmall.success).toBe(false)
    expect(tooSmall.error?.issues[0]?.message).toBe('Must be at least 2')
    expect(sma.safeParse({ fast: 2.5, slow: 100 }).success).toBe(false)
    expect(sma.safeParse({ fast: Number.NaN, slow: 100 }).success).toBe(false)
  })

  it('reads an empty optional number as null and checks enums', () => {
    const parsed = execution.safeParse({ fill_timing: 'next_open', allow_short: false, gross_cap: 0.5, lookback: Number.NaN, weights: [1] })
    expect(parsed.success).toBe(true)
    expect(parsed.data?.lookback).toBeNull()
    expect(execution.safeParse({ fill_timing: 'tomorrow', allow_short: false, gross_cap: 0.5, lookback: null }).success).toBe(false)
    expect(execution.safeParse({ fill_timing: 'next_open', allow_short: false, gross_cap: 0, lookback: null }).success).toBe(false)
  })
})

describe('mapProblem', () => {
  it('maps field errors onto form paths and keeps the rest', () => {
    const known = new Set(['params.fast', 'execution.gross_cap', 'start'])
    const mapped = mapProblem(
      {
        type: 'about:blank',
        title: 'Validation failed',
        status: 422,
        errors: [
          { loc: ['body', 'params', 'fast'], msg: 'Input should be less than or equal to 250', type: 'x' },
          { loc: ['body', 'execution', 'gross_cap'], msg: 'Value error, too big', type: 'x' },
          { loc: ['body', 'params'], msg: 'slow must exceed fast', type: 'x' },
          { loc: ['body'], msg: 'Value error, end must be after start', type: 'x' },
        ],
      },
      (p) => known.has(p),
    )
    expect(mapped.fields).toEqual({ 'params.fast': 'Input should be less than or equal to 250', 'execution.gross_cap': 'too big' })
    expect(mapped.form).toEqual(['params: slow must exceed fast', 'end must be after start'])
  })

  it('falls back to the problem detail', () => {
    expect(mapProblem({ type: 'about:blank', title: 'Conflict', status: 409, detail: 'busy' }, () => true).form).toEqual(['busy'])
  })
})

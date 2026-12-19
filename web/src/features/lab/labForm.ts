/**
 * The Lab's backtest form: values, validation and the request it submits.
 *
 * Strategy parameters and execution fields come from JSON Schemas served by
 * the API (see ``lib/schemaForm``); everything else is fixed here. The API is
 * the final judge: its 422 errors are mapped back onto these fields.
 */
import { z } from 'zod'

import type { RunConfig, RunRequest } from '@/api/generated/model'
import { parseSymbols } from '@/lib/format'
import { type FieldSpec, zodFor } from '@/lib/schemaForm/schema'

export type PriceBasis = 'adjusted' | 'raw_with_actions'

export interface LabValues {
  strategy: string
  params: Record<string, unknown>
  target: 'universe' | 'symbols'
  universe: string
  /** Pinned universe version (a cloned run keeps its own); null = latest. */
  universe_version: number | null
  /** Free text when ``target`` is ``symbols`` ("SPY, TLT"). */
  symbols: string
  start: string
  end: string
  initial_capital: number
  /** Empty string = no benchmark. */
  benchmark: string
  price_basis: PriceBasis
  execution: Record<string, unknown>
  seed: number
  acknowledged_quality_errors: string[]
}

/** Paths of the inputs outside the generated sections (for error mapping). */
export const TOP_LEVEL_FIELDS = new Set(['strategy', 'universe', 'symbols', 'start', 'end', 'initial_capital', 'benchmark', 'price_basis', 'seed'])

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/

export function labSchema(paramSpecs: FieldSpec[], executionSpecs: FieldSpec[]) {
  return z
    .object({
      strategy: z.string().min(1, { error: 'Pick a strategy' }),
      params: zodFor(paramSpecs),
      target: z.enum(['universe', 'symbols']),
      universe: z.string(),
      universe_version: z.number().int().nullable(),
      symbols: z.string(),
      start: z.string().regex(ISO_DATE, { error: 'Pick a start date' }),
      end: z.string().regex(ISO_DATE, { error: 'Pick an end date' }),
      initial_capital: z.number({ error: 'Enter an amount' }).gt(0, { error: 'Must be above 0' }),
      benchmark: z.string(),
      price_basis: z.enum(['adjusted', 'raw_with_actions']),
      execution: zodFor(executionSpecs),
      seed: z.number({ error: 'Enter a whole number' }).int({ error: 'Enter a whole number' }).min(0, { error: 'Must be at least 0' }),
      acknowledged_quality_errors: z.array(z.string()),
    })
    .superRefine((v, ctx) => {
      if (ISO_DATE.test(v.start) && ISO_DATE.test(v.end) && v.end <= v.start) {
        ctx.addIssue({ code: 'custom', path: ['end'], message: 'End must be after start' })
      }
      if (v.target === 'universe' && !v.universe) ctx.addIssue({ code: 'custom', path: ['universe'], message: 'Pick a universe' })
      if (v.target === 'symbols' && parseSymbols(v.symbols).length === 0) {
        ctx.addIssue({ code: 'custom', path: ['symbols'], message: 'Enter at least one symbol' })
      }
    })
}

/** The API request for these values (only the chosen universe or symbol list is sent). */
export function toRunRequest(v: LabValues): RunRequest {
  return {
    strategy: v.strategy,
    params: v.params,
    universe: v.target === 'universe' ? v.universe : null,
    universe_version: v.target === 'universe' ? v.universe_version : null,
    symbols: v.target === 'symbols' ? parseSymbols(v.symbols) : null,
    start: v.start,
    end: v.end,
    initial_capital: v.initial_capital,
    price_basis: v.price_basis,
    execution: v.execution as RunRequest['execution'],
    benchmark: v.benchmark.trim() ? v.benchmark.trim().toUpperCase() : null,
    seed: v.seed,
    acknowledged_quality_errors: v.acknowledged_quality_errors,
  }
}

/** Form values that reproduce a stored run's config (Clone to Lab). */
export function fromRunConfig(config: RunConfig): LabValues {
  return {
    strategy: config.strategy,
    params: { ...config.params },
    target: config.universe ? 'universe' : 'symbols',
    universe: config.universe ?? '',
    universe_version: config.universe_version ?? null,
    symbols: (config.symbols ?? []).join(', '),
    start: config.start,
    end: config.end,
    initial_capital: config.initial_capital ?? 100_000,
    benchmark: config.benchmark ?? '',
    price_basis: (config.price_basis ?? 'adjusted') as PriceBasis,
    execution: { ...(config.execution ?? {}) },
    seed: config.seed ?? 0,
    acknowledged_quality_errors: [...(config.acknowledged_quality_errors ?? [])],
  }
}

export type Preset = '5y' | '10y' | 'max' | 'ytd'

function shiftYears(iso: string, years: number): string {
  const [y, m, d] = iso.split('-').map(Number) as [number, number, number]
  const date = new Date(Date.UTC(y - years, m - 1, d))
  return date.toISOString().slice(0, 10)
}

/**
 * Start and end of a date preset. ``latest`` is the last stored session (the
 * end of every preset); ``earliest`` the first date any symbol has data.
 */
export function presetRange(preset: Preset, latest: string, earliest: string | null): { start: string; end: string } {
  switch (preset) {
    case '5y':
      return { start: shiftYears(latest, 5), end: latest }
    case '10y':
      return { start: shiftYears(latest, 10), end: latest }
    case 'ytd':
      return { start: `${latest.slice(0, 4)}-01-01`, end: latest }
    case 'max':
      return { start: earliest ?? shiftYears(latest, 20), end: latest }
  }
}

/**
 * Research family of the run, exactly as the API computes it:
 * ``strategy:universe``, or ``strategy:custom-<hash>`` for a symbol list.
 */
export async function researchFamily(strategy: string, target: 'universe' | 'symbols', universe: string, symbols: string): Promise<string | null> {
  if (!strategy) return null
  if (target === 'universe') return universe ? `${strategy}:${universe}` : null
  const list = parseSymbols(symbols).sort()
  if (list.length === 0 || !globalThis.crypto?.subtle) return null
  const digest = await globalThis.crypto.subtle.digest('SHA-256', new TextEncoder().encode(list.join(',')))
  const hex = [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('')
  return `${strategy}:custom-${hex.slice(0, 8)}`
}

export const DRAFT_KEY = 'shadowdesk.lab.draft'
export const JOB_KEY = 'shadowdesk.lab.job'

export function loadDraft(): LabValues | null {
  try {
    const raw = sessionStorage.getItem(DRAFT_KEY)
    return raw ? (JSON.parse(raw) as LabValues) : null
  } catch {
    return null
  }
}

export function saveDraft(values: LabValues): void {
  try {
    sessionStorage.setItem(DRAFT_KEY, JSON.stringify(values))
  } catch {
    // Storage full or unavailable: the draft is a convenience, nothing is lost but it.
  }
}

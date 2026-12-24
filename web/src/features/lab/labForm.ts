/**
 * The Lab's backtest form: values, validation and the request it submits.
 *
 * Strategy parameters and execution fields come from JSON Schemas served by
 * the API (see ``lib/schemaForm``); everything else is fixed here. The API is
 * the final judge: its 422 errors are mapped back onto these fields.
 */
import { z } from 'zod'

import { RunRequestEngine as ENGINES } from '@/api/generated/model'
import type { OverlaySpec, PresetOut, RunConfig, RunRequest, RunRequestEngine, SleeveSpec, VaultOut } from '@/api/generated/model'
import { parseSymbols } from '@/lib/format'
import { type FieldSpec, zodFor } from '@/lib/schemaForm/schema'

export type PriceBasis = 'adjusted' | 'raw_with_actions'

/** ``strategy`` of a composite run: its strategies are in ``sleeves``. */
export const STACK = 'stack'

/** One strategy of a composite run, on its own universe or symbol list. */
export interface SleeveValues {
  strategy: string
  params: Record<string, unknown>
  target: 'universe' | 'symbols'
  universe: string
  universe_version: number | null
  symbols: string
}

/** One overlay, applied in list order. */
export interface OverlayValues {
  id: string
  params: Record<string, unknown>
}

export interface LabValues {
  /** A single strategy, or a stack of sleeves combined by overlays. */
  mode: 'single' | 'stack'
  sleeves: SleeveValues[]
  overlays: OverlayValues[]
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
  engine: RunRequestEngine
  execution: Record<string, unknown>
  seed: number
  acknowledged_quality_errors: string[]
}

/** Paths of the inputs outside the generated sections (for error mapping). */
export const TOP_LEVEL_FIELDS = new Set(['strategy', 'universe', 'symbols', 'start', 'end', 'initial_capital', 'benchmark', 'price_basis', 'engine', 'seed'])

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/

export function labSchema(paramSpecs: FieldSpec[], executionSpecs: FieldSpec[]) {
  return z
    .object({
      mode: z.enum(['single', 'stack']),
      sleeves: z.array(
        z.object({
          strategy: z.string().min(1, { error: 'Pick a strategy' }),
          params: z.record(z.string(), z.unknown()),
          target: z.enum(['universe', 'symbols']),
          universe: z.string(),
          universe_version: z.number().int().nullable(),
          symbols: z.string(),
        }),
      ),
      overlays: z.array(z.object({ id: z.string().min(1), params: z.record(z.string(), z.unknown()) })),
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
      engine: z.enum(ENGINES),
      execution: zodFor(executionSpecs),
      seed: z.number({ error: 'Enter a whole number' }).int({ error: 'Enter a whole number' }).min(0, { error: 'Must be at least 0' }),
      acknowledged_quality_errors: z.array(z.string()),
    })
    .superRefine((v, ctx) => {
      if (ISO_DATE.test(v.start) && ISO_DATE.test(v.end) && v.end <= v.start) {
        ctx.addIssue({ code: 'custom', path: ['end'], message: 'End must be after start' })
      }
      if (v.mode === 'stack') {
        if (v.sleeves.length === 0) ctx.addIssue({ code: 'custom', path: ['sleeves'], message: 'Add at least one sleeve' })
        v.sleeves.forEach((s, i) => {
          if (s.target === 'universe' && !s.universe) ctx.addIssue({ code: 'custom', path: ['sleeves', i, 'universe'], message: 'Pick a universe' })
          if (s.target === 'symbols' && parseSymbols(s.symbols).length === 0) {
            ctx.addIssue({ code: 'custom', path: ['sleeves', i, 'symbols'], message: 'Enter at least one symbol' })
          }
        })
        return
      }
      if (v.target === 'universe' && !v.universe) ctx.addIssue({ code: 'custom', path: ['universe'], message: 'Pick a universe' })
      if (v.target === 'symbols' && parseSymbols(v.symbols).length === 0) {
        ctx.addIssue({ code: 'custom', path: ['symbols'], message: 'Enter at least one symbol' })
      }
    })
}

function toSleeveSpec(s: SleeveValues): SleeveSpec {
  return {
    strategy: s.strategy,
    params: s.params,
    universe: s.target === 'universe' ? s.universe : null,
    universe_version: s.target === 'universe' ? s.universe_version : null,
    symbols: s.target === 'symbols' ? parseSymbols(s.symbols) : null,
  }
}

function fromSleeveSpec(s: SleeveSpec): SleeveValues {
  return {
    strategy: s.strategy,
    params: { ...(s.params ?? {}) },
    target: s.universe ? 'universe' : 'symbols',
    universe: s.universe ?? '',
    universe_version: s.universe_version ?? null,
    symbols: (s.symbols ?? []).join(', '),
  }
}

/** A position_caps asset-class map is filled by the API from config; never send a stale copy back. */
function fromOverlaySpec(o: OverlaySpec): OverlayValues {
  const params = { ...(o.params ?? {}) }
  if (o.id === 'position_caps') delete params.asset_classes
  return { id: o.id, params }
}

/** The API request for these values (only the chosen universe or symbol list is sent). */
export function toRunRequest(v: LabValues): RunRequest {
  const stack = v.mode === 'stack'
  return {
    strategy: stack ? STACK : v.strategy,
    params: stack ? {} : v.params,
    universe: !stack && v.target === 'universe' ? v.universe : null,
    universe_version: !stack && v.target === 'universe' ? v.universe_version : null,
    symbols: !stack && v.target === 'symbols' ? parseSymbols(v.symbols) : null,
    sleeves: stack ? v.sleeves.map(toSleeveSpec) : null,
    overlays: v.overlays.map((o) => ({ id: o.id, params: o.params })),
    start: v.start,
    end: v.end,
    initial_capital: v.initial_capital,
    price_basis: v.price_basis,
    engine: v.engine,
    execution: v.execution as RunRequest['execution'],
    benchmark: v.benchmark.trim() ? v.benchmark.trim().toUpperCase() : null,
    seed: v.seed,
    acknowledged_quality_errors: v.acknowledged_quality_errors,
  }
}

/** Form values that reproduce a stored run's config (Clone to Lab). */
export function fromRunConfig(config: RunConfig): LabValues {
  const stack = config.strategy === STACK
  const sleeves = (config.sleeves ?? []).map(fromSleeveSpec)
  return {
    mode: stack ? 'stack' : 'single',
    sleeves,
    overlays: (config.overlays ?? []).map(fromOverlaySpec),
    strategy: stack ? (sleeves[0]?.strategy ?? 'sma_cross') : config.strategy,
    params: stack ? { ...(sleeves[0]?.params ?? {}) } : { ...config.params },
    target: config.universe ? 'universe' : 'symbols',
    universe: config.universe ?? '',
    universe_version: config.universe_version ?? null,
    symbols: (config.symbols ?? []).join(', '),
    start: config.start,
    end: config.end,
    initial_capital: config.initial_capital ?? 100_000,
    benchmark: config.benchmark ?? '',
    price_basis: (config.price_basis ?? 'adjusted') as PriceBasis,
    engine: config.engine ?? 'reference',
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

export type VaultPeriod = Pick<VaultOut, 'start' | 'end' | 'locked'>

function addDays(iso: string, days: number): string {
  const [y, m, d] = iso.split('-').map(Number) as [number, number, number]
  return new Date(Date.UTC(y, m - 1, d + days)).toISOString().slice(0, 10)
}

/**
 * Whether a run over ``[start, end]`` would look into the locked hold-out. The
 * server's rule: any shared day, both ends included. Data before ``start`` that
 * only warms up indicators does not count.
 */
export function overlapsVault(vault: VaultPeriod | null | undefined, start: string, end: string): boolean {
  if (!vault?.locked || !ISO_DATE.test(start) || !ISO_DATE.test(end)) return false
  return start <= vault.end && end >= vault.start
}

/** Why the API will refuse such a run, in the words it uses. */
export function vaultProblem(vault: VaultPeriod): string {
  return `${vault.start} to ${vault.end} is the vault, kept untouched for a final test. End the run by ${addDays(vault.start, -1)}, or unlock the vault in Settings.`
}

function rangeEnding(preset: Preset, end: string, earliest: string | null): { start: string; end: string } {
  switch (preset) {
    case '5y':
      return { start: shiftYears(end, 5), end }
    case '10y':
      return { start: shiftYears(end, 10), end }
    case 'ytd':
      return { start: `${end.slice(0, 4)}-01-01`, end }
    case 'max':
      return { start: earliest ?? shiftYears(end, 20), end }
  }
}

/**
 * Start and end of a date preset. ``latest`` is the last stored session (the
 * end of every preset); ``earliest`` the first date any symbol has data.
 *
 * A preset that would reach into a locked vault ends the day before it instead,
 * keeping its length. "Max" takes the part after the vault when that is longer,
 * so that a vault far in the past does not cut off all the data since.
 */
export function presetRange(
  preset: Preset,
  latest: string,
  earliest: string | null,
  vault: VaultPeriod | null = null,
): { start: string; end: string } {
  const plain = rangeEnding(preset, latest, earliest)
  if (!vault || !overlapsVault(vault, plain.start, plain.end)) return plain
  const before = rangeEnding(preset, addDays(vault.start, -1), earliest)
  if (preset === 'max') {
    const after = { start: addDays(vault.end, 1), end: latest }
    const span = (range: { start: string; end: string }) => Date.parse(range.end) - Date.parse(range.start)
    if (span(after) > span(before)) return after
  }
  return before
}

/** The form filled with a preset's sleeves and overlays (other fields kept). */
export function applyRunPreset(values: LabValues, preset: PresetOut): LabValues {
  const stack = preset.strategy === STACK
  return {
    ...values,
    mode: stack ? 'stack' : 'single',
    sleeves: stack ? preset.sleeves.map(fromSleeveSpec) : values.sleeves,
    overlays: preset.overlays.map(fromOverlaySpec),
    strategy: stack ? values.strategy : preset.strategy,
  }
}

/** A stack's family is its sorted set of sleeve strategies ("stack:rsi2_mr+ts_momentum"). */
export function stackFamily(sleeves: Pick<SleeveValues, 'strategy'>[]): string | null {
  const ids = [...new Set(sleeves.map((s) => s.strategy).filter(Boolean))].sort()
  return ids.length ? `${STACK}:${ids.join('+')}` : null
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
    if (!raw) return null
    // Drafts saved before stacks or the engine choice existed lack these fields.
    const draft = JSON.parse(raw) as Partial<LabValues>
    return { mode: 'single', sleeves: [], overlays: [], engine: 'reference', ...draft } as LabValues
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

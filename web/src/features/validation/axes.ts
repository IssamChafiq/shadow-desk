/**
 * Parameter axes of a validation study: which parameters can be varied, the values
 * to try, and how many configurations that makes. Every configuration tried is a
 * trial of its research family, so the count is shown before anything runs. The
 * server stays the authority on what is allowed.
 */
import type { OverlayOut, ParamAxis, ProblemDetail, RunConfig, StrategyOut } from '@/api/generated/model'
import { formatNumber } from '@/lib/format'
import { type FieldSpec, type JsonSchema, fieldSpecs, zodFor } from '@/lib/schemaForm/schema'

export type Scalar = boolean | number | string

/** The most values one axis may hold (the API's limit). */
export const MAX_VALUES = 50

export interface AxisOption {
  path: string
  /** Self-contained: names the sleeve or overlay, so it can head a table column. */
  label: string
  group: string
  spec: FieldSpec
  /** The base run's value, else the schema default. */
  current: Scalar | null
}

export interface AxisDraft {
  id: string
  path: string
  mode: 'list' | 'range'
  list: string
  from: string
  to: string
  step: string
}

const asScalar = (v: unknown): Scalar | null => (typeof v === 'boolean' || typeof v === 'number' || typeof v === 'string' ? v : null)

function partOptions(prefix: string, group: string, suffix: string, schema: unknown, params: Record<string, unknown> | undefined): AxisOption[] {
  return fieldSpecs(schema as JsonSchema)
    .filter((spec) => spec.kind !== 'unsupported')
    .map((spec) => ({
      path: `${prefix}params.${spec.name}`,
      label: suffix ? `${spec.label} (${suffix})` : spec.label,
      group,
      spec,
      current: asScalar(params && spec.name in params ? params[spec.name] : spec.default),
    }))
}

export function axisOptions(config: RunConfig, strategies: StrategyOut[], overlays: OverlayOut[]): AxisOption[] {
  const find = (id: string) => strategies.find((s) => s.id === id)
  const options: AxisOption[] = []
  // A stack's parameters belong to its sleeves: the server refuses the run's own.
  if (config.sleeves?.length) {
    config.sleeves.forEach((sleeve, i) => {
      const s = find(sleeve.strategy)
      if (s) options.push(...partOptions(`sleeves.${i}.`, `Sleeve ${i + 1}: ${s.name}`, `sleeve ${i + 1}, ${s.name}`, s.params_schema, sleeve.params))
    })
  } else {
    const s = find(config.strategy)
    if (s) options.push(...partOptions('', s.name, '', s.params_schema, config.params))
  }
  const used = config.overlays ?? []
  used.forEach((spec, i) => {
    const o = overlays.find((x) => x.id === spec.id)
    if (!o) return
    const name = used.filter((x) => x.id === spec.id).length > 1 ? `overlay ${i + 1}, ${o.name}` : o.name
    options.push(...partOptions(`overlays.${i}.`, `Overlay: ${o.name}`, name, o.params_schema, spec.params))
  })
  return options
}

let drafts = 0

export function emptyDraft(option?: AxisOption): AxisDraft {
  drafts += 1
  return { id: `axis-${drafts}`, path: option?.path ?? '', mode: 'list', list: '', from: '', to: '', step: '' }
}

export const isNumeric = (spec: FieldSpec) => spec.kind === 'integer' || spec.kind === 'number'

/** A parameter value as text: dot decimals, no thousands confusion in lists. */
export function formatAxisValue(value: Scalar | null): string {
  if (value === null) return 'none'
  return typeof value === 'number' ? formatNumber(value, 10) : String(value)
}

/** Digits after the decimal point, also for "1e-7". */
function decimals(n: number): number {
  const [mantissa = '', exponent = '0'] = String(n).split('e')
  return Math.min(100, Math.max(0, (mantissa.split('.')[1]?.length ?? 0) - Number(exponent)))
}

/** Inclusive from/to/step. The size is checked before the values are built. */
function rangeValues(draft: AxisDraft): number[] | string {
  const texts = [draft.from, draft.to, draft.step]
  const [from, to, step] = texts.map(Number) as [number, number, number]
  if (texts.some((t) => !t.trim()) || ![from, to, step].every(Number.isFinite)) return 'Enter numbers for from, to and step'
  if (step <= 0) return 'The step must be above 0'
  if (to < from) return '"To" must not be below "from"'
  // The tolerance keeps "to" when (to - from) / step falls just short of a whole number.
  const count = Math.floor((to - from) / step + 1e-9) + 1
  if (!(count <= MAX_VALUES)) return `At most ${MAX_VALUES} values: use a larger step`
  const places = Math.max(decimals(from), decimals(step))
  return Array.from({ length: count }, (_, i) => Number((from + i * step).toFixed(places)))
}

function parseToken(token: string, spec: FieldSpec): unknown {
  if (isNumeric(spec)) return Number(token)
  if (spec.kind === 'boolean' && (token === 'true' || token === 'false')) return token === 'true'
  return token
}

export function draftValues(draft: AxisDraft, option: AxisOption): { values: Scalar[]; error: string | null } {
  const { spec } = option
  const fail = (error: string) => ({ values: [], error })
  let raw: unknown[]
  if (draft.mode === 'range') {
    if (!isNumeric(spec)) return fail('A range needs a numeric parameter')
    const range = rangeValues(draft)
    if (typeof range === 'string') return fail(range)
    raw = range
  } else {
    const tokens = draft.list.split(',').map((t) => t.trim()).filter(Boolean)
    if (tokens.length > MAX_VALUES) return fail(`At most ${MAX_VALUES} values`)
    raw = tokens.map((t) => parseToken(t, spec))
  }
  if (raw.length === 0) return fail('Enter at least one value')
  const schema = zodFor([spec]).shape[spec.name]!
  const values: Scalar[] = []
  for (const value of raw) {
    const parsed = schema.safeParse(value)
    const scalar = parsed.success ? asScalar(parsed.data) : null
    if (scalar === null || (typeof scalar === 'number' && !Number.isFinite(scalar))) {
      const shown = typeof value === 'number' && Number.isNaN(value) ? 'A value' : String(value)
      return fail(`${shown}: ${parsed.success ? 'Enter a number' : (parsed.error.issues[0]?.message ?? 'Not allowed')}`)
    }
    if (values.includes(scalar)) return fail(`${formatAxisValue(scalar)} is listed twice`)
    values.push(scalar)
  }
  return { values, error: null }
}

/** Configurations in the full grid: the product of the axes' value counts. */
export function gridSize(axes: ParamAxis[]): number {
  return axes.length === 0 ? 0 : axes.reduce((size, axis) => size * axis.values.length, 1)
}

/** Configurations a study will try: the whole grid, or a random draw from it. */
export function pointCount(axes: ParamAxis[], method: 'grid' | 'random', maxPoints: number): number {
  return method === 'grid' ? gridSize(axes) : Math.min(maxPoints, gridSize(axes))
}

export function axisLabel(path: string, options: AxisOption[]): string {
  return options.find((o) => o.path === path)?.label ?? path
}

/**
 * Sorts a 422 onto the study form: axis errors by index, errors of the named inputs
 * (by default the dates; a vault refusal is on "end"), and the rest. Nothing is dropped.
 */
export function splitAxisErrors(
  problem: ProblemDetail,
  isField: (path: string) => boolean = (path) => path === 'start' || path === 'end',
): { axes: Record<number, string>; fields: Record<string, string>; form: string[] } {
  const axes: Record<number, string> = {}
  const fields: Record<string, string> = {}
  const form: string[] = []
  const add = (into: Record<string, string>, key: string | number, message: string) => {
    into[key] = into[key] ? `${into[key]}; ${message}` : message
  }
  for (const error of problem.errors ?? []) {
    const path = error.loc.slice(error.loc[0] === 'body' ? 1 : 0).map(String).join('.')
    const message = error.msg.replace(/^Value error, /, '')
    const axis = /^axes\.(\d+)(\.|$)/.exec(path)
    if (axis) add(axes, Number(axis[1]), message)
    else if (path && isField(path)) add(fields, path, message)
    else form.push(path ? `${path}: ${message}` : message)
  }
  if (!problem.errors?.length) form.push(problem.detail ?? problem.title ?? 'The request failed.')
  return { axes, fields, form }
}

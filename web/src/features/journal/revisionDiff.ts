import type { JournalEntryView } from '@/api/generated/model'

export type Value = string | number | boolean | null

export interface FieldChange {
  /** Path of the field, e.g. "positions · FAKEA · quantity". */
  field: string
  before: Value
  after: Value
}

/** Bars have their own table and the snapshot's content is not exposed. */
const SECTIONS = ['equity', 'metrics', 'positions', 'fills', 'orders'] as const

export const PATH_SEPARATOR = ' · '

function flatten(value: unknown, path: string, out: Map<string, Value>): void {
  if (Array.isArray(value)) {
    // Rows are matched by symbol (and side), not by position, so one new row shifts nothing.
    const seen = new Map<string, number>()
    value.forEach((item: unknown, index) => {
      const row = item as { symbol?: string; side?: string }
      const name = row.symbol ? [row.symbol, row.side].filter(Boolean).join(' ') : String(index + 1)
      const count = (seen.get(name) ?? 0) + 1
      seen.set(name, count)
      flatten(item, `${path}${PATH_SEPARATOR}${count > 1 ? `${name} #${count}` : name}`, out)
    })
  } else if (value !== null && typeof value === 'object') {
    for (const [key, child] of Object.entries(value)) flatten(child, `${path}${PATH_SEPARATOR}${key}`, out)
  } else {
    out.set(path, (value ?? null) as Value)
  }
}

function fields(entry: JournalEntryView): Map<string, Value> {
  const out = new Map<string, Value>()
  for (const section of SECTIONS) flatten(entry[section], section, out)
  out.set('code_version', entry.code_version)
  return out
}

/** Every recorded field that differs between two revisions of one session. A missing field reads as null. */
export function diffRevisions(before: JournalEntryView, after: JournalEntryView): FieldChange[] {
  const old = fields(before)
  const next = fields(after)
  return [...new Set([...old.keys(), ...next.keys()])]
    .map((field) => ({ field, before: old.get(field) ?? null, after: next.get(field) ?? null }))
    .filter((change) => change.before !== change.after)
}

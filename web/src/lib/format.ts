/** Display helpers. Dates from the API are ISO strings; sessions are local exchange dates. */

const dateTime = new Intl.DateTimeFormat(undefined, {
  year: 'numeric',
  month: 'short',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
})
const integer = new Intl.NumberFormat(undefined, { maximumFractionDigits: 0 })

/** Session dates are shown as stored (YYYY-MM-DD): no timezone shift is ever applied. */
export function formatSession(value: string | null | undefined): string {
  return value ?? '—'
}

export function formatDateTime(value: string | null | undefined): string {
  return value ? dateTime.format(new Date(value)) : '—'
}

export function formatInteger(value: number | null | undefined): string {
  return value == null ? '—' : integer.format(value)
}

export function formatYears(value: number | null | undefined): string {
  return value == null || value === 0 ? '—' : `${value.toFixed(1)} y`
}

/** Splits free text ("SPY, QQQ\nTLT") into upper-case tickers, keeping order, without duplicates. */
export function parseSymbols(text: string): string[] {
  const seen = new Set<string>()
  for (const raw of text.split(/[\s,;]+/)) {
    const symbol = raw.trim().toUpperCase()
    if (symbol) seen.add(symbol)
  }
  return [...seen]
}

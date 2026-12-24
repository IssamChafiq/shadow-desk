/** Display helpers. Dates from the API are ISO strings; sessions are local exchange dates. */

const dateTime = new Intl.DateTimeFormat(undefined, {
  year: 'numeric',
  month: 'short',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
})
/**
 * One numeric locale everywhere: figures in tables, strips and chart
 * tooltips must read the same, with a dot as the decimal separator.
 */
export const NUMBER_LOCALE = 'en-US'

const integer = new Intl.NumberFormat(NUMBER_LOCALE, { maximumFractionDigits: 0 })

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

const number2 = new Intl.NumberFormat(NUMBER_LOCALE, { minimumFractionDigits: 2, maximumFractionDigits: 2 })
const money = new Intl.NumberFormat(NUMBER_LOCALE, { minimumFractionDigits: 2, maximumFractionDigits: 2 })

/** A fraction as a percentage: 0.1234 -> "12.34 %". Ratios always show their unit. */
export function formatPercent(value: number | null | undefined, digits = 2): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return `${(value * 100).toFixed(digits)} %`
}

/** Signed percentage for returns: "+3.10 %" / "−2.00 %". */
export function formatSignedPercent(value: number | null | undefined, digits = 2): string {
  if (value == null || !Number.isFinite(value)) return '—'
  const text = `${Math.abs(value * 100).toFixed(digits)} %`
  return value > 0 ? `+${text}` : value < 0 ? `−${text}` : text
}

/** A dimensionless ratio (Sharpe, beta): two decimals, no unit. */
export function formatRatio(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return number2.format(value)
}

/** Money in the account currency, two decimals. */
export function formatMoney(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return money.format(value)
}

/** Signed money for profit and loss: "+125.50" / "−2.00". */
export function formatSignedMoney(value: number | null | undefined): string {
  if (value == null || !Number.isFinite(value)) return '—'
  const text = money.format(Math.abs(value))
  return value > 0 ? `+${text}` : value < 0 ? `−${text}` : text
}

export function formatNumber(value: number | null | undefined, digits = 2): string {
  if (value == null || !Number.isFinite(value)) return '—'
  return value.toLocaleString(NUMBER_LOCALE, { maximumFractionDigits: digits })
}

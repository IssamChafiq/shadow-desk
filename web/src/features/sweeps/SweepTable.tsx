import { ArrowDown, ArrowUp } from 'lucide-react'
import { useState } from 'react'

import type { SweepPoint } from '@/api/generated/model'
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table'
import { asAxisNumber, formatSweepMetric, sweepMetricLabel } from '@/features/sweeps/metrics'
import { formatAxisValue, type Scalar } from '@/features/validation/axes'

const METRICS = ['sharpe', 'dsr', 'cagr', 'max_drawdown', 'calmar', 'turnover', 'trades'] as const

interface Column {
  id: string
  label: string
  value: (point: SweepPoint) => Scalar | null
  show: (value: Scalar | null) => string
}

function compare(a: Scalar, b: Scalar): number {
  const [x, y] = [asAxisNumber(a), asAxisNumber(b)]
  return x !== null && y !== null ? x - y : String(a).localeCompare(String(b))
}

/** The points that ran, one column per parameter and metric; missing values always sort last. */
export function SweepTable({ points, paths, labelOf }: { points: SweepPoint[]; paths: string[]; labelOf: (path: string) => string }) {
  const [sort, setSort] = useState<{ id: string; descending: boolean }>({ id: 'sharpe', descending: true })
  const columns: Column[] = [
    ...paths.map((path) => ({
      id: path,
      label: labelOf(path),
      value: (p: SweepPoint) => (p.values[path] as Scalar | undefined) ?? null,
      show: formatAxisValue,
    })),
    ...METRICS.map((metric) => ({
      id: metric,
      label: sweepMetricLabel(metric),
      value: (p: SweepPoint) => p[metric] ?? null,
      show: (value: Scalar | null) => formatSweepMetric(metric, value as number | null),
    })),
  ]
  const by = columns.find((c) => c.id === sort.id)!
  const rows = points
    .filter((p) => !p.error)
    .sort((a, b) => {
      const [x, y] = [by.value(a), by.value(b)]
      if (x === null || y === null) return Number(x === null) - Number(y === null)
      return sort.descending ? compare(y, x) : compare(x, y)
    })
  const select = (id: string) =>
    // A new column starts with the best (highest) metric, or the lowest parameter value.
    setSort((now) => ({ id, descending: now.id === id ? !now.descending : !paths.includes(id) }))

  return (
    <div className="max-h-96 overflow-auto rounded-md border">
      <Table aria-label="Sweep points">
        <TableHeader>
          <TableRow>
            {columns.map((column) => {
              const active = sort.id === column.id
              const Arrow = sort.descending ? ArrowDown : ArrowUp
              return (
                <TableHead key={column.id} className="text-right" aria-sort={active ? (sort.descending ? 'descending' : 'ascending') : undefined}>
                  <button type="button" className="inline-flex items-center gap-1 rounded-sm focus-visible:ring-[3px] focus-visible:ring-ring/50 focus-visible:outline-none" onClick={() => select(column.id)}>
                    {column.label}
                    {active && <Arrow className="size-3" aria-hidden />}
                  </button>
                </TableHead>
              )
            })}
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((point) => (
            <TableRow key={point.index}>
              {columns.map((column) => (
                <TableCell key={column.id} className="num text-right">
                  {column.show(column.value(point))}
                </TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  )
}

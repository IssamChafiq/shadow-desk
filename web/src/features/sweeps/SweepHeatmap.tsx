import { useId, useState } from 'react'

import type { SweepResult } from '@/api/generated/model'
import { EChart } from '@/components/charts/EChart'
import { useChartTheme } from '@/components/charts/chartTheme'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { sweepLineOption } from '@/features/sweeps/lineOption'
import { formatSweepMetric, HEATMAP_METRICS, type PlateauMetric, sweepMetricLabel } from '@/features/sweeps/metrics'
import { buildGrid, type Cell, type Grid, plateauCells } from '@/features/sweeps/plateau'
import { formatAxisValue } from '@/features/validation/axes'
import { cn } from '@/lib/utils'

interface SweepHeatmapProps {
  result: SweepResult
  /** The readable name of a parameter path. */
  labelOf: (path: string) => string
}

/** One metric over two parameters (or a line over one), with its robust plateaus marked and listed. */
export function SweepHeatmap({ result, labelOf }: SweepHeatmapProps) {
  const paths = result.axes.map((a) => a.path)
  const [picked, setPicked] = useState<{ x: string; y: string }>({ x: paths[0] ?? '', y: paths[1] ?? '' })
  const [metric, setMetric] = useState<PlateauMetric>('sharpe')
  const x = picked.x
  const y = paths.length > 1 ? picked.y : null
  const grid = buildGrid(result.points, result.axes, x, y, metric)
  const plateaus = metric === 'max_drawdown' ? [] : plateauCells(grid)
  const others = paths.filter((p) => p !== x && p !== y)
  const items = paths.map((p) => ({ value: p, text: labelOf(p) }))
  // Picking the other axis's parameter swaps the two.
  const pick = (axis: 'x' | 'y', path: string) =>
    setPicked((now) => (axis === 'x' ? { x: path, y: path === now.y ? now.x : now.y } : { x: path === now.x ? now.y : now.x, y: path }))

  return (
    <section aria-label="Stability" className="grid gap-3">
      <h3 className="text-sm font-medium">Stability across parameters</h3>
      <div className="flex flex-wrap gap-3">
        {y !== null && <Picker label="X axis" value={x} items={items} onChange={(v) => pick('x', v)} />}
        {y !== null && <Picker label="Y axis" value={y} items={items} onChange={(v) => pick('y', v)} />}
        <Picker label="Metric" value={metric} items={HEATMAP_METRICS.map((m) => ({ value: m, text: sweepMetricLabel(m) }))} onChange={(v) => setMetric(v as PlateauMetric)} />
      </div>
      {others.length > 0 && <p className="text-xs text-muted-foreground">Each cell is the median over {others.map(labelOf).join(', ')}.</p>}
      {y === null ? (
        <LineView grid={grid} metric={metric} plateaus={plateaus} name={labelOf(x)} />
      ) : (
        <TableView grid={grid} metric={metric} plateaus={plateaus} xName={labelOf(x)} yName={labelOf(y)} />
      )}
      {metric === 'max_drawdown' ? (
        <p className="text-sm text-muted-foreground">Plateaus are not computed for max drawdown: its values are never positive.</p>
      ) : plateaus.length === 0 ? (
        <p className="text-sm text-muted-foreground">No robust plateau: no configuration is both among the best and backed by neighbours that are nearly as good.</p>
      ) : (
        <div className="text-sm">
          <p>Robust plateau (good, and so are its neighbours) at</p>
          <ul aria-label="Robust plateau cells" className="num list-disc pl-5">
            {plateaus.map(({ row, column, value }) => (
              <li key={`${row}-${column}`}>
                {labelOf(x)} {formatAxisValue(grid.x.values[column]!)}
                {grid.y && `, ${labelOf(grid.y.path)} ${formatAxisValue(grid.y.values[row]!)}`}: {sweepMetricLabel(metric)} {formatSweepMetric(metric, value)}
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}

function Picker({ label, value, items, onChange }: { label: string; value: string; items: { value: string; text: string }[]; onChange: (v: string) => void }) {
  const id = useId()
  return (
    <div className="grid gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger id={id} className="min-w-40">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {items.map((item) => (
            <SelectItem key={item.value} value={item.value}>
              {item.text}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  )
}

interface ViewProps {
  grid: Grid
  metric: PlateauMetric
  plateaus: Cell[]
}

function LineView({ grid, metric, plateaus, name }: ViewProps & { name: string }) {
  const theme = useChartTheme()
  const option = sweepLineOption(theme, name, grid.x.values.map(formatAxisValue), grid.cells[0] ?? [], metric, new Set(plateaus.map((p) => p.column)))
  return <EChart option={option} label={`${sweepMetricLabel(metric)} by ${name}`} />
}

function TableView({ grid, metric, plateaus, xName, yName }: ViewProps & { xName: string; yName: string }) {
  const known = grid.cells.flat().filter((v): v is number => v !== null)
  const low = Math.min(...known)
  const span = Math.max(...known) - low
  // One translucent blue, stronger for better: the text stays readable on light and dark.
  const tint = (value: number) => `rgb(0 114 178 / ${(0.06 + 0.42 * (span > 0 ? (value - low) / span : 0.5)).toFixed(3)})`
  const marked = new Set(plateaus.map((p) => `${p.row}-${p.column}`))
  return (
    <div className="overflow-x-auto">
      <table className="num border-collapse text-xs">
        <caption className="pb-1 text-left text-xs text-muted-foreground">
          {sweepMetricLabel(metric)} by {xName} (columns) and {yName} (rows). ◆ marks a robust plateau.
        </caption>
        <thead>
          <tr>
            <th scope="col" className="border px-2 py-1 text-left font-medium">
              {yName} \ {xName}
            </th>
            {grid.x.values.map((value) => (
              <th key={String(value)} scope="col" className="border px-2 py-1 text-right font-medium">
                {formatAxisValue(value)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {grid.cells.map((cells, row) => (
            <tr key={String(grid.y?.values[row])}>
              <th scope="row" className="border px-2 py-1 text-left font-medium">
                {formatAxisValue(grid.y?.values[row] ?? null)}
              </th>
              {cells.map((value, column) => {
                const plateau = marked.has(`${row}-${column}`)
                return (
                  <td
                    key={String(grid.x.values[column])}
                    className={cn('min-w-20 border px-2 py-1 text-right', plateau && 'font-semibold outline-2 -outline-offset-2 outline-foreground')}
                    style={value === null ? undefined : { backgroundColor: tint(value) }}
                  >
                    {value === null ? (
                      <>
                        <span aria-hidden>—</span>
                        <span className="sr-only">no result</span>
                      </>
                    ) : (
                      <>
                        {plateau && <span aria-hidden>◆ </span>}
                        {formatSweepMetric(metric, value)}
                        {plateau && <span className="sr-only"> (plateau)</span>}
                      </>
                    )}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

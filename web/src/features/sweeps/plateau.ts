/**
 * The grid behind the heatmap of a sweep, and its robust plateaus. A good
 * configuration surrounded by bad ones is luck; a plateau of good ones is more
 * likely a real effect.
 */
import type { ParamAxis, SweepPoint } from '@/api/generated/model'
import { asAxisNumber, type PlateauMetric } from '@/features/sweeps/metrics'
import type { Scalar } from '@/features/validation/axes'

export interface GridAxis {
  path: string
  values: Scalar[]
}

export interface Grid {
  x: GridAxis
  y: GridAxis | null
  /** ``cells[row][column]``: one row per y value, a single row without a y axis. */
  cells: (number | null)[][]
}

export interface Cell {
  row: number
  column: number
  value: number
}

const keyOf = (value: Scalar) => String(asAxisNumber(value) ?? value)

/** Numeric values ascending; anything else stays in the listed order. */
function gridAxis(axes: ParamAxis[], path: string): GridAxis {
  const values = [...(axes.find((a) => a.path === path)?.values ?? [])]
  if (values.every((v) => asAxisNumber(v) !== null)) values.sort((a, b) => Number(a) - Number(b))
  return { path, values }
}

function median(values: number[]): number | null {
  if (values.length === 0) return null
  const sorted = [...values].sort((a, b) => a - b)
  const middle = Math.floor(sorted.length / 2)
  return sorted.length % 2 ? sorted[middle]! : (sorted[middle - 1]! + sorted[middle]!) / 2
}

/** Each cell is the median of the metric over the points at its x (and y) value, whatever the other axes. */
export function buildGrid(points: SweepPoint[], axes: ParamAxis[], xPath: string, yPath: string | null, metric: PlateauMetric): Grid {
  const x = gridAxis(axes, xPath)
  const y = yPath === null ? null : gridAxis(axes, yPath)
  const at = (point: SweepPoint, path: string) => {
    const value = point.values[path]
    return value === undefined ? undefined : keyOf(value as Scalar)
  }
  const rows: (Scalar | null)[] = y ? y.values : [null]
  const cells = rows.map((row) =>
    x.values.map((column) =>
      median(
        points
          .filter((p) => !p.error && at(p, xPath) === keyOf(column) && (y === null || at(p, y.path) === keyOf(row!)))
          .map((p) => p[metric])
          .filter((v): v is number => typeof v === 'number' && Number.isFinite(v)),
      ),
    ),
  )
  return { x, y, cells }
}

/**
 * The robust plateaus of a grid: a cell that is
 *
 * - above 0 and in the top third: at least the ceil(n/3)-th largest of the n cells
 *   that have a value, ties included;
 * - backed by its neighbours, the up to 8 surrounding cells inside the grid (2 on a
 *   one-axis sweep): every neighbour with a value reaches at least 70 % of it.
 *
 * A neighbour without a value (refused or not drawn) is no evidence, so at least half
 * of the in-grid neighbours must have one, and a cell without any is never a plateau.
 */
export function plateauCells({ cells }: Grid): Cell[] {
  const ranked = cells.flat().filter((v): v is number => v !== null).sort((a, b) => b - a)
  const threshold = ranked[Math.ceil(ranked.length / 3) - 1]
  if (threshold === undefined) return []
  const found: Cell[] = []
  cells.forEach((values, row) =>
    values.forEach((value, column) => {
      if (value === null || value <= 0 || value < threshold) return
      const neighbours: (number | null)[] = []
      for (let r = row - 1; r <= row + 1; r += 1) {
        for (let c = column - 1; c <= column + 1; c += 1) {
          const neighbour = cells[r]?.[c]
          if (neighbour !== undefined && (r !== row || c !== column)) neighbours.push(neighbour)
        }
      }
      const known = neighbours.filter((n): n is number => n !== null)
      // The tolerance keeps a neighbour at exactly 70 % despite floating point.
      if (known.length > 0 && known.length * 2 >= neighbours.length && known.every((n) => n >= 0.7 * value - 1e-12)) found.push({ row, column, value })
    }),
  )
  return found
}

import { useMemo } from 'react'

import { useTheme } from '@/lib/theme'

/** Colours a chart needs, resolved to rgb()/rgba() strings that every canvas library understands. */
export interface ChartTheme {
  dark: boolean
  /** Colour-blind-safe P&L palette in use. */
  colorBlind: boolean
  text: string
  muted: string
  grid: string
  up: string
  down: string
  /** Categorical colours for up to 6 series (Okabe–Ito based: colour-blind safe). */
  series: string[]
  benchmark: string
}

const SERIES_DARK = ['#56b4e9', '#e69f00', '#cc79a7', '#009e73', '#f0e442', '#d55e00']
const SERIES_LIGHT = ['#0072b2', '#e69f00', '#cc79a7', '#009e73', '#b8a400', '#d55e00']

let probe: CanvasRenderingContext2D | null | undefined

/**
 * Resolve a CSS colour (including ``var(--x)`` and ``oklch()``) to ``rgb()`` or ``rgba()``.
 *
 * The theme defines colours in oklch, which echarts cannot parse. Painting one
 * pixel on a canvas converts any colour the browser knows into rgb.
 */
export function resolveColor(css: string, fallback: string): string {
  if (typeof document === 'undefined') return fallback
  const holder = document.createElement('span')
  holder.style.color = css
  document.body.appendChild(holder)
  const computed = getComputedStyle(holder).color
  holder.remove()
  if (probe === undefined) {
    try {
      probe = document.createElement('canvas').getContext('2d', { willReadFrequently: true })
    } catch {
      probe = null
    }
  }
  if (!probe || !computed) return fallback
  probe.clearRect(0, 0, 1, 1)
  probe.fillStyle = fallback
  probe.fillStyle = computed
  probe.fillRect(0, 0, 1, 1)
  const [r, g, b, a = 255] = probe.getImageData(0, 0, 1, 1).data
  // Theme borders are translucent (oklch(... / 10%)): keep the alpha, or they turn opaque.
  return a === 255 ? `rgb(${r}, ${g}, ${b})` : `rgba(${r}, ${g}, ${b}, ${(a / 255).toFixed(3)})`
}

export function useChartTheme(): ChartTheme {
  const { theme } = useTheme()
  const palette = typeof document !== 'undefined' ? document.documentElement.dataset.palette : undefined
  return useMemo(() => {
    const dark = theme === 'dark'
    return {
      dark,
      colorBlind: palette === 'cb',
      text: resolveColor('var(--foreground)', dark ? '#e5e5e5' : '#262626'),
      muted: resolveColor('var(--muted-foreground)', dark ? '#a3a3a3' : '#737373'),
      grid: resolveColor('var(--border)', dark ? '#333333' : '#e5e5e5'),
      up: resolveColor('var(--pnl-up)', dark ? '#3fb37f' : '#16a34a'),
      down: resolveColor('var(--pnl-down)', dark ? '#f2685c' : '#dc2626'),
      series: dark ? SERIES_DARK : SERIES_LIGHT,
      benchmark: dark ? '#a3a3a3' : '#737373',
    }
  }, [theme, palette])
}

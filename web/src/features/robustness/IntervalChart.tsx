import { intervalScale } from '@/features/robustness/intervalScale'

const WIDTH = 160
const HEIGHT = 20

interface IntervalChartProps {
  low: number | null
  high: number | null
  estimate: number | null
  /** The numbers in words, for those who cannot see the drawing. */
  label: string
}

/** A line from low to high, a dot at the estimate and a dashed line at zero. */
export function IntervalChart({ low, high, estimate, label }: IntervalChartProps) {
  const scale = intervalScale(low, high, estimate)
  const x = (fraction: number) => fraction * WIDTH
  return (
    <svg role="img" aria-label={label} viewBox={`0 0 ${WIDTH} ${HEIGHT}`} width={WIDTH} height={HEIGHT} className="text-foreground">
      {scale && scale.zero !== null && (
        <line x1={x(scale.zero)} x2={x(scale.zero)} y1={0} y2={HEIGHT} stroke="currentColor" strokeDasharray="3 2" opacity={0.6} />
      )}
      {scale && scale.low !== null && scale.high !== null && (
        <path
          d={`M${x(scale.low)} 5V15M${x(scale.low)} 10H${x(scale.high)}M${x(scale.high)} 5V15`}
          stroke="currentColor"
          strokeWidth={1.5}
          fill="none"
        />
      )}
      {scale && scale.estimate !== null && <circle cx={x(scale.estimate)} cy={10} r={4} fill="currentColor" />}
    </svg>
  )
}

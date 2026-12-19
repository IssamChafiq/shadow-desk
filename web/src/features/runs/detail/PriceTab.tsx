import { useState } from 'react'

import { useGetRunSymbolChart } from '@/api/generated/endpoints/runs/runs'
import type { RunDetail } from '@/api/generated/model'
import { PriceChart } from '@/components/charts/PriceChart'
import { Alert, AlertDescription } from '@/components/ui/alert'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { ChartCard } from '@/features/runs/detail/ChartCard'

/** One symbol's candles with the run's trades and the strategy's indicator values. */
export function PriceTab({ run }: { run: RunDetail }) {
  const [symbol, setSymbol] = useState(run.symbols[0] ?? '')
  const chart = useGetRunSymbolChart(run.run_id, symbol, { query: { enabled: Boolean(symbol) } })
  const data = chart.data?.status === 200 ? chart.data.data : null
  return (
    <div className="grid gap-4">
      <div className="flex items-center gap-2">
        <Label htmlFor="price-symbol">Symbol</Label>
        <Select value={symbol} onValueChange={setSymbol}>
          <SelectTrigger id="price-symbol" className="w-40">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {run.symbols.map((s) => (
              <SelectItem key={s} value={s}>
                {s}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      {data?.data_changed && (
        <Alert>
          <AlertDescription>The stored data changed since this run: the candles may differ from what the run saw.</AlertDescription>
        </Alert>
      )}
      <ChartCard
        title={`${symbol} with trades`}
        description={
          data
            ? `${data.price_basis === 'adjusted' ? 'Adjusted' : 'Raw'} candles · ${data.trades.length} fill(s) · indicators: ${data.indicators.map((i) => i.name).join(', ') || 'none'}`
            : undefined
        }
        loading={chart.isLoading}
        error={chart.isError || (chart.data !== undefined && chart.data.status !== 200)}
      >
        {data && <PriceChart chart={data} />}
      </ChartCard>
    </div>
  )
}

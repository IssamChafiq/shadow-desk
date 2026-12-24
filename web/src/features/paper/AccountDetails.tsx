import { Link } from 'react-router'

import type { PaperAccountOut, RunConfig, SleeveSpec } from '@/api/generated/model'
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card'
import { PaperEquityChart } from '@/features/paper/PaperEquityChart'
import { AssumptionsStrip } from '@/features/runs/AssumptionsStrip'
import { formatMoney, formatSession } from '@/lib/format'

/** What one strategy trades: its pinned universe version, or its explicit symbols. */
function target(spec: RunConfig | SleeveSpec): string {
  if (!spec.universe) return spec.symbols?.join(', ') ?? '—'
  return spec.universe_version ? `${spec.universe} v${spec.universe_version}` : spec.universe
}

function strategyLine(spec: RunConfig | SleeveSpec): string {
  const params = Object.entries(spec.params ?? {}).map(([key, value]) => `${key}=${JSON.stringify(value)}`)
  return `${spec.strategy} on ${target(spec)}${params.length ? ` (${params.join(', ')})` : ''}`
}

/** The config an account froze at inception, its assumptions and the run it came from. */
export function AccountDetails({ account }: { account: PaperAccountOut }) {
  const config = account.config as unknown as RunConfig
  const items: [string, string][] = [
    ['Strategy', config.sleeves?.length ? config.sleeves.map(strategyLine).join('; ') : strategyLine(config)],
    ['Overlays', config.overlays?.map((o) => o.id).join(', ') || 'none'],
    ['Initial capital', formatMoney(account.initial_capital)],
    ['Calendar', account.calendar],
    ['Inception', formatSession(account.inception_date)],
  ]
  return (
    <Card role="region" aria-label={`Details of ${account.name}`}>
      <CardHeader>
        <CardTitle>{account.name}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        <PaperEquityChart accountId={account.id} name={account.name} />
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
          {items.map(([term, value]) => (
            <div key={term} className="contents">
              <dt className="text-muted-foreground">{term}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
        <AssumptionsStrip
          assumptions={account.assumptions}
          firstSession={account.inception_date}
          lastSession={formatSession(account.last_session)}
        />
        {account.source_run_id ? (
          <Link to={`/runs/${account.source_run_id}`} className="underline underline-offset-2">
            Source run {account.source_run_id}
          </Link>
        ) : (
          <p className="text-muted-foreground">Created from a config, not from a stored run.</p>
        )}
      </CardContent>
    </Card>
  )
}

import { BookOpen } from 'lucide-react'
import { Link } from 'react-router'

import { useListOverlays, useListStrategies } from '@/api/generated/endpoints/strategies/strategies'
import type { StrategyOut } from '@/api/generated/model'
import { EmptyState } from '@/components/EmptyState'
import { PageHeader } from '@/components/PageHeader'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Card, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'
import { STAGE_LABEL } from '@/features/lab/overlayOrder'
import { FAMILY_LABEL } from '@/features/strategies/families'

/** Strategies: the library grouped by family, then the overlays. */
export function StrategiesPage() {
  const strategies = useListStrategies()
  const overlays = useListOverlays()
  const items = strategies.data?.status === 200 ? strategies.data.data : null
  const overlayItems = overlays.data?.status === 200 ? overlays.data.data : []

  const byFamily = new Map<string, StrategyOut[]>()
  for (const s of items ?? []) byFamily.set(s.family, [...(byFamily.get(s.family) ?? []), s])
  const families = Object.keys(FAMILY_LABEL).filter((f) => byFamily.has(f))

  return (
    <>
      <PageHeader title="Strategies" description="The strategy library: why each might work, its exact rules, parameters, failure modes and references." />
      {strategies.isError && (
        <Alert variant="destructive">
          <AlertTitle>The library could not load</AlertTitle>
          <AlertDescription>Is the API running?</AlertDescription>
        </Alert>
      )}
      {strategies.isLoading && <Skeleton className="h-64" />}
      {items?.length === 0 && (
        <EmptyState icon={BookOpen} title="No strategy is registered">
          The API lists no strategy.
        </EmptyState>
      )}
      <div className="grid gap-6">
        {families.map((family) => (
          <section key={family} aria-labelledby={`family-${family}`} className="grid gap-2">
            <h2 id={`family-${family}`} className="text-sm font-medium text-muted-foreground">
              {FAMILY_LABEL[family]}
            </h2>
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {byFamily.get(family)!.map((s) => (
                <Link key={s.id} to={`/strategies/${s.id}`} className="rounded-lg outline-none focus-visible:ring-2 focus-visible:ring-ring">
                  <Card className="h-full transition-colors hover:bg-muted/40">
                    <CardHeader>
                      <CardTitle className="flex items-center gap-2">
                        {s.name}
                        {s.can_short && <Badge variant="outline">can short</Badge>}
                      </CardTitle>
                      <CardDescription>{s.summary}</CardDescription>
                    </CardHeader>
                  </Card>
                </Link>
              ))}
            </div>
          </section>
        ))}
        {overlayItems.length > 0 && (
          <section aria-labelledby="overlays" className="grid gap-2">
            <h2 id="overlays" className="text-sm font-medium text-muted-foreground">
              Overlays
            </h2>
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {overlayItems.map((o) => (
                <Card key={o.id}>
                  <CardHeader>
                    <CardTitle className="flex items-center gap-2">
                      {o.name}
                      <Badge variant="outline">{STAGE_LABEL[o.stage]}</Badge>
                      {o.path_dependent && <Badge variant="secondary">path-dependent</Badge>}
                    </CardTitle>
                    <CardDescription>{o.summary}</CardDescription>
                    <details className="text-sm text-muted-foreground">
                      <summary className="cursor-pointer text-xs font-medium">Why and how</summary>
                      <p className="mt-2">{o.rationale_md}</p>
                      <p className="mt-2 whitespace-pre-line">{o.rules_md}</p>
                    </details>
                  </CardHeader>
                </Card>
              ))}
            </div>
          </section>
        )}
      </div>
    </>
  )
}

import { useGetSymbolQuality } from '@/api/generated/endpoints/data/data'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Skeleton } from '@/components/ui/skeleton'
import { formatDateTime, formatInteger, formatSession } from '@/lib/format'

import { QualityBadge } from './QualityBadge'

interface QualitySheetProps {
  symbol: string | null
  onOpenChange: (open: boolean) => void
}

/** Drill-down of one symbol's quality report: every check, its verdict and examples. */
export function QualitySheet({ symbol, onOpenChange }: QualitySheetProps) {
  const { data, isPending } = useGetSymbolQuality(symbol ?? '', { query: { enabled: symbol !== null } })
  const report = data?.status === 200 ? data.data : undefined

  return (
    <Sheet open={symbol !== null} onOpenChange={onOpenChange}>
      <SheetContent className="w-full overflow-y-auto sm:max-w-xl">
        <SheetHeader>
          <SheetTitle className="flex items-center gap-2">
            {symbol} <QualityBadge status={report?.status} />
          </SheetTitle>
          <SheetDescription>
            Checks run on the raw stored bars at every ingest. Nothing is repaired automatically.
          </SheetDescription>
        </SheetHeader>
        <div className="space-y-4 px-4 pb-6">
          {isPending && symbol !== null && <Skeleton className="h-40 w-full" />}
          {data && data.status !== 200 && (
            <p className="text-sm text-muted-foreground">No quality report yet: refresh this symbol first.</p>
          )}
          {report && (
            <>
              <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-xs">
                <dt className="text-muted-foreground">Provider</dt>
                <dd>{report.provider}</dd>
                <dt className="text-muted-foreground">Calendar</dt>
                <dd>{report.calendar}</dd>
                <dt className="text-muted-foreground">Bars</dt>
                <dd className="num">
                  {formatInteger(report.bars)} ({formatSession(report.first_date)} → {formatSession(report.last_date)})
                </dd>
                <dt className="text-muted-foreground">Checked</dt>
                <dd>{formatDateTime(report.checked_at)}</dd>
                <dt className="text-muted-foreground">Content hash</dt>
                <dd className="num truncate" title={report.content_hash}>
                  {report.content_hash.slice(0, 16)}…
                </dd>
              </dl>
              <ul className="divide-y rounded-md border">
                {report.checks.map((check) => (
                  <li key={check.name} className="space-y-1 px-3 py-2">
                    <div className="flex items-center justify-between gap-2">
                      <span className="text-sm font-medium">{check.label}</span>
                      <QualityBadge status={check.status} />
                    </div>
                    <p className="text-xs text-muted-foreground">{check.message}</p>
                    {check.examples && check.examples.length > 0 && (
                      <ul className="num list-inside list-disc text-xs text-muted-foreground">
                        {check.examples.map((example) => (
                          <li key={example}>{example}</li>
                        ))}
                      </ul>
                    )}
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      </SheetContent>
    </Sheet>
  )
}

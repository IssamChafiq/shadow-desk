import { useState } from 'react'

import { useGetRun, useListRuns } from '@/api/generated/endpoints/runs/runs'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Skeleton } from '@/components/ui/skeleton'
import { PromoteDialog } from '@/features/runs/PromoteDialog'
import { formatSession } from '@/lib/format'

// The API's largest page.
const LIMIT = 200

/** Create a paper account: pick a stored run (only finished runs are stored), then promote it. */
export function NewAccountDialog({ onClose }: { onClose: () => void }) {
  const [runId, setRunId] = useState<string | null>(null)
  const list = useListRuns({ limit: LIMIT })
  const detail = useGetRun(runId ?? '', { query: { enabled: runId !== null } })
  const page = list.data?.status === 200 ? list.data.data : undefined
  const run = detail.data?.status === 200 ? detail.data.data : undefined
  const listFailed = list.isError || (list.data !== undefined && list.data.status !== 200)
  const detailFailed = detail.isError || (detail.data !== undefined && detail.data.status !== 200)

  if (runId && run) return <PromoteDialog run={run} open onOpenChange={(open) => !open && onClose()} />

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>New paper account</DialogTitle>
          <DialogDescription>Pick the stored run whose frozen config the account will trade.</DialogDescription>
        </DialogHeader>
        {detailFailed && (
          <p role="alert" className="text-sm text-destructive">
            That run could not be loaded. Pick it again or choose another.
          </p>
        )}
        {listFailed ? (
          <p role="alert" className="text-sm text-destructive">
            Runs could not be loaded. Is the API running?
          </p>
        ) : !page || (runId && !detailFailed) ? (
          <Skeleton className="h-32 w-full" />
        ) : page.items.length === 0 ? (
          <p className="text-sm text-muted-foreground">No stored runs yet. Build one in the Lab.</p>
        ) : (
          <>
            <ul className="max-h-80 space-y-1 overflow-y-auto">
              {page.items.map((item) => (
                <li key={item.run_id}>
                  <Button
                    variant="outline"
                    className="h-auto w-full flex-col items-start gap-0.5 py-2"
                    // Picking the failed run again must refetch it, not just set the same id.
                    onClick={() => (item.run_id === runId ? void detail.refetch() : setRunId(item.run_id))}
                  >
                    <span>
                      {item.sleeves?.length ? `stack of ${item.sleeves.join(' + ')}` : item.strategy} on{' '}
                      {item.universe ?? `${item.symbols} symbol(s)`}
                    </span>
                    <span className="num text-xs text-muted-foreground">
                      {formatSession(item.first_session)} → {formatSession(item.last_session)} · {item.price_basis} · {item.run_id}
                    </span>
                  </Button>
                </li>
              ))}
            </ul>
            {page.total > page.items.length && (
              <p className="text-xs text-muted-foreground">
                Showing the newest {page.items.length} of {page.total} runs. Open an older run to promote it from its page.
              </p>
            )}
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}

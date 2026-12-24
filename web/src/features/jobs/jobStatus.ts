import type { QueryClient } from '@tanstack/react-query'

import { getGetDataQualityQueryKey, getListDataSymbolsQueryKey } from '@/api/generated/endpoints/data/data'
import { getListRunsQueryKey } from '@/api/generated/endpoints/runs/runs'
import { getGetHealthQueryKey } from '@/api/generated/endpoints/system/system'
import type { JobRecord, JobState } from '@/api/generated/model'

export const TERMINAL: ReadonlySet<JobState> = new Set(['succeeded', 'failed', 'cancelled'])

export const isFinished = (job: Pick<JobRecord, 'state'>): boolean => TERMINAL.has(job.state)

export const STATE_LABEL: Record<JobState, string> = {
  queued: 'Queued',
  running: 'Running',
  succeeded: 'Finished',
  failed: 'Failed',
  cancelled: 'Cancelled',
}

/** The run a finished backtest job wrote, if any. */
export function resultRunId(job: Pick<JobRecord, 'result'>): string | null {
  const runId = job.result?.['run_id']
  return typeof runId === 'string' ? runId : null
}

/** Query key prefixes a paper session writes to (the paper accounts prefix covers their equity). */
const PAPER_SESSION_PATHS = ['/api/v1/sessions', '/api/v1/leaderboard', '/api/v1/notifications', '/api/v1/paper-accounts']

/** Refreshes every query a finished job may have changed (coverage, quality, runs, freshness). */
export function invalidateAfterJob(queryClient: QueryClient, job: Pick<JobRecord, 'kind'>): void {
  void queryClient.invalidateQueries({ queryKey: getGetHealthQueryKey() })
  if (job.kind === 'data_refresh') {
    void queryClient.invalidateQueries({ queryKey: getListDataSymbolsQueryKey() })
    void queryClient.invalidateQueries({ queryKey: getGetDataQualityQueryKey() })
  }
  if (job.kind === 'paper_session') {
    void queryClient.invalidateQueries({ predicate: (q) => PAPER_SESSION_PATHS.some((path) => String(q.queryKey[0]).startsWith(path)) })
  }
  if (job.kind === 'backtest') {
    void queryClient.invalidateQueries({ queryKey: getListRunsQueryKey() })
    // A new run is a new trial in its family: refresh every family count.
    void queryClient.invalidateQueries({ predicate: (q) => String(q.queryKey[0]).startsWith('/api/v1/trials/') })
  }
}

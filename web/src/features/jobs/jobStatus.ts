import type { QueryClient } from '@tanstack/react-query'

import { getGetDataQualityQueryKey, getListDataSymbolsQueryKey } from '@/api/generated/endpoints/data/data'
import { getListStudiesQueryKey } from '@/api/generated/endpoints/validation/validation'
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

/** Where each kind of validation study is read from. */
const STUDY_PATHS: Partial<Record<string, string>> = {
  sweep: '/api/v1/sweeps/',
  walk_forward: '/api/v1/walkforward/',
  robustness: '/api/v1/validation/',
}

/** The run list, one run and the comparison carry a trial context; defaults and a run's series do not. */
const RUNS_WITH_TRIALS = /^\/api\/v1\/runs(\/(?!defaults$)[^/]+)?$/

function invalidatePaths(queryClient: QueryClient, matches: (path: string) => boolean): void {
  void queryClient.invalidateQueries({ predicate: (q) => matches(String(q.queryKey[0])) })
}

/**
 * A new trial changes its family's count, and with it the Deflated Sharpe Ratio of every
 * run in the family: refresh the counts and whatever shows a run's DSR.
 */
function invalidateTrials(queryClient: QueryClient): void {
  invalidatePaths(queryClient, (path) => path.startsWith('/api/v1/trials/') || RUNS_WITH_TRIALS.test(path))
}

/** Refreshes every query a finished job may have changed (coverage, quality, runs, freshness). */
export function invalidateAfterJob(queryClient: QueryClient, job: Pick<JobRecord, 'kind'>): void {
  void queryClient.invalidateQueries({ queryKey: getGetHealthQueryKey() })
  if (job.kind === 'data_refresh') {
    void queryClient.invalidateQueries({ queryKey: getListDataSymbolsQueryKey() })
    void queryClient.invalidateQueries({ queryKey: getGetDataQualityQueryKey() })
  }
  if (job.kind === 'paper_session') {
    invalidatePaths(queryClient, (path) => PAPER_SESSION_PATHS.some((prefix) => path.startsWith(prefix)))
  }
  if (job.kind === 'backtest') invalidateTrials(queryClient)
  const studyPath = STUDY_PATHS[job.kind]
  if (studyPath) {
    invalidatePaths(queryClient, (path) => path.startsWith(studyPath))
    void queryClient.invalidateQueries({ queryKey: getListStudiesQueryKey() })
    // A robustness study records no trial, so no DSR moves.
    if (job.kind === 'robustness') invalidatePaths(queryClient, (path) => path.startsWith('/api/v1/trials/'))
    else invalidateTrials(queryClient)
  }
}

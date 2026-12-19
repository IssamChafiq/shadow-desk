import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'

import {
  getGetJobQueryKey,
  streamJobEvents,
  useGetJob,
  type getJobResponse,
} from '@/api/generated/endpoints/jobs/jobs'
import type { JobEvent, JobRecord } from '@/api/generated/model'
import { isFinished } from '@/features/jobs/jobStatus'

/** Poll period when the event stream is unavailable (proxy, API restart). */
export const FALLBACK_POLL_MS = 1_000
/** Events kept per job in the cache; the log only needs the recent tail. */
export const MAX_EVENTS = 500

export type StreamMode = 'connecting' | 'live' | 'polling'

/** Folds one streamed event into the job record: log line, progress and state. */
export function applyJobEvent(job: JobRecord, event: JobEvent): JobRecord {
  const events = job.events ?? []
  const lastId = events.at(-1)?.id ?? 0
  if (event.id <= lastId) return job // replayed after a reconnect
  return {
    ...job,
    events: [...events, event].slice(-MAX_EVENTS),
    progress: event.progress ?? job.progress,
    state: event.state ?? job.state,
  }
}

function parseEvent(raw: string): JobEvent | null {
  try {
    const value: unknown = JSON.parse(raw)
    if (value && typeof value === 'object' && 'id' in value && 'type' in value) return value as JobEvent
  } catch {
    // A malformed line is skipped; the final refetch restores the true record.
  }
  return null
}

/**
 * Live view of one job: the `GET /jobs/{id}` record, kept current by the SSE stream.
 *
 * The stream starts after the snapshot's last event and merges each event into the
 * query cache. If the stream cannot be opened or drops, the hook polls `GET /jobs/{id}`
 * until the job ends (and returns to the stream when it reconnects). When the job
 * reaches a final state the record is refetched once for its result and error.
 */
export function useJobStream(jobId: string) {
  const queryClient = useQueryClient()
  const [streamState, setStreamState] = useState<{ jobId: string; mode: StreamMode }>({
    jobId,
    mode: 'connecting',
  })
  const mode: StreamMode = streamState.jobId === jobId ? streamState.mode : 'connecting'

  const query = useGetJob(jobId, {
    query: {
      refetchInterval: (q) => {
        const job = q.state.data?.status === 200 ? q.state.data.data : undefined
        return mode === 'polling' && job && !isFinished(job) ? FALLBACK_POLL_MS : false
      },
    },
  })
  const job: JobRecord | undefined = query.data?.status === 200 ? query.data.data : undefined
  const loaded = job !== undefined
  const finished = job ? isFinished(job) : false

  useEffect(() => {
    if (!loaded || finished) return
    const queryKey = getGetJobQueryKey(jobId)
    const controller = new AbortController()
    const setMode = (next: StreamMode) => {
      if (!controller.signal.aborted) setStreamState({ jobId, mode: next })
    }
    const cached = queryClient.getQueryData<getJobResponse>(queryKey)
    const after = cached?.status === 200 ? (cached.data.events?.at(-1)?.id ?? 0) : 0

    const follow = async () => {
      try {
        const response = await streamJobEvents(
          jobId,
          { after },
          {
            signal: controller.signal,
            onOpen: () => setMode('live'),
            onRetry: () => setMode('polling'),
          },
        )
        if (response.status !== 200) return setMode('polling')
        for await (const raw of response.stream) {
          const event = parseEvent(raw)
          if (!event) continue
          queryClient.setQueryData<getJobResponse>(queryKey, (old) =>
            old?.status === 200 ? { ...old, data: applyJobEvent(old.data, event) } : old,
          )
          // A final state unmounts this effect, so fetch the result and error now.
          if (event.state && isFinished({ state: event.state })) {
            void queryClient.invalidateQueries({ queryKey })
          }
        }
      } catch {
        // Network failure or abort: polling takes over below unless the hook was unmounted.
      }
      if (controller.signal.aborted) return
      // The stream ended: on a final state the server closed it, otherwise it was lost.
      setMode('polling')
      void queryClient.invalidateQueries({ queryKey })
    }
    void follow()
    return () => controller.abort()
  }, [jobId, loaded, finished, queryClient])

  return { ...query, job, finished, mode }
}

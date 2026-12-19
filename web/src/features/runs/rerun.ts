import type { RunDetail, RunRequest } from '@/api/generated/model'

/** The request that reproduces a run: its frozen config (universe version pinned), minus the engine field the API sets. */
export function rerunRequest(run: RunDetail): RunRequest {
  const { engine: _engine, ...config } = run.config
  return { ...config, execution: config.execution ?? null }
}

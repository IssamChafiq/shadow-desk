import type { RunDetail, RunRequest } from '@/api/generated/model'

/**
 * The request that reproduces a run: its frozen config, universe version and
 * engine included. The reference engine is the API's default, so it is left out.
 */
export function rerunRequest(run: RunDetail): RunRequest {
  const { engine, ...config } = run.config
  return { ...config, ...(engine && engine !== 'reference' && { engine }), execution: config.execution ?? null }
}

import { useGetRun } from '@/api/generated/endpoints/runs/runs'
import { useListOverlays, useListStrategies } from '@/api/generated/endpoints/strategies/strategies'
import { axisOptions } from '@/features/validation/axes'

/** The run a sweep starts from, and the parameters of its config that can be varied. */
export function useBaseRun(runId: string) {
  const detail = useGetRun(runId)
  const strategies = useListStrategies()
  const overlays = useListOverlays()
  const run = detail.data?.status === 200 ? detail.data.data : undefined
  const strategyList = strategies.data?.status === 200 ? strategies.data.data : undefined
  const overlayList = overlays.data?.status === 200 ? overlays.data.data : undefined
  return {
    run,
    options: run && strategyList && overlayList ? axisOptions(run.config, strategyList, overlayList) : [],
    ready: Boolean(run && strategyList && overlayList),
    notFound: detail.data?.status === 404,
    failed: [detail, strategies, overlays].some((q) => q.isError || (q.data !== undefined && q.data.status !== 200)),
  }
}

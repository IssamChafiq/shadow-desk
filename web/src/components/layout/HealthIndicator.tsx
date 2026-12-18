import { useGetHealth } from '@/api/generated/endpoints/system/system'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'
import { cn } from '@/lib/utils'

/** Small status dot showing whether the local API answers, with versions on hover. */
export function HealthIndicator() {
  const { data, isPending, isError } = useGetHealth({
    query: { refetchInterval: 30_000, retry: false },
  })
  const health = data?.status === 200 ? data.data : undefined
  const label = isPending ? 'Connecting to API…' : isError || !health ? 'API offline' : 'API online'

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          className="flex items-center gap-2 rounded-md px-2 py-1 text-xs text-muted-foreground hover:bg-accent"
        >
          <span
            aria-hidden
            className={cn(
              'size-2 rounded-full',
              isPending && 'bg-muted-foreground',
              !isPending && health && 'bg-pnl-up',
              !isPending && !health && 'bg-destructive',
            )}
          />
          <span>{label}</span>
        </button>
      </TooltipTrigger>
      <TooltipContent>
        {health ? (
          <span className="num">
            v{health.app_version} · {health.git_commit ?? 'no commit'} · Python {health.python_version}
          </span>
        ) : (
          <span>Start the API with `just dev`.</span>
        )}
      </TooltipContent>
    </Tooltip>
  )
}

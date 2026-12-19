import { Ban, CircleAlert, CircleCheck, LoaderCircle } from 'lucide-react'

import type { JobState } from '@/api/generated/model'

export function JobStateIcon({ state }: { state: JobState }) {
  if (state === 'succeeded') return <CircleCheck aria-hidden className="size-4 shrink-0 text-pnl-up" />
  if (state === 'failed') return <CircleAlert aria-hidden className="size-4 shrink-0 text-destructive" />
  if (state === 'cancelled') return <Ban aria-hidden className="size-4 shrink-0 text-muted-foreground" />
  return <LoaderCircle aria-hidden className="size-4 shrink-0 animate-spin text-muted-foreground" />
}

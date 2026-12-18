import { CircleAlert, CircleCheck, CircleDashed, TriangleAlert } from 'lucide-react'

import type { CheckStatus } from '@/api/generated/model'
import { Badge } from '@/components/ui/badge'
import { cn } from '@/lib/utils'

const STYLES: Record<CheckStatus, { label: string; className: string; Icon: typeof CircleCheck }> = {
  ok: { label: 'OK', className: 'border-pnl-up/40 text-pnl-up', Icon: CircleCheck },
  warn: { label: 'Warn', className: 'border-amber-500/50 text-amber-600 dark:text-amber-400', Icon: TriangleAlert },
  error: { label: 'Error', className: 'border-destructive/50 text-destructive', Icon: CircleAlert },
}

/** Quality status with an icon and a word, so it never relies on colour alone. */
export function QualityBadge({ status }: { status: CheckStatus | null | undefined }) {
  if (!status) {
    return (
      <Badge variant="outline" className="gap-1 text-muted-foreground">
        <CircleDashed aria-hidden className="size-3" />
        Not ingested
      </Badge>
    )
  }
  const { label, className, Icon } = STYLES[status]
  return (
    <Badge variant="outline" className={cn('gap-1', className)}>
      <Icon aria-hidden className="size-3" />
      {label}
    </Badge>
  )
}

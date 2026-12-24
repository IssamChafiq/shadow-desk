import { type ComponentProps, useId } from 'react'

import type { EngineParity, EngineParityStatus } from '@/api/generated/model'
import { Badge } from '@/components/ui/badge'
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip'

interface StatusLook {
  text: string
  variant: ComponentProps<typeof Badge>['variant']
  className?: string
}

/** The words carry the status; the variant only repeats it (never colour alone). */
const STATUS: Record<EngineParityStatus, StatusLook> = {
  exact: { text: 'exact', variant: 'secondary' },
  approximate: { text: 'approximate', variant: 'outline' },
  failing: { text: 'failing', variant: 'destructive' },
  pending: { text: 'not tested', variant: 'ghost', className: 'border-dashed border-border text-muted-foreground' },
}

/**
 * How far an engine has been proven to trade like the reference.
 * The measured note is the tooltip and the badge's accessible description.
 * ``id`` lets another control (a radio option) be described by the status and note.
 */
export function ParityBadge({ parity, id }: { parity: EngineParity; id?: string }) {
  const noteId = useId()
  const { text, variant, className } = STATUS[parity.status]
  return (
    <span id={id} className="inline-flex">
      <Tooltip>
        <TooltipTrigger asChild>
          <Badge tabIndex={0} variant={variant} className={className} aria-describedby={noteId}>
            {text}
          </Badge>
        </TooltipTrigger>
        <TooltipContent>{parity.note}</TooltipContent>
      </Tooltip>{' '}
      <span id={noteId} className="sr-only">
        {parity.note}
      </span>
    </span>
  )
}

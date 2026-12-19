import type { ReactNode } from 'react'

import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Skeleton } from '@/components/ui/skeleton'

interface ChartCardProps {
  title: string
  description?: ReactNode
  actions?: ReactNode
  loading?: boolean
  error?: boolean
  children: ReactNode
}

/** A titled chart with designed loading and error states. */
export function ChartCard({ title, description, actions, loading, error, children }: ChartCardProps) {
  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between gap-4">
        <div className="grid gap-1">
          <CardTitle className="text-sm">{title}</CardTitle>
          {description && <CardDescription className="text-xs">{description}</CardDescription>}
        </div>
        {actions}
      </CardHeader>
      <CardContent>
        {loading ? (
          <Skeleton className="h-64 w-full" />
        ) : error ? (
          <p className="flex h-32 items-center justify-center text-sm text-destructive">This chart could not be loaded.</p>
        ) : (
          children
        )}
      </CardContent>
    </Card>
  )
}

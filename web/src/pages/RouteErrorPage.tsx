import { TriangleAlert } from 'lucide-react'
import { isRouteErrorResponse, useRouteError } from 'react-router'

import { EmptyState } from '@/components/EmptyState'

/** Designed error state for anything that throws while rendering a page. */
export function RouteErrorPage() {
  const error = useRouteError()
  const message = isRouteErrorResponse(error)
    ? `${error.status} ${error.statusText}`
    : error instanceof Error
      ? error.message
      : 'Unknown error'
  return (
    <div className="p-6">
      <EmptyState icon={TriangleAlert} title="Something went wrong on this page">
        <span className="num">{message}</span>
      </EmptyState>
    </div>
  )
}

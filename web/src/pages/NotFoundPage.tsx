import { Compass } from 'lucide-react'
import { Link } from 'react-router'

import { EmptyState } from '@/components/EmptyState'

export function NotFoundPage() {
  return (
    <EmptyState icon={Compass} title="Page not found">
      This address does not match any page.{' '}
      <Link to="/" className="underline underline-offset-4">
        Back to Today
      </Link>
    </EmptyState>
  )
}

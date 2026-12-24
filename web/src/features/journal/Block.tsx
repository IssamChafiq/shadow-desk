import type { ReactNode } from 'react'

/** A titled, labelled part of the session panel. */
export function Block({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section aria-label={title} className="space-y-1">
      <h3 className="font-medium">{title}</h3>
      {children}
    </section>
  )
}

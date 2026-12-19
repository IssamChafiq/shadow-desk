import { Fragment, type ReactNode } from 'react'

/** Inline markup: **bold** and `code`. Everything else is plain text (never HTML). */
function inline(text: string): ReactNode[] {
  return text.split(/(\*\*[^*]+\*\*|`[^`]+`)/g).map((part, i) => {
    if (part.startsWith('**') && part.endsWith('**') && part.length > 4) return <strong key={i}>{part.slice(2, -2)}</strong>
    if (part.startsWith('`') && part.endsWith('`') && part.length > 2) {
      return (
        <code key={i} className="rounded bg-muted px-1 font-mono text-[0.85em]">
          {part.slice(1, -1)}
        </code>
      )
    }
    return <Fragment key={i}>{part}</Fragment>
  })
}

/**
 * The small Markdown subset the API's rationale and rules use: paragraphs,
 * "- " bullet lists, **bold** and `code`. Rendered as React text, so no
 * markup from the server can inject HTML.
 */
export function Markdown({ source, className }: { source: string; className?: string }) {
  const blocks = source.trim().split(/\n\s*\n/)
  return (
    <div className={className ?? 'grid gap-2'}>
      {blocks.map((block, i) => {
        const lines = block.split('\n')
        if (lines.every((l) => /^\s*- /.test(l))) {
          return (
            <ul key={i} className="list-disc pl-5">
              {lines.map((l, j) => (
                <li key={j}>{inline(l.replace(/^\s*- /, ''))}</li>
              ))}
            </ul>
          )
        }
        return <p key={i}>{inline(lines.join(' '))}</p>
      })}
    </div>
  )
}

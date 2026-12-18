import { useEffect } from 'react'

/** Two-key "go to" sequences. `r` (Run today) and `/` (search) arrive with their features. */
export const GO_TO_SHORTCUTS: ReadonlyArray<{ keys: string; path: string; label: string }> = [
  { keys: 'g t', path: '/', label: 'Go to Today' },
  { keys: 'g l', path: '/lab', label: 'Go to Lab' },
]

export const SEQUENCE_TIMEOUT_MS = 1000

function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false
  const tag = target.tagName
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable
}

interface ShortcutHandlers {
  navigate: (path: string) => void
  openHelp: () => void
}

export function useKeyboardShortcuts({ navigate, openHelp }: ShortcutHandlers): void {
  useEffect(() => {
    let pending: string | null = null
    let timer: ReturnType<typeof setTimeout> | undefined

    const reset = () => {
      pending = null
      if (timer !== undefined) clearTimeout(timer)
    }

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey) return
      if (isTypingTarget(event.target)) return

      if (event.key === '?') {
        reset()
        event.preventDefault()
        openHelp()
        return
      }
      if (pending !== null) {
        const match = GO_TO_SHORTCUTS.find((s) => s.keys === `${pending} ${event.key}`)
        reset()
        if (match) {
          event.preventDefault()
          navigate(match.path)
        }
        return
      }
      if (event.key === 'g') {
        pending = 'g'
        timer = setTimeout(reset, SEQUENCE_TIMEOUT_MS)
      }
    }

    window.addEventListener('keydown', onKeyDown)
    return () => {
      reset()
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [navigate, openHelp])
}

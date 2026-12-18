import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Kbd, KbdGroup } from '@/components/ui/kbd'
import { GO_TO_SHORTCUTS } from '@/lib/shortcuts'

interface ShortcutHelpProps {
  open: boolean
  onOpenChange: (open: boolean) => void
}

const ROWS: ReadonlyArray<{ keys: string; label: string }> = [
  ...GO_TO_SHORTCUTS,
  { keys: '?', label: 'Show keyboard shortcuts' },
]

export function ShortcutHelp({ open, onOpenChange }: ShortcutHelpProps) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Keyboard shortcuts</DialogTitle>
          <DialogDescription>Press the keys in sequence, outside text fields.</DialogDescription>
        </DialogHeader>
        <ul className="divide-y text-sm">
          {ROWS.map((row) => (
            <li key={row.keys} className="flex items-center justify-between py-2">
              <span>{row.label}</span>
              <KbdGroup>
                {row.keys.split(' ').map((key) => (
                  <Kbd key={key}>{key}</Kbd>
                ))}
              </KbdGroup>
            </li>
          ))}
        </ul>
      </DialogContent>
    </Dialog>
  )
}

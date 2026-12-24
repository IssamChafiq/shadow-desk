import { useQueryClient } from '@tanstack/react-query'
import { type FormEvent, useState } from 'react'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'

import { getListPaperAccountsQueryKey, useCreatePaperAccount } from '@/api/generated/endpoints/paper/paper'
import type { RunDetail } from '@/api/generated/model'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useEngineLabel } from '@/features/engines/useEngineLabel'
import { type MappedProblem, mapProblem } from '@/lib/schemaForm/problems'

const FIELDS = ['name', 'colour', 'inception_date', 'initial_capital']
const NO_ERRORS: MappedProblem = { fields: {}, form: [] }

/** Today in the user's own time zone, as YYYY-MM-DD (``toISOString`` would give the UTC date). */
function localToday(): string {
  const now = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`
}

function defaultName(run: RunDetail): string {
  const target = run.universe ? `${run.universe.name} v${run.universe.version}` : run.symbols.join(', ')
  const name = run.config.sleeves?.length
    ? `stack of ${run.config.sleeves.map((s) => s.strategy).join(' + ')}`
    : `${run.config.strategy} on ${target}`
  return name.slice(0, 80)
}

interface PromoteDialogProps {
  run: RunDetail
  open: boolean
  onOpenChange: (open: boolean) => void
}

/** Open a paper account that trades a stored run's frozen config from an inception date on. */
export function PromoteDialog({ run, open, onOpenChange }: PromoteDialogProps) {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const create = useCreatePaperAccount()
  const [name, setName] = useState(() => defaultName(run))
  const [colour, setColour] = useState('#4f46e5')
  const [inceptionDate, setInceptionDate] = useState(localToday)
  const [capital, setCapital] = useState('100000')
  const [errors, setErrors] = useState<MappedProblem>(NO_ERRORS)
  const adjusted = run.config.price_basis === 'adjusted'
  const backfill = inceptionDate !== '' && inceptionDate < localToday()
  // The server switches the account to the reference engine by itself, so the dialog has to say it.
  const engine = run.config.engine ?? 'reference'
  const otherEngine = engine !== 'reference'
  const engineLabel = useEngineLabel({ enabled: open && otherEngine })

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setErrors(NO_ERRORS)
    const response = await create.mutateAsync({
      data: {
        name: name.trim(),
        colour,
        inception_date: inceptionDate,
        initial_capital: Number(capital),
        run_id: run.run_id,
        // The basis changes only for a run the paper account could not otherwise trade.
        ...(adjusted && { price_basis: 'raw_with_actions' as const }),
      },
    })
    if (response.status === 201) {
      toast.success(`Paper account ${response.data.account.name} created`)
      await queryClient.invalidateQueries({ queryKey: getListPaperAccountsQueryKey() })
      onOpenChange(false)
      void navigate('/paper-accounts')
    } else {
      setErrors(mapProblem(response.data, (path) => FIELDS.includes(path)))
    }
  }

  const field = (key: string, label: string, props: React.ComponentProps<typeof Input>) => (
    <div className="space-y-1.5">
      <Label htmlFor={`promote-${key}`}>{label}</Label>
      <Input
        id={`promote-${key}`}
        aria-invalid={Boolean(errors.fields[key])}
        aria-describedby={errors.fields[key] ? `promote-${key}-error` : undefined}
        {...props}
      />
      {errors.fields[key] && (
        <p id={`promote-${key}-error`} className="text-xs text-destructive">
          {errors.fields[key]}
        </p>
      )}
    </div>
  )

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <form onSubmit={submit} className="space-y-4" noValidate>
          <DialogHeader>
            <DialogTitle>Promote to paper</DialogTitle>
            <DialogDescription>
              The account trades this run's frozen config with simulated money. The config cannot be changed later.
            </DialogDescription>
          </DialogHeader>
          {field('name', 'Name', { value: name, maxLength: 80, onChange: (e) => setName(e.target.value) })}
          {field('colour', 'Colour', { type: 'color', className: 'w-20', value: colour, onChange: (e) => setColour(e.target.value) })}
          <div className="grid grid-cols-2 gap-3">
            {field('inception_date', 'Inception date', { type: 'date', value: inceptionDate, onChange: (e) => setInceptionDate(e.target.value) })}
            {field('initial_capital', 'Capital', { type: 'number', min: 0, value: capital, onChange: (e) => setCapital(e.target.value) })}
          </div>
          {otherEngine && (
            <Alert>
              <AlertTitle>Engine changes</AlertTitle>
              <AlertDescription>
                Paper sessions run on the reference engine. This run used {engineLabel(engine)}, so results can differ
                slightly.
              </AlertDescription>
            </Alert>
          )}
          {adjusted && (
            <Alert>
              <AlertTitle>Price basis changes</AlertTitle>
              <AlertDescription>
                This run used adjusted prices. The account trades raw prices with corporate actions, so its results will
                differ from this run.
              </AlertDescription>
            </Alert>
          )}
          {backfill && (
            <Alert>
              <AlertTitle>Backfill</AlertTitle>
              <AlertDescription>
                Past sessions since {inceptionDate} are computed now and marked as backfilled, not live.
              </AlertDescription>
            </Alert>
          )}
          {errors.form.length > 0 && (
            <div role="alert" className="text-sm text-destructive">
              {errors.form.map((message) => (
                <p key={message}>{message}</p>
              ))}
            </div>
          )}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={create.isPending}>
              {create.isPending ? 'Creating…' : 'Create account'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

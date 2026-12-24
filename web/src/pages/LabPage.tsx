import { zodResolver } from '@hookform/resolvers/zod'
import { FlaskConical, Layers, Lock, LockOpen, Play, Sparkles } from 'lucide-react'
import { RadioGroup } from 'radix-ui'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Controller, FormProvider, type Resolver, useForm, useWatch } from 'react-hook-form'
import { Link, useNavigate, useSearchParams } from 'react-router'

import { useGetDataQuality, useListDataSymbols } from '@/api/generated/endpoints/data/data'
import { useCreateRun, useGetRun, useGetRunDefaults, useGetTrials } from '@/api/generated/endpoints/runs/runs'
import { useListOverlays, useListPresets, useListStrategies } from '@/api/generated/endpoints/strategies/strategies'
import { useGetHealth } from '@/api/generated/endpoints/system/system'
import { useListUniverses } from '@/api/generated/endpoints/universes/universes'
import { useGetVault } from '@/api/generated/endpoints/vault/vault'
import type { RunDefaults, StrategyOut, UniverseOut, VaultOut } from '@/api/generated/model'
import { EmptyState } from '@/components/EmptyState'
import { PageHeader } from '@/components/PageHeader'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectGroup, SelectItem, SelectLabel, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { Textarea } from '@/components/ui/textarea'
import {
  JOB_KEY,
  type LabValues,
  type Preset,
  STACK,
  TOP_LEVEL_FIELDS,
  applyRunPreset,
  fromRunConfig,
  labSchema,
  loadDraft,
  overlapsVault,
  presetRange,
  researchFamily,
  saveDraft,
  stackFamily,
  toRunRequest,
  vaultProblem,
} from '@/features/lab/labForm'
import { OverlayBuilder } from '@/features/lab/OverlayBuilder'
import { SleevesBuilder } from '@/features/lab/SleevesBuilder'
import { ParityBadge } from '@/features/engines/ParityBadge'
import { JobCard } from '@/features/jobs/JobCard'
import { RunsTable } from '@/features/runs/RunsTable'
import { formatSession, parseSymbols } from '@/lib/format'
import { mapProblem } from '@/lib/schemaForm/problems'
import { SchemaFields } from '@/lib/schemaForm/SchemaFields'
import { type JsonSchema, fieldSpecs } from '@/lib/schemaForm/schema'

const FAMILY_LABEL: Record<string, string> = {
  trend: 'Trend',
  mean_reversion: 'Mean reversion',
  momentum: 'Momentum',
  stat_arb: 'Statistical arbitrage',
  allocation: 'Allocation',
}

const FILL_LABELS: Record<string, string> = {
  next_open: 'Next open (decide at close, fill next open)',
  same_close: 'Same close (optimistic)',
}

/** Which form setting each entry of an engine's ``limits`` rules out. */
const LIMIT_BROKEN: Record<string, (basis: string, execution: Record<string, unknown>) => boolean> = {
  'Adjusted prices only': (basis) => basis !== 'adjusted',
  'Whole shares only': (_basis, execution) => Boolean(execution.fractional_shares),
}

function todayIso(): string {
  return new Date().toISOString().slice(0, 10)
}

/** Where the vault stands, in one line. An unknown state is never shown as "no vault". */
function VaultNote({ vault, loading }: { vault: VaultOut | null; loading: boolean }) {
  const Icon = vault && !vault.locked ? LockOpen : Lock
  let text: string
  if (!vault) {
    text = loading ? 'Checking the vault…' : 'Vault state unknown: the server still checks the dates when you run.'
  } else {
    const period = `${formatSession(vault.start)} to ${formatSession(vault.end)}`
    if (!vault.locked) text = `Vault unlocked (${period}): later runs are tagged post-vault.`
    else if (vault.unlocks.length > 0) text = `Vault locked: ${period}. After an earlier unlock, runs are still tagged post-vault.`
    else text = `Vault locked: ${period}.`
  }
  return (
    <span className="ml-auto flex items-center gap-1 text-xs text-muted-foreground">
      <Icon className="size-3" aria-hidden /> {text}
    </span>
  )
}

function defaultValues(
  strategies: StrategyOut[],
  universes: UniverseOut[],
  defaults: RunDefaults,
  latest: string,
  vault: VaultOut | null,
): LabValues {
  const strategy = strategies.find((s) => s.id === 'sma_cross') ?? strategies[0]!
  const universe = universes.find((u) => u.name === strategy.default_universe)?.name ?? universes[0]?.name ?? ''
  const { start, end } = presetRange('10y', latest, null, vault)
  return {
    mode: 'single',
    sleeves: [],
    overlays: [],
    strategy: strategy.id,
    params: { ...strategy.default_params },
    target: universe ? 'universe' : 'symbols',
    universe,
    universe_version: null,
    symbols: '',
    start,
    end,
    initial_capital: defaults.initial_capital,
    benchmark: defaults.benchmark ?? '',
    price_basis: 'adjusted',
    engine: 'reference',
    execution: { ...defaults.execution },
    seed: 0,
    acknowledged_quality_errors: [],
  }
}

/** Lab: build a backtest from generated forms, run it, follow it live. */
export function LabPage() {
  const [searchParams] = useSearchParams()
  const fromId = searchParams.get('from')
  const strategiesQuery = useListStrategies()
  const defaultsQuery = useGetRunDefaults()
  const universesQuery = useListUniverses()
  const health = useGetHealth({ query: { retry: false } })
  const fromRun = useGetRun(fromId ?? '', { query: { enabled: Boolean(fromId) } })
  // Not waited for: the form works without it, and the server checks every run.
  const vaultQuery = useGetVault()
  const vault = vaultQuery.data?.status === 200 ? vaultQuery.data.data : null

  const strategies = strategiesQuery.data?.status === 200 ? strategiesQuery.data.data : null
  const defaults = defaultsQuery.data?.status === 200 ? defaultsQuery.data.data : null
  const universes = universesQuery.data?.status === 200 ? universesQuery.data.data : null
  const latest = (health.data?.status === 200 ? health.data.data.latest_session : null) ?? todayIso()
  const cloned = fromRun.data?.status === 200 ? fromRun.data.data : null
  const waitingForClone = Boolean(fromId) && fromRun.isLoading
  // The default period ends at the last stored session: wait for it (or for health to fail).
  const waitingForHealth = health.isLoading

  const failed = strategiesQuery.isError || defaultsQuery.isError || universesQuery.isError
  const initial = useMemo(() => {
    if (!strategies || !defaults || !universes || waitingForClone || waitingForHealth || strategies.length === 0) return null
    if (cloned) return { values: fromRunConfig(cloned.config), isDefault: false }
    const draft = loadDraft()
    if (draft && strategies.some((s) => s.id === draft.strategy)) return { values: draft, isDefault: false }
    return { values: defaultValues(strategies, universes, defaults, latest, vault), isDefault: true }
  }, [strategies, defaults, universes, waitingForClone, waitingForHealth, cloned, latest, vault])

  return (
    <>
      <PageHeader
        title="Lab"
        description="Configure a backtest: strategy, parameters, overlays, universe, period, costs and engine. Runs execute in the background."
      />
      {failed && (
        <Alert variant="destructive">
          <AlertTitle>The Lab could not load</AlertTitle>
          <AlertDescription>Strategies, defaults or universes are unavailable. Is the API running?</AlertDescription>
        </Alert>
      )}
      {!failed && strategies?.length === 0 && (
        <EmptyState icon={FlaskConical} title="No strategy is registered">
          The API lists no strategy, so there is nothing to run.
        </EmptyState>
      )}
      {!failed && !initial && strategies?.length !== 0 && (
        <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_22rem]" aria-busy="true">
          <Skeleton className="h-[32rem]" />
          <Skeleton className="h-64" />
        </div>
      )}
      {initial && strategies && defaults && universes && (
        <LabForm
          key={cloned?.run_id ?? 'draft'}
          initial={initial.values}
          defaultDates={initial.isDefault}
          vault={vault}
          vaultLoading={vaultQuery.isPending}
          strategies={strategies}
          defaults={defaults}
          universes={universes}
          latest={latest}
          clonedFrom={cloned?.run_id ?? null}
        />
      )}
    </>
  )
}

interface LabFormProps {
  initial: LabValues
  /** The initial dates are the app's own choice, not the user's or a prefill's. */
  defaultDates: boolean
  vault: VaultOut | null
  vaultLoading: boolean
  strategies: StrategyOut[]
  defaults: RunDefaults
  universes: UniverseOut[]
  latest: string
  clonedFrom: string | null
}

function LabForm({ initial, defaultDates, vault, vaultLoading, strategies, defaults, universes, latest, clonedFrom }: LabFormProps) {
  const navigate = useNavigate()
  const executionSpecs = useMemo(() => fieldSpecs(defaults.execution_schema as JsonSchema), [defaults])
  const schemaRef = useRef<ReturnType<typeof labSchema> | null>(null)
  const resolver = useCallback<Resolver<LabValues>>(
    (values, context, options) => zodResolver(schemaRef.current!)(values, context, options as never) as ReturnType<Resolver<LabValues>>,
    [],
  )
  const form = useForm<LabValues>({ defaultValues: initial, resolver })
  const { register, control, setValue, handleSubmit, setError, formState } = form

  const [strategyId, target, universe, symbolsText, universeVersion, execution, mode, sleeves, chosenOverlays, engine, priceBasis, start, end] = useWatch({
    control,
    name: ['strategy', 'target', 'universe', 'symbols', 'universe_version', 'execution', 'mode', 'sleeves', 'overlays', 'engine', 'price_basis', 'start', 'end'],
  })
  const stack = mode === 'stack'
  const strategy = strategies.find((s) => s.id === strategyId) ?? strategies[0]!
  const paramSpecs = useMemo(() => fieldSpecs(strategy.params_schema as JsonSchema), [strategy])
  useEffect(() => {
    schemaRef.current = labSchema(paramSpecs, executionSpecs)
  }, [paramSpecs, executionSpecs])
  schemaRef.current ??= labSchema(paramSpecs, executionSpecs)

  // The draft survives navigation (sessionStorage), so a half-built run is never lost.
  useEffect(() => form.subscribe({ formState: { values: true }, callback: ({ values }) => saveDraft(values) }), [form])

  // The vault may answer after the form is shown: untouched default dates then stop before it.
  const unconfirmedDates = useRef(defaultDates ? { start: initial.start, end: initial.end } : null)
  useEffect(() => {
    const shown = unconfirmedDates.current
    if (!shown || !vault) return
    unconfirmedDates.current = null
    if (form.getValues('start') !== shown.start || form.getValues('end') !== shown.end) return
    const range = presetRange('10y', latest, null, vault)
    if (range.start !== shown.start) setValue('start', range.start)
    if (range.end !== shown.end) setValue('end', range.end)
  }, [form, setValue, vault, latest])
  const vaultWarning = vault && overlapsVault(vault, start, end) ? vaultProblem(vault) : undefined

  const coverage = useListDataSymbols({ universe }, { query: { enabled: target === 'universe' && Boolean(universe) } })
  const quality = useGetDataQuality()
  const overlaysQuery = useListOverlays()
  const overlayCatalog = overlaysQuery.data?.status === 200 ? overlaysQuery.data.data : []
  const presetsQuery = useListPresets()
  const runPresets = presetsQuery.data?.status === 200 ? presetsQuery.data.data : []
  const coverageItems = coverage.data?.status === 200 ? coverage.data.data.items : []
  const earliest = coverageItems.map((c) => c.first_date).filter((d): d is string => Boolean(d)).sort()[0] ?? null
  const selectedSymbols = target === 'universe' ? coverageItems.map((c) => c.symbol) : parseSymbols(symbolsText)
  const qualityErrors = (quality.data?.status === 200 ? quality.data.data.reports : []).filter(
    (r) => r.status === 'error' && selectedSymbols.includes(r.symbol),
  )

  const [singleFamily, setFamily] = useState<string | null>(null)
  useEffect(() => {
    let live = true
    void researchFamily(strategyId, target, universe, symbolsText).then((f) => live && setFamily(f))
    return () => {
      live = false
    }
  }, [strategyId, target, universe, symbolsText])
  const family = stack ? stackFamily(sleeves) : singleFamily
  const trials = useGetTrials(family ?? '', { query: { enabled: Boolean(family) } })
  const nextTrial = trials.data?.status === 200 ? trials.data.data.next_trial : null

  const [jobId, setJobId] = useState<string | null>(() => sessionStorage.getItem(JOB_KEY))
  const [formErrors, setFormErrors] = useState<string[]>([])
  const create = useCreateRun()
  const [compare, setCompare] = useState<string[]>([])

  const volTarget = chosenOverlays.find((o) => o.id === 'vol_target')
  const leverage = volTarget ? Math.max(Number(execution.gross_cap ?? 1), Number(volTarget.params.max_leverage ?? 2)) : null
  const shortingStrategies = (stack ? sleeves.map((sl) => sl.strategy) : [strategyId])
    .map((id) => strategies.find((x) => x.id === id))
    .filter((x): x is StrategyOut => Boolean(x?.can_short))
  const shortingHint = shortingStrategies.length > 0 && !execution.allow_short

  // The API's refusal of an engine is about these settings: drop it once one of them changes.
  const engineSettings = `${engine} ${priceBasis} ${Boolean(execution.fractional_shares)}`
  const settingsSeen = useRef(engineSettings)
  useEffect(() => {
    if (settingsSeen.current === engineSettings) return
    settingsSeen.current = engineSettings
    form.clearErrors('engine')
  }, [form, engineSettings])

  const chosenEngine = defaults.engines.find((e) => e.name === engine)
  const brokenLimits = (chosenEngine?.limits ?? []).filter((limit) => LIMIT_BROKEN[limit]?.(priceBasis, execution))

  const setMode = (next: 'single' | 'stack') => {
    setValue('mode', next, { shouldDirty: true })
    if (next === 'stack' && form.getValues('sleeves').length === 0) {
      setValue('sleeves', [
        {
          strategy: strategy.id,
          params: { ...form.getValues('params') },
          target,
          universe,
          universe_version: universeVersion,
          symbols: symbolsText,
        },
      ])
    }
  }

  const loadRunPreset = (id: string) => {
    const preset = runPresets.find((x) => x.id === id)
    if (!preset) return
    const next = applyRunPreset(form.getValues(), preset)
    const withParams = {
      ...next,
      sleeves: next.sleeves.map((sl) => ({
        ...sl,
        params: { ...(strategies.find((x) => x.id === sl.strategy)?.default_params ?? {}), ...sl.params },
      })),
      overlays: next.overlays.map((o) => ({
        ...o,
        params: { ...(overlayCatalog.find((c) => c.id === o.id)?.default_params ?? {}), ...o.params },
      })),
    }
    form.reset(withParams, { keepDefaultValues: true })
  }

  const frictionless = ['commission_bps', 'commission_min', 'half_spread_bps', 'impact_k'].every((k) => Number(execution[k] ?? 0) === 0)

  const chooseStrategy = (id: string) => {
    const next = strategies.find((s) => s.id === id)
    if (!next) return
    setValue('strategy', id, { shouldDirty: true })
    setValue('params', { ...next.default_params }, { shouldDirty: true })
    form.clearErrors('params')
  }

  const applyPreset = (preset: Preset) => {
    const range = presetRange(preset, latest, earliest, vault)
    form.clearErrors(['start', 'end'])
    setValue('start', range.start, { shouldDirty: true })
    setValue('end', range.end, { shouldDirty: true })
  }

  const onSubmit = async (values: LabValues) => {
    setFormErrors([])
    try {
      const response = await create.mutateAsync({ data: toRunRequest(values) })
      if (response.status === 202) {
        setJobId(response.data.job_id)
        sessionStorage.setItem(JOB_KEY, response.data.job_id)
        return
      }
      const isField = (path: string) =>
        TOP_LEVEL_FIELDS.has(path) ||
        /^sleeves\.\d+\.(universe|symbols)$/.test(path) ||
        (path.startsWith('params.') && paramSpecs.some((s) => `params.${s.name}` === path)) ||
        (path.startsWith('execution.') && executionSpecs.some((s) => `execution.${s.name}` === path))
      const mapped = mapProblem(response.data, isField)
      for (const [path, message] of Object.entries(mapped.fields)) {
        const field = path === 'symbols' && values.target === 'universe' ? 'universe' : path
        setError(field as keyof LabValues, { type: 'server', message })
      }
      setFormErrors(mapped.form)
    } catch {
      setFormErrors(['The API could not be reached. Is it running?'])
    }
  }

  const error = (name: keyof LabValues) => formState.errors[name]?.message as string | undefined
  const endProblem = error('end') ?? vaultWarning
  const byFamily = new Map<string, StrategyOut[]>()
  for (const s of strategies) byFamily.set(s.family, [...(byFamily.get(s.family) ?? []), s])

  return (
    <FormProvider {...form}>
      <form id="lab-form" noValidate onSubmit={handleSubmit(onSubmit)} className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="grid gap-4">
          {clonedFrom && (
            <Alert>
              <AlertTitle>Cloned from run {clonedFrom}</AlertTitle>
              <AlertDescription>
                Every field holds that run's configuration. Change anything, then run: it becomes a new trial.
              </AlertDescription>
            </Alert>
          )}

          <Card>
            <CardHeader>
              <CardTitle>Strategy</CardTitle>
              <CardDescription>{stack ? 'Several strategies (sleeves), each on its own symbols, combined by the overlays.' : strategy.summary}</CardDescription>
            </CardHeader>
            <CardContent className="grid gap-4">
              <div className="flex flex-wrap items-center gap-2">
                <div className="flex gap-2" role="radiogroup" aria-label="Run type">
                  {(['single', 'stack'] as const).map((m) => (
                    <Button key={m} type="button" role="radio" aria-checked={mode === m} variant={mode === m ? 'secondary' : 'ghost'} size="sm" onClick={() => setMode(m)}>
                      {m === 'single' ? 'Single strategy' : 'Stack'}
                    </Button>
                  ))}
                </div>
                {runPresets.map((preset) => (
                  <Button key={preset.id} type="button" variant="outline" size="sm" className="ml-auto" title={preset.summary} onClick={() => loadRunPreset(preset.id)}>
                    <Sparkles className="size-4" aria-hidden /> {preset.name}
                  </Button>
                ))}
              </div>
              {stack ? (
                <SleevesBuilder strategies={strategies} universes={universes} />
              ) : (
              <>
              <div className="grid gap-1.5">
                <Label htmlFor="strategy">Strategy</Label>
                <Select value={strategyId} onValueChange={chooseStrategy}>
                  <SelectTrigger id="strategy" className="w-full sm:w-80">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {[...byFamily.entries()].map(([fam, items]) => (
                      <SelectGroup key={fam}>
                        <SelectLabel>{FAMILY_LABEL[fam] ?? fam}</SelectLabel>
                        {items.map((s) => (
                          <SelectItem key={s.id} value={s.id}>
                            {s.name}
                          </SelectItem>
                        ))}
                      </SelectGroup>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <details className="rounded-md border bg-muted/30 px-3 py-2 text-sm">
                <summary className="cursor-pointer font-medium">Why it should work</summary>
                <div className="mt-2 grid gap-2 text-muted-foreground">
                  {strategy.rationale_md.split(/\n\s*\n/).map((p, i) => (
                    <p key={i}>{p}</p>
                  ))}
                  {strategy.references.length > 0 && (
                    <ul className="list-disc pl-5 text-xs">
                      {strategy.references.map((r) => (
                        <li key={r.title}>
                          {r.authors} ({r.year}).{' '}
                          {r.link ? (
                            <a href={r.link} target="_blank" rel="noreferrer" className="underline">
                              {r.title}
                            </a>
                          ) : (
                            r.title
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </details>
              <div>
                <h3 className="mb-2 text-sm font-medium">Parameters</h3>
                <SchemaFields specs={paramSpecs} prefix="params" />
              </div>
              </>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                <Layers className="size-4" aria-hidden /> Overlays
              </CardTitle>
              <CardDescription>Transforms of the targets, in order: each-sleeve overlays (regime gate, stops), the ensemble, then portfolio overlays (drawdown brake, vol target, caps).</CardDescription>
            </CardHeader>
            <CardContent className="grid gap-3">
              <OverlayBuilder catalog={overlayCatalog} />
              {leverage != null && leverage > 1 && (
                <p className="text-xs text-muted-foreground" role="note">
                  Leverage: the vol target may lift gross exposure to {leverage}x. Borrowed cash pays the cash rate plus the margin spread, shown as
                  margin interest in the costs.
                </p>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Universe and period</CardTitle>
            </CardHeader>
            <CardContent className="grid gap-4">
              {stack ? (
                <p className="text-sm text-muted-foreground">A stack takes its symbols from its sleeves.</p>
              ) : (
              <>
              <div className="flex gap-2" role="radiogroup" aria-label="Symbols from">
                {(['universe', 'symbols'] as const).map((t) => (
                  <Button
                    key={t}
                    type="button"
                    role="radio"
                    aria-checked={target === t}
                    variant={target === t ? 'secondary' : 'ghost'}
                    size="sm"
                    onClick={() => {
                      setValue('target', t, { shouldDirty: true })
                      setValue('acknowledged_quality_errors', [])
                    }}
                  >
                    {t === 'universe' ? 'Universe' : 'Symbol list'}
                  </Button>
                ))}
              </div>
              {target === 'universe' ? (
                <div className="grid gap-1.5">
                  <Label htmlFor="universe">Universe</Label>
                  <Select
                    value={universe}
                    onValueChange={(v) => {
                      setValue('universe', v, { shouldDirty: true })
                      setValue('universe_version', null)
                      setValue('acknowledged_quality_errors', [])
                    }}
                  >
                    <SelectTrigger id="universe" className="w-full sm:w-80" aria-invalid={error('universe') ? true : undefined}>
                      <SelectValue placeholder="Pick a universe" />
                    </SelectTrigger>
                    <SelectContent>
                      {universes.map((u) => (
                        <SelectItem key={u.name} value={u.name}>
                          {u.name} · {u.symbols.length} symbols
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <p className="text-xs text-muted-foreground">
                    {universeVersion ? `Pinned to version ${universeVersion} (as in the cloned run).` : 'Latest version, pinned on submission.'}{' '}
                    {universes.find((u) => u.name === universe)?.survivorship_warning}
                  </p>
                  {error('universe') && <p role="alert" className="text-xs text-destructive">{error('universe')}</p>}
                </div>
              ) : (
                <div className="grid gap-1.5">
                  <Label htmlFor="symbols">Symbols</Label>
                  <Textarea id="symbols" rows={2} placeholder="SPY, TLT, GLD" className="font-mono" {...register('symbols')} />
                  <p className="text-xs text-muted-foreground">Separated by commas or spaces. Every symbol must be ingested on the Data page.</p>
                  {error('symbols') && <p role="alert" className="text-xs text-destructive">{error('symbols')}</p>}
                </div>
              )}
              </>
              )}

              {qualityErrors.length > 0 && (
                <Alert variant="destructive">
                  <AlertTitle>Data-quality errors</AlertTitle>
                  <AlertDescription>
                    <p>These symbols are excluded from the run unless you accept their errors:</p>
                    <Controller
                      control={control}
                      name="acknowledged_quality_errors"
                      render={({ field }) => (
                        <div className="mt-2 grid gap-1">
                          {qualityErrors.map((r) => (
                            <label key={r.symbol} className="flex items-center gap-2 text-sm">
                              <input
                                type="checkbox"
                                className="size-4"
                                checked={field.value.includes(r.symbol)}
                                onChange={(e) =>
                                  field.onChange(e.target.checked ? [...field.value, r.symbol] : field.value.filter((s) => s !== r.symbol))
                                }
                              />
                              Keep {r.symbol} ({r.checks.filter((c) => c.status === 'error').map((c) => c.label).join(', ')})
                            </label>
                          ))}
                        </div>
                      )}
                    />
                  </AlertDescription>
                </Alert>
              )}

              <div className="grid gap-4 sm:grid-cols-2">
                <div className="grid gap-1.5">
                  <Label htmlFor="start">Start</Label>
                  <Input id="start" type="date" aria-invalid={error('start') ? true : undefined} {...register('start')} />
                  {error('start') && <p role="alert" className="text-xs text-destructive">{error('start')}</p>}
                </div>
                <div className="grid gap-1.5">
                  <Label htmlFor="end">End</Label>
                  <Input
                    id="end"
                    type="date"
                    aria-invalid={endProblem ? true : undefined}
                    aria-describedby={endProblem ? 'end-problem' : undefined}
                    {...register('end')}
                  />
                  {endProblem && <p id="end-problem" role="alert" className="text-xs text-destructive">{endProblem}</p>}
                </div>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {(['5y', '10y', 'max', 'ytd'] as const).map((p) => (
                  <Button key={p} type="button" variant="outline" size="sm" onClick={() => applyPreset(p)}>
                    {p === 'max' ? 'Max available' : p === 'ytd' ? 'YTD' : `Last ${p.replace('y', ' years')}`}
                  </Button>
                ))}
                <VaultNote vault={vault} loading={vaultLoading} />
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Capital, benchmark and prices</CardTitle>
            </CardHeader>
            <CardContent className="grid gap-4 sm:grid-cols-3">
              <div className="grid gap-1.5">
                <Label htmlFor="initial_capital">Initial capital</Label>
                <Input id="initial_capital" type="number" step="any" className="font-mono tabular-nums" {...register('initial_capital', { valueAsNumber: true })} />
                {error('initial_capital') && <p role="alert" className="text-xs text-destructive">{error('initial_capital')}</p>}
              </div>
              <div className="grid gap-1.5">
                <Label htmlFor="benchmark">Benchmark</Label>
                <Input id="benchmark" className="font-mono uppercase" placeholder="none" {...register('benchmark')} />
                <p className="text-xs text-muted-foreground">Bought and held with the same costs. Empty for none.</p>
                {error('benchmark') && <p role="alert" className="text-xs text-destructive">{error('benchmark')}</p>}
              </div>
              <div className="grid gap-1.5">
                <Label htmlFor="price_basis">Price basis</Label>
                <Controller
                  control={control}
                  name="price_basis"
                  render={({ field }) => (
                    <Select value={field.value} onValueChange={field.onChange}>
                      <SelectTrigger id="price_basis" className="w-full">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="adjusted">Adjusted (research)</SelectItem>
                        <SelectItem value="raw_with_actions">Raw + dividends as cash</SelectItem>
                      </SelectContent>
                    </Select>
                  )}
                />
              </div>
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="flex items-center gap-2">
                Costs and execution
                {frictionless && <Badge variant="destructive">Frictionless: results will be optimistic</Badge>}
              </CardTitle>
              <CardDescription>Defaults come from the settings. Costs are on by default.</CardDescription>
            </CardHeader>
            <CardContent className="grid gap-3">
              {shortingHint && (
                <p className="text-xs text-muted-foreground" role="note">
                  {shortingStrategies.map((x) => x.name).join(', ')} can short. Shorting is off: short targets are set to zero, and strategies that need it
                  (pairs, long-short settings) are refused. Turn on “Allow short” to use it.
                </p>
              )}
              <SchemaFields specs={executionSpecs} prefix="execution" optionLabels={FILL_LABELS} />
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle>Engine</CardTitle>
              <CardDescription>Every engine honours the same execution model; parity tests compare them.</CardDescription>
            </CardHeader>
            <CardContent className="grid gap-4 sm:grid-cols-[1fr_10rem]">
              <div className="grid content-start gap-2">
                <Controller
                  control={control}
                  name="engine"
                  render={({ field }) => (
                    <RadioGroup.Root className="flex flex-wrap items-start gap-4" aria-label="Engine" value={field.value} onValueChange={field.onChange}>
                      {defaults.engines.map((e) => {
                        const parity = e.parity?.[stack ? STACK : strategyId]
                        const parityId = `engine-${e.name}-parity`
                        const noteId = `engine-${e.name}-note`
                        return (
                          <div key={e.name} className="grid justify-items-start gap-1">
                            <div className="flex items-center gap-1.5">
                              <RadioGroup.Item value={e.name} disabled={!e.available} asChild>
                                <Button
                                  type="button"
                                  variant={field.value === e.name ? 'secondary' : 'outline'}
                                  size="sm"
                                  aria-describedby={[parity && parityId, e.note && noteId].filter(Boolean).join(' ') || undefined}
                                >
                                  {e.label}
                                </Button>
                              </RadioGroup.Item>
                              {parity && <ParityBadge id={parityId} parity={parity} />}
                            </div>
                            {e.note && (
                              <p id={noteId} className="text-xs text-muted-foreground">
                                {e.note}
                              </p>
                            )}
                          </div>
                        )
                      })}
                    </RadioGroup.Root>
                  )}
                />
                {error('engine') ? (
                  <p role="alert" className="text-xs text-destructive">
                    {error('engine')}
                  </p>
                ) : (
                  brokenLimits.length > 0 && (
                    <p role="status" className="text-xs text-destructive">
                      {chosenEngine?.label} cannot run these settings ({brokenLimits.join(', ').toLowerCase()}): change them or choose the Reference engine.
                    </p>
                  )
                )}
              </div>
              <div className="grid gap-1.5">
                <Label htmlFor="seed">Seed</Label>
                <Input id="seed" type="number" step={1} className="font-mono tabular-nums" {...register('seed', { valueAsNumber: true })} />
                {error('seed') && <p role="alert" className="text-xs text-destructive">{error('seed')}</p>}
              </div>
            </CardContent>
          </Card>
        </div>

        <aside className="grid gap-4 lg:sticky lg:top-4">
          <Card>
            <CardHeader>
              <CardTitle>This run</CardTitle>
              <CardDescription>
                Research family <span className="font-mono">{family ?? '—'}</span>
              </CardDescription>
            </CardHeader>
            <CardContent className="grid gap-3 text-sm">
              <p aria-live="polite">
                {nextTrial == null ? (
                  'Trial count unavailable.'
                ) : (
                  <>
                    This will be <strong>trial #{nextTrial}</strong> in its family.{' '}
                    <span className="text-muted-foreground">
                      Every configuration you try raises the odds that the best one looks good by luck; the count is shown with each Sharpe.
                    </span>
                  </>
                )}
              </p>
              {formErrors.length > 0 && (
                <Alert variant="destructive">
                  <AlertTitle>The API rejected the run</AlertTitle>
                  <AlertDescription>
                    <ul className="list-disc pl-4">
                      {formErrors.map((m) => (
                        <li key={m}>{m}</li>
                      ))}
                    </ul>
                  </AlertDescription>
                </Alert>
              )}
              {Object.keys(formState.errors).length > 0 && formErrors.length === 0 && (
                <p role="alert" className="text-xs text-destructive">
                  Some fields need attention.
                </p>
              )}
              <Button type="submit" form="lab-form" size="lg" disabled={formState.isSubmitting}>
                <Play className="size-4" aria-hidden /> {formState.isSubmitting ? 'Submitting…' : 'Run backtest'}
              </Button>
            </CardContent>
          </Card>
          {jobId && (
            <JobCard
              jobId={jobId}
              logClassName="h-28"
              onDismiss={() => {
                setJobId(null)
                sessionStorage.removeItem(JOB_KEY)
              }}
            />
          )}
        </aside>

        <section className="grid gap-2 lg:col-span-2" aria-label="Recent runs">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-medium">Recent runs</h2>
            <div className="flex items-center gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={compare.length < 2}
                onClick={() => navigate(`/compare?runs=${compare.join(',')}`)}
              >
                Compare {compare.length > 0 ? `(${compare.length})` : ''}
              </Button>
              <Button type="button" variant="ghost" size="sm" asChild>
                <Link to="/compare">All runs</Link>
              </Button>
            </div>
          </div>
          <RunsTable
            pageSize={5}
            label="Recent runs"
            selected={compare}
            onToggle={(id) => setCompare((c) => (c.includes(id) ? c.filter((x) => x !== id) : [...c, id]))}
          />
        </section>
      </form>
    </FormProvider>
  )
}

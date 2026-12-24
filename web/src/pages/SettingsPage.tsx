import { useGetSettings } from '@/api/generated/endpoints/settings/settings'
import { PageHeader } from '@/components/PageHeader'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Skeleton } from '@/components/ui/skeleton'
import { SectionForm, type SettingsField } from '@/features/settings/SectionForm'
import { VaultSection } from '@/features/vault/VaultSection'
import { type Theme, setTheme, useTheme } from '@/lib/theme'

const SCHEDULE_FIELDS: SettingsField[] = [
  { name: 'timezone', label: 'Time zone', kind: 'text', unit: 'IANA name, e.g. Europe/Paris' },
  { name: 'us_session_run_time', label: 'US session run time', kind: 'time', unit: 'XNYS and XNAS, in the time zone above' },
  { name: 'euronext_session_run_time', label: 'Euronext session run time', kind: 'time', unit: 'XPAR, in the time zone above' },
]

const COST_FIELDS: SettingsField[] = [
  { name: 'commission_bps', label: 'Commission', kind: 'number', unit: 'Basis points of traded notional (5 bps = 0.05 %)' },
  { name: 'commission_min_usd', label: 'Minimum commission', kind: 'number', unit: 'USD per order' },
  { name: 'half_spread_bps', label: 'Half spread', kind: 'number', unit: 'Basis points lost against the mid price on each fill' },
  { name: 'impact_k', label: 'Market impact coefficient', kind: 'number', unit: 'No unit; 0 turns impact off' },
  { name: 'rebalance_band', label: 'Rebalance band', kind: 'number', unit: 'Fraction of equity, 0 to 1 (0.02 = 2 %)' },
  { name: 'borrow_cost_bps_per_year', label: 'Borrow cost', kind: 'number', unit: 'Basis points per year on shorted value' },
]

const FEATURE_FIELDS: SettingsField[] = [
  { name: 'ai', label: 'AI features', kind: 'checkbox' },
  { name: 'experimental_strategies', label: 'Experimental strategies', kind: 'checkbox' },
]

/** The theme is a browser preference, not an API setting: it applies at once. */
function ThemeCard() {
  const { theme } = useTheme()
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>Appearance</h2>
        </CardTitle>
        <CardDescription>Stored in this browser and applied at once.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-1.5">
        <Label htmlFor="settings-theme">Theme</Label>
        <Select value={theme} onValueChange={(next) => setTheme(next as Theme)}>
          <SelectTrigger id="settings-theme" className="w-56">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="dark">Dark</SelectItem>
            <SelectItem value="light">Light</SelectItem>
          </SelectContent>
        </Select>
      </CardContent>
    </Card>
  )
}

function ApiSections() {
  const { data: response, isPending } = useGetSettings()
  if (isPending) return <Skeleton className="h-64 w-full" aria-label="Loading settings" />
  if (response?.status !== 200) {
    return (
      <Alert variant="destructive">
        <AlertTitle>Settings could not be loaded</AlertTitle>
        <AlertDescription>{response?.data.detail ?? 'Check that the API is running, then reload the page.'}</AlertDescription>
      </Alert>
    )
  }
  const data = response.data
  return (
    <>
      <p className="text-sm text-muted-foreground">
        Saving a section stores all of its values as overrides. They then win over config/settings.yaml and cannot be removed here.
      </p>
      <SectionForm
        section="schedule"
        title="Schedule"
        description="When the daily paper session runs."
        fields={SCHEDULE_FIELDS}
        data={data}
      />
      <SectionForm section="costs" title="Cost defaults" description="Trading frictions applied unless overridden." fields={COST_FIELDS} data={data}>
        {data.notes?.map((note) => (
          <Alert key={note}>
            <AlertDescription>{note}</AlertDescription>
          </Alert>
        ))}
      </SectionForm>
      <SectionForm section="features" title="Feature flags" description="Optional parts of the app." fields={FEATURE_FIELDS} data={data} />
      <VaultSection data={data} />
    </>
  )
}

export function SettingsPage() {
  return (
    <>
      <PageHeader title="Settings" description="Schedule, cost defaults, feature flags, the vault and theme." />
      <div className="max-w-2xl space-y-4">
        <ApiSections />
        <ThemeCard />
      </div>
    </>
  )
}

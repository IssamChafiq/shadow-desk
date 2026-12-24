import { useSearchParams } from 'react-router'

import { PageHeader } from '@/components/PageHeader'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { SweepsPanel } from '@/features/sweeps/SweepsPanel'
import { WalkForwardPanel } from '@/features/walkforward/WalkForwardPanel'

/** Parameter sweeps and walk-forward studies. The tab lives in the URL. */
export function SweepsPage() {
  const [searchParams, setSearchParams] = useSearchParams()
  // Sweeps is the default, so only the walk-forward tab is named in the URL.
  const tab = searchParams.get('tab') === 'walk-forward' ? 'walk-forward' : 'sweeps'

  const selectTab = (value: string) =>
    setSearchParams(
      (params) => {
        if (value === 'sweeps') params.delete('tab')
        else params.set('tab', value)
        // A study belongs to the panel being left; the base run (?run=) serves both.
        params.delete('study')
        return params
      },
      { replace: true },
    )

  return (
    <>
      <PageHeader title="Sweeps &amp; walk-forward" description="Test how robust a strategy is to its parameters and to time." />
      <Tabs value={tab} onValueChange={selectTab}>
        <TabsList>
          <TabsTrigger value="sweeps">Sweeps</TabsTrigger>
          <TabsTrigger value="walk-forward">Walk-forward</TabsTrigger>
        </TabsList>
        <TabsContent value="sweeps" className="mt-4">
          <SweepsPanel />
        </TabsContent>
        <TabsContent value="walk-forward" className="mt-4">
          <WalkForwardPanel />
        </TabsContent>
      </Tabs>
    </>
  )
}

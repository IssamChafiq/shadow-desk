import { useGetRunDefaults } from '@/api/generated/endpoints/runs/runs'

/**
 * The display name of an engine, as the API serves it to the Lab (the only list of labels).
 * The engine id stands in until the list has loaded. ``enabled: false`` skips the request,
 * for views that have no engine to name.
 */
export function useEngineLabel({ enabled = true }: { enabled?: boolean } = {}): (engine: string) => string {
  const { data } = useGetRunDefaults({ query: { enabled } })
  const engines = data?.status === 200 ? data.data.engines : []
  return (engine) => engines.find((e) => e.name === engine)?.label ?? engine
}

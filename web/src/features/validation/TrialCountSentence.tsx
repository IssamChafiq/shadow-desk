import { useGetTrials } from '@/api/generated/endpoints/runs/runs'
import { formatInteger } from '@/lib/format'

/** Said before a study runs: every point is a trial, and more trials make the best one look better by luck. */
export function TrialCountSentence({ points, family }: { points: number; family: string | null }) {
  const query = useGetTrials(family ?? '', { query: { enabled: family !== null } })
  const added = `Adds ${formatInteger(points)} ${points === 1 ? 'trial' : 'trials'}`
  let text: string
  if (points <= 0) text = 'Choose values to see how many trials this adds.'
  else if (family === null) text = `${added} to its research family.`
  else if (query.data?.status === 200) text = `${added} to this family (now ${formatInteger(query.data.data.trial_count)}).`
  else if (query.isError || query.data) text = `${added} to this family (current count unavailable).`
  else text = `${added} to this family (loading the current count…).`
  return <p className="text-sm text-muted-foreground">{text}</p>
}

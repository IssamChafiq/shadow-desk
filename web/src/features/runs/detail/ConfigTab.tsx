import { Copy, FlaskConical, RotateCcw, Send } from 'lucide-react'
import { useState } from 'react'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'

import { useCreateRun } from '@/api/generated/endpoints/runs/runs'
import type { RunDetail } from '@/api/generated/model'
import { Button } from '@/components/ui/button'
import { JobCard } from '@/features/jobs/JobCard'
import { PromoteDialog } from '@/features/runs/PromoteDialog'
import { rerunRequest } from '@/features/runs/rerun'

/** Frozen config, hashes and the actions on a run: Re-run, Clone to Lab, Promote to paper. */
export function ConfigTab({ run }: { run: RunDetail }) {
  const navigate = useNavigate()
  const create = useCreateRun()
  const [jobId, setJobId] = useState<string | null>(null)
  const [promoting, setPromoting] = useState(false)
  const json = JSON.stringify(run.config, null, 2)

  const rerun = async () => {
    const response = await create.mutateAsync({ data: rerunRequest(run) })
    if (response.status === 202) setJobId(response.data.job_id)
    else toast.error('The run could not be re-submitted', { description: response.data.detail ?? response.data.title })
  }

  return (
    <div className="grid gap-4">
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="outline" size="sm" onClick={() => void navigator.clipboard.writeText(json).then(() => toast.success('Config copied'))}>
          <Copy className="size-4" aria-hidden /> Copy as JSON
        </Button>
        <Button variant="outline" size="sm" disabled={create.isPending} onClick={() => void rerun()}>
          <RotateCcw className="size-4" aria-hidden /> Re-run
        </Button>
        <Button variant="outline" size="sm" onClick={() => navigate(`/lab?from=${run.run_id}`)}>
          <FlaskConical className="size-4" aria-hidden /> Clone to Lab
        </Button>
        <Button variant="outline" size="sm" onClick={() => setPromoting(true)}>
          <Send className="size-4" aria-hidden /> Promote to paper
        </Button>
      </div>
      <PromoteDialog run={run} open={promoting} onOpenChange={setPromoting} />
      <p className="text-xs text-muted-foreground">Re-running the same config adds a trial to its family: the count stays honest.</p>
      {jobId && <JobCard jobId={jobId} logClassName="h-24" onDismiss={() => setJobId(null)} />}
      <dl className="grid gap-1 text-xs sm:grid-cols-[10rem_1fr]">
        <dt className="text-muted-foreground">Config hash</dt>
        <dd className="font-mono break-all">{run.config_hash}</dd>
        <dt className="text-muted-foreground">Data snapshot hash</dt>
        <dd className="font-mono break-all">{run.data_snapshot_hash}</dd>
        <dt className="text-muted-foreground">App version</dt>
        <dd className="font-mono">{run.app_version}</dd>
        <dt className="text-muted-foreground">Duration</dt>
        <dd className="font-mono">{run.duration_s.toFixed(1)} s</dd>
      </dl>
      <pre aria-label="Run config" className="max-h-[32rem] overflow-auto rounded-md border bg-muted/30 p-3 font-mono text-xs">
        {json}
      </pre>
    </div>
  )
}

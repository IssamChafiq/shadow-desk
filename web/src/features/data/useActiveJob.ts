import { useState } from 'react'

const STORAGE_KEY = 'shadowdesk.data.activeJob'
/** The data job being watched, kept across navigation so leaving the page never loses it. */
export function useActiveJob() {
  const [jobId, setJobId] = useState<string | null>(() => sessionStorage.getItem(STORAGE_KEY))
  const update = (id: string | null) => {
    if (id) sessionStorage.setItem(STORAGE_KEY, id)
    else sessionStorage.removeItem(STORAGE_KEY)
    setJobId(id)
  }
  return [jobId, update] as const
}

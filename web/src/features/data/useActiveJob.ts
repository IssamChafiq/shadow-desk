import { useState } from 'react'

const STORAGE_KEY = 'shadowdesk.data.activeJob'
/** The job a page is watching, kept across navigation so leaving the page never loses it. */
export function useActiveJob(storageKey = STORAGE_KEY) {
  const [jobId, setJobId] = useState<string | null>(() => sessionStorage.getItem(storageKey))
  const update = (id: string | null) => {
    if (id) sessionStorage.setItem(storageKey, id)
    else sessionStorage.removeItem(storageKey)
    setJobId(id)
  }
  return [jobId, update] as const
}

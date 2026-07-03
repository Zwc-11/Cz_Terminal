import { useEffect, useState } from 'react'
import { fetchRunStatusAtUrl } from '../api/client'

const normalizeRunUrl = (backendUrl) => {
  if (!backendUrl) {
    return ''
  }
  const trimmed = backendUrl.replace(/\/+$/, '')
  return `${trimmed}/runs/status`
}

export default function useRunStatus(backendUrl) {
  const [status, setStatus] = useState({
    active: false,
    id: '---',
    progress: 0,
    eventsPerSec: 0
  })

  useEffect(() => {
    const runUrl = normalizeRunUrl(backendUrl)
    if (!runUrl) {
      setStatus((prev) => ({ ...prev, active: false }))
      return
    }
    let cancelled = false

    const poll = async () => {
      try {
        const payload = await fetchRunStatusAtUrl(runUrl)
        if (cancelled) {
          return
        }
        setStatus({
          active: Boolean(payload.active ?? false),
          id: payload.id ?? 'RUN-001',
          progress: Number(payload.progress ?? 0),
          eventsPerSec: Number(payload.eventsPerSec ?? 0)
        })
      } catch {
        if (!cancelled) {
          setStatus((prev) => ({ ...prev, active: false }))
        }
      }
    }

    poll()
    const id = setInterval(poll, 3000)
    return () => {
      cancelled = true
      clearInterval(id)
    }
  }, [backendUrl])

  return status
}

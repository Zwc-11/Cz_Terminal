import { useEffect, useState } from 'react'
import { fetchHealthAtUrl } from '../api/client'

const normalizePingUrl = (backendUrl) => {
  if (!backendUrl) {
    return ''
  }
  const trimmed = backendUrl.replace(/\/+$/, '')
  const lower = trimmed.toLowerCase()
  if (lower.endsWith('/health') || lower.endsWith('/ping') || lower.endsWith('/status')) {
    return trimmed
  }
  return `${trimmed}/health`
}

export default function useBackendStatus(backendUrl) {
  const [status, setStatus] = useState({
    ok: false,
    latencyMs: null,
    lastChecked: null
  })

  useEffect(() => {
    const pingUrl = normalizePingUrl(backendUrl)
    if (!pingUrl) {
      setStatus({ ok: false, latencyMs: null, lastChecked: new Date() })
      return
    }
    let cancelled = false

    const ping = async () => {
      const start = performance.now()
      try {
        await fetchHealthAtUrl(pingUrl)
        const latency = Math.round(performance.now() - start)
        if (!cancelled) {
          setStatus({ ok: true, latencyMs: latency, lastChecked: new Date() })
        }
      } catch {
        if (!cancelled) {
          setStatus({ ok: false, latencyMs: null, lastChecked: new Date() })
        }
      }
    }

    ping()
    const id = setInterval(ping, 3000)
    return () => {
      cancelled = true
      clearInterval(id)
    }
  }, [backendUrl])

  return status
}

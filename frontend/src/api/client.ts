import {
  API_VERSION,
  blotterSchema,
  equitySchema,
  footprintSchema,
  healthSchema,
  marketBarsSchema,
  metricsSchema,
  optimizeRunSchema,
  optimizationSchema,
  positionsSchema,
  replayResultsSchema,
  runIdSchema,
  runStatusSchema,
  signalsSchema,
  strategyParamsSchema,
  strategyParseSchema,
  strategyRunSchema,
  tradesSchema
} from './schemas'
import { emitLog } from '../utils/logging'

let baseUrl = ''

export function setApiBaseUrl(url) {
  baseUrl = url ? url.replace(/\/+$/, '') : ''
}

export function getApiBaseUrl() {
  return baseUrl
}

export function buildApiUrl(path) {
  if (!baseUrl) {
    return ''
  }
  return `${baseUrl}${path}`
}

export function buildWsUrl(path) {
  if (!baseUrl) {
    return ''
  }
  const url = new URL(baseUrl)
  const protocol = url.protocol === 'https:' ? 'wss:' : 'ws:'
  return `${protocol}//${url.host}${path}`
}

const formatZodError = (error) => {
  const issue = error?.issues?.[0]
  if (!issue) {
    return 'Invalid API response'
  }
  const path = issue.path?.length ? `${issue.path.join('.')} ` : ''
  return `${path}${issue.message}`
}

const isVersionMismatch = (error) => {
  const issues = error?.issues
  if (!issues || issues.length === 0) {
    return false
  }
  return issues.every(
    (issue) =>
      issue?.path?.length === 1 &&
      issue.path[0] === 'version' &&
      issue.code === 'invalid_literal'
  )
}

async function requestJsonAbsolute(url, options = {}) {
  const method = options?.method || 'GET'
  const startedAt = typeof performance !== 'undefined' ? performance.now() : Date.now()
  emitLog('debug', 'api request', { method, url })
  const response = await fetch(url, {
    headers: {
      'Content-Type': 'application/json',
      ...(options.headers || {})
    },
    ...options
  })
  if (!response.ok) {
    const text = await response.text()
    emitLog('error', 'api response error', {
      method,
      url,
      status: response.status,
      body: text || undefined
    })
    throw new Error(text || `Request failed (${response.status})`)
  }
  if (response.status === 204) {
    emitLog('debug', 'api response', {
      method,
      url,
      status: response.status,
      ms: (typeof performance !== 'undefined' ? performance.now() : Date.now()) - startedAt
    })
    return null
  }
  const payload = await response.json()
  emitLog('debug', 'api response', {
    method,
    url,
    status: response.status,
    ms: (typeof performance !== 'undefined' ? performance.now() : Date.now()) - startedAt
  })
  return payload
}

async function requestJson(path, options = {}) {
  const url = buildApiUrl(path)
  if (!url) {
    throw new Error('Backend URL is not configured')
  }
  return requestJsonAbsolute(url, options)
}

async function requestApi(path, schema, options = {}) {
  const payload = await requestJson(path, options)
  let parsed = schema.safeParse(payload)
  if (!parsed.success && payload && typeof payload === 'object' && isVersionMismatch(parsed.error)) {
    const candidate = { ...payload, version: API_VERSION }
    const coerced = schema.safeParse(candidate)
    if (coerced.success) {
      console.warn(`[api] Version mismatch for ${path}, expected ${API_VERSION}`)
      emitLog('warn', 'api version mismatch', { path, expected: API_VERSION })
      parsed = coerced
    }
  }
  if (!parsed.success) {
    emitLog('error', 'api schema error', { path, error: formatZodError(parsed.error) })
    throw new Error(formatZodError(parsed.error))
  }
  return parsed.data
}

export async function fetchHealth() {
  const response = await requestApi('/health', healthSchema)
  return response.data
}

export async function fetchHealthAtUrl(url) {
  if (!url) {
    throw new Error('Backend URL is not configured')
  }
  const payload = await requestJsonAbsolute(url, { cache: 'no-store' })
  const parsed = healthSchema.safeParse(payload)
  if (!parsed.success) {
    throw new Error(formatZodError(parsed.error))
  }
  return parsed.data.data
}

export async function fetchRunStatus() {
  const response = await requestApi('/runs/status', runStatusSchema)
  return response.data
}

export async function fetchRunStatusAtUrl(url) {
  if (!url) {
    throw new Error('Backend URL is not configured')
  }
  const payload = await requestJsonAbsolute(url, { cache: 'no-store' })
  const parsed = runStatusSchema.safeParse(payload)
  if (!parsed.success) {
    throw new Error(formatZodError(parsed.error))
  }
  return parsed.data.data
}

export async function fetchMarketBars({ symbol, start, end, tf }) {
  const params = new URLSearchParams()
  params.set('symbol', symbol)
  params.set('tf', tf)
  if (start) {
    params.set('start', start)
  }
  if (end) {
    params.set('end', end)
  }
  const response = await requestApi(`/market/bars?${params.toString()}`, marketBarsSchema)
  return response.data
}

export async function postRun(payload) {
  const response = await requestApi('/runs', runIdSchema, {
    method: 'POST',
    body: JSON.stringify(payload)
  })
  return response.data
}

export async function postReplayRun(payload) {
  const response = await requestApi('/replay/run', runIdSchema, {
    method: 'POST',
    body: JSON.stringify(payload)
  })
  return response.data
}

export async function postReplayAbort(runId) {
  const response = await requestApi('/replay/abort', healthSchema, {
    method: 'POST',
    body: JSON.stringify({ run_id: runId })
  })
  return response.data
}

export function buildReplayStreamUrl(runId) {
  const url = buildApiUrl('/replay/stream')
  if (!url) {
    return ''
  }
  const params = new URLSearchParams({ run_id: runId })
  return `${url}?${params.toString()}`
}

export async function fetchReplayResults(runId) {
  const params = new URLSearchParams({ run_id: runId })
  const response = await requestApi(`/replay/results?${params.toString()}`, replayResultsSchema)
  return response.data
}

export async function postStrategyParse(payload) {
  const response = await requestApi('/api/strategy/parse', strategyParseSchema, {
    method: 'POST',
    body: JSON.stringify(payload)
  })
  return response.data
}

export async function postStrategyParams(payload, options = {}) {
  return requestApi('/api/strategy/params', strategyParamsSchema, {
    method: 'POST',
    body: JSON.stringify(payload),
    ...options
  })
}

export async function postOptimizeGrid(payload) {
  const response = await requestApi('/api/optimize/grid', optimizationSchema, {
    method: 'POST',
    body: JSON.stringify(payload)
  })
  return response.data
}

export async function streamOptimizeGrid(payload, options = {}) {
  const url = buildApiUrl('/api/optimize/grid/stream')
  if (!url) {
    throw new Error('Backend URL is not configured')
  }
  const response = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(options.headers || {})
    },
    body: JSON.stringify(payload),
    signal: options.signal
  })
  if (!response.ok) {
    const text = await response.text()
    throw new Error(text || `Request failed (${response.status})`)
  }
  return response
}

export async function streamReplaySweep(payload, options = {}) {
  const url = buildApiUrl('/sweep/run')
  if (!url) {
    throw new Error('Backend URL is not configured')
  }
  const response = await fetch(url, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(options.headers || {})
    },
    body: JSON.stringify(payload),
    signal: options.signal
  })
  if (!response.ok) {
    const text = await response.text()
    throw new Error(text || `Request failed (${response.status})`)
  }
  return response
}

export async function postOptimizeRun(payload) {
  const response = await requestApi('/api/optimize/run', optimizeRunSchema, {
    method: 'POST',
    body: JSON.stringify(payload)
  })
  return response.data
}

export async function fetchRunMetrics(runId) {
  const response = await requestApi(`/runs/${runId}/metrics`, metricsSchema)
  return response.data
}

export async function fetchRunEquity(runId) {
  const response = await requestApi(`/runs/${runId}/equity`, equitySchema)
  return response.data
}

export async function fetchRunBlotter(runId) {
  const response = await requestApi(`/runs/${runId}/blotter`, blotterSchema)
  return response.data.rows
}

export async function fetchRunTrades(runId) {
  const response = await requestApi(`/runs/${runId}/trades`, tradesSchema)
  return response.data.rows
}

export async function fetchRunPositions(runId) {
  const response = await requestApi(`/runs/${runId}/positions`, positionsSchema)
  return response.data.rows
}

export async function fetchFootprint({ symbol, ts, tf = '5m', binSize = 25 }) {
  const params = new URLSearchParams()
  params.set('symbol', symbol)
  params.set('ts', String(ts))
  params.set('tf', tf)
  params.set('bin_size', String(binSize))
  const response = await requestApi(`/market/footprint?${params.toString()}`, footprintSchema)
  return response.data
}

export async function postStrategyRun(payload, options = {}) {
  const response = await requestApi('/runs/strategy', strategyRunSchema, {
    method: 'POST',
    body: JSON.stringify(payload),
    ...options
  })
  return response.data
}

export async function fetchRunSignals(runId) {
  const response = await requestApi(`/runs/${runId}/signals`, signalsSchema)
  return response.data
}

export const LOG_STORAGE_KEY = 'bmxbt.logs.v1'
export const MAX_LOG_ENTRIES = 1500

export const LOG_LEVELS = ['debug', 'info', 'warn', 'error'] as const
export type LogLevel = (typeof LOG_LEVELS)[number]

export type LogEntry = {
  id: string
  ts: number
  level: LogLevel
  message: string
  data?: unknown
}

const safeStringify = (value: unknown) => {
  if (value === undefined) {
    return ''
  }
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

export const formatLogEntry = (entry: LogEntry | string) => {
  if (!entry) {
    return ''
  }
  if (typeof entry === 'string') {
    return entry
  }
  const timestamp = entry.ts ? new Date(entry.ts).toLocaleTimeString() : ''
  const level = entry.level ? entry.level.toUpperCase() : 'INFO'
  const data = entry.data !== undefined ? safeStringify(entry.data) : ''
  return `${timestamp} [${level}] ${entry.message}${data ? ` ${data}` : ''}`
}

export const emitLog = (level: LogLevel | string, message: string, data?: unknown) => {
  if (typeof window === 'undefined') {
    return
  }
  const target = (window as unknown as { __bmxbtLog?: (lvl: string, msg: string, extra?: unknown) => void })
  if (typeof target.__bmxbtLog === 'function') {
    target.__bmxbtLog(level, message, data)
  }
}

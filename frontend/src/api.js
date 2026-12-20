export class ApiError extends Error {
  constructor(code, message, details = [], status = 0) {
    super(message)
    this.name = 'ApiError'
    this.code = code
    this.details = details
    this.status = status
  }
}

export function query(values = {}) {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(values)) {
    if (value !== '' && value !== null && value !== undefined) params.set(key, String(value))
  }
  const result = params.toString()
  return result ? `?${result}` : ''
}

export async function api(path, options = {}) {
  let response
  try {
    response = await fetch(`/api${path}`, { ...options, headers: { 'Content-Type': 'application/json', ...options.headers } })
  } catch {
    throw new ApiError('network_error', 'Cannot reach the API. Check that the backend is running.')
  }
  let body
  try { body = await response.json() } catch { body = null }
  if (!response.ok) {
    const error = body?.error
    throw new ApiError(error?.code || 'http_error', error?.message || `Request failed (${response.status}).`, Array.isArray(error?.details) ? error.details : [], response.status)
  }
  return body
}

export function fmt(value) { return value === null || value === undefined ? 'Unknown' : Number(value).toLocaleString() }
export function rate(value) { return value === null || value === undefined ? 'Unknown' : `${(value * 100).toFixed(1)}%` }
export function runOutcome(run) {
  return ({ completed: 'Completed', partially_completed: 'Partially completed', failed: 'Failed', running: 'Running', interrupted: 'Interrupted' })[run.status] || run.status
}

import test from 'node:test'
import assert from 'node:assert/strict'
import { api, ApiError, fmt, query, runOutcome } from './api.js'

test('parses standardized API errors without exposing request credentials', async () => {
  const old = globalThis.fetch
  let requestUrl
  globalThis.fetch = async url => { requestUrl = url; return { ok: false, status: 422, json: async () => ({ error: { code: 'invalid_request', message: 'The request is not valid.', details: [{ location: 'body.limit', message: 'at most 200 records per request' }] } }) } }
  try {
    await assert.rejects(api('/ingestions'), error => error instanceof ApiError && error.code === 'invalid_request' && error.details[0].location === 'body.limit' && !JSON.stringify(error).includes('api_key'))
    assert.equal(requestUrl, '/api/ingestions')
  } finally { globalThis.fetch = old }
})

test('201 ingestion is judged by run status', () => {
  assert.equal(runOutcome({ status: 'partially_completed' }), 'Partially completed')
  assert.equal(runOutcome({ status: 'failed' }), 'Failed')
})

test('unknown citations stay unknown and filters omit empty values', () => {
  assert.equal(fmt(null), 'Unknown')
  assert.equal(fmt(0), '0')
  assert.equal(query({ institution_id: '', limit: 25 }), '?limit=25')
})

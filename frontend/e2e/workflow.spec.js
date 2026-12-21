import { test, expect } from '@playwright/test'

const saarland = { institution: { openalex_id: 'I91712215', name: 'Saarland University' } }
const munich = { institution: { openalex_id: 'I62916508', name: 'Technical University of Munich' } }
const work = { openalex_id: 'W1', title: 'Evidence study', publication_year: 2025, doi: '10.1234/example', citation_count: null, reconciliation_status: 'explained_difference', needs_review: false }
const zeroWork = { ...work, openalex_id: 'W2', title: 'Zero citation work', citation_count: 0, publication_year: 2024 }
const counters = { retrieved: 2, processed: 2, inserted: 0, updated: 0, unchanged: 2, invalid: 0, duplicates: 0, persistence_failures: 0 }
const run = { run_id: 'repeat', started_at: '2025-01-01T10:00:00Z', institution_id: munich.institution.openalex_id, year: 2025, status: 'completed', counters, reconciliation_outcomes: {}, crossref_outcomes: {}, rejections: [], source_failures: [] }

async function mockApi(page, options = {}) {
  const state = { onboarded: false, submissions: 0, evidenceRequests: 0, ...options }
  await page.route('**/api/**', async route => {
    const request = route.request()
    const url = new URL(request.url())
    const path = url.pathname.slice('/api'.length)
    const institutionId = url.searchParams.get('institution_id')
    const year = url.searchParams.get('year')
    let data
    let status = 200
    if (path === '/institutions') data = { items: state.onboarded ? [saarland, munich] : [saarland], total: state.onboarded ? 2 : 1 }
    else if (path === '/institutions/search') data = { items: [{ openalex_id: 'I62916508', name: 'Technical University of Munich', country_code: 'DE' }] }
    else if (path === '/ingestions' && request.method() === 'POST') {
      state.submissions++
      state.onboarded = true
      status = 201
      data = { institution: munich.institution, run: { ...run, counters: state.submissions === 1 ? { ...counters, inserted: 2, unchanged: 0 } : counters } }
    } else if (path === '/ingestions') data = { items: state.onboarded ? [run] : [], total: state.onboarded ? 1 : 0 }
    else if (path === '/ingestions/repeat') data = run
    else if (path === '/analytics/overview') data = { work_records: institutionId === 'I91712215' ? 1 : 2, records_with_identity_conflicts: 0, citations: { total: 0, known: 1, unknown: 1 }, publication_years: 2, first_year: 2024, last_year: 2025 }
    else if (path === '/analytics/trends') data = { years: [{ year: 2024, work_records: 1 }, { year: 2025, work_records: 1 }] }
    else if (path === '/analytics/topics') data = { topics: [] }
    else if (path === '/analytics/collaboration') data = { collaborators: [] }
    else if (path === '/analytics/quality') data = { work_records: 2, reconciled: 2, needs_review: 0, identity_conflicts: { records_flagged: 0 }, status_counts: { explained_difference: 1, match: 1 }, fields: [{ field: 'title', agreement_rate: 0.5, unresolved_rate: 0, compared: 2 }], issues: [], missing_metadata: [{ field: 'citation_count', missing: 1, rate: 0.5 }], crossref: { retrieved: 2, not_found: 0, error: 0 } }
    else if (path === '/publications') {
      let items = url.searchParams.get('needs_review') ? [] : [work, zeroWork]
      if (institutionId === 'I91712215') items = items.filter(item => item.openalex_id === 'W1')
      if (year) items = items.filter(item => String(item.publication_year) === year)
      if (url.searchParams.get('search')) items = items.filter(item => item.title.toLowerCase().includes(url.searchParams.get('search').toLowerCase()))
      data = { items, total: items.length }
    } else if (path === '/publications/W1') data = { publication: { ...work, authors: [], topics: [] }, institution_ids: ['I91712215'], reconciliation_status: 'explained_difference', needs_review: false, fields: [{ field: 'publication_year', classification: 'explained_difference', reason: 'Online and print years differ', openalex_value: 2025, crossref_value: 2024 }], quality_issues: [] }
    else if (path === '/publications/W1/evidence') { state.evidenceRequests++; data = { sources: [{ source: 'openalex', record_id: 'W1', raw: '{"title":"Evidence study"}' }], original_sources: [{ source: 'crossref', record_id: '10.1234/example', raw: '{"title":"Evidence study"}' }], history: [], reconciliation: {} } }
    else return route.fulfill({ status: 404, json: { error: { code: 'not_found', message: path, details: [] } } })
    await route.fulfill({ status, json: data })
  })
  return state
}

test('institution onboarding refreshes the selector; repeat stays idempotent', async ({ page }) => {
  const state = await mockApi(page)
  await page.goto('/')
  await expect(page.getByLabel('Onboarded institutions')).toHaveValue('')
  await expect(page.locator('.metric').filter({ hasText: 'Work records' }).locator('strong')).toHaveText('2')
  await page.getByLabel('Onboarded institutions').selectOption('I91712215')
  await expect(page.locator('.metric').filter({ hasText: 'Work records' }).locator('strong')).toHaveText('1')
  await page.getByLabel('Onboarded institutions').selectOption('')
  await page.getByRole('button', { name: 'Add institution' }).click()
  await page.getByLabel('Search OpenAlex institutions').fill('Technical University of Munich')
  await page.getByRole('button', { name: 'Find' }).click()
  await page.getByRole('button', { name: /Technical University of Munich · DE/ }).click()
  await page.getByLabel('From year').fill('2025')
  await page.getByLabel('Record limit').fill('20')
  await page.getByRole('button', { name: 'Start ingestion' }).click()
  await expect(page.getByText('Completed', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'View institution overview' })).toBeVisible()
  await page.getByRole('button', { name: 'View institution overview' }).click()
  await expect(page.getByLabel('Onboarded institutions')).toHaveValue('I62916508')
  await page.getByRole('button', { name: 'New ingestion' }).click()
  await page.getByLabel('Institution to ingest').selectOption('I62916508')
  await page.getByRole('button', { name: 'Start ingestion' }).click()
  await expect(page.getByText('Unchanged').locator('..')).toContainText('2')
  expect(state.submissions).toBe(2)
})

test('filters and evidence keep unknown distinct from zero and load raw payloads on demand', async ({ page }) => {
  const state = await mockApi(page, { onboarded: true })
  await page.goto('/')
  await page.getByLabel('Onboarded institutions').selectOption('I62916508')
  await expect(page.getByText('1 known · 1 unknown')).toBeVisible()
  await page.getByRole('button', { name: 'Work records' }).click()
  await expect(page.getByRole('row', { name: /Evidence study/ })).toContainText('Unknown')
  await expect(page.getByRole('row', { name: /Zero citation work/ })).toContainText('0')
  await page.getByLabel('Year').fill('2024')
  await expect(page.getByRole('row', { name: /Evidence study/ })).toHaveCount(0)
  await page.getByLabel('Year').fill('')
  await page.getByRole('button', { name: 'Evidence study' }).click()
  expect(state.evidenceRequests).toBe(0)
  await expect(page.getByText('Online and print years differ')).toBeVisible()
  await page.getByRole('button', { name: 'Load evidence' }).click()
  await expect(page.getByText('1 latest sources · 1 original sources')).toBeVisible()
  expect(state.evidenceRequests).toBe(1)
  await expect(page.locator('details[open]')).toHaveCount(0)
})

test('quality, run history, and empty records render without fabricated counts', async ({ page }) => {
  await mockApi(page, { onboarded: true })
  await page.goto('/')
  await page.getByRole('button', { name: 'Data quality' }).click()
  await expect(page.getByText('Agreement 50.0% · Unresolved 0.0%')).toBeVisible()
  await expect(page.getByText('citation count missing')).toBeVisible()
  await page.getByRole('button', { name: 'Ingestion history' }).click()
  await page.getByRole('button', { name: /2025/ }).first().click()
  await expect(page.getByText('Rejected records')).toBeVisible()
  await page.getByRole('button', { name: 'Work records' }).click()
  await page.getByLabel('Title or DOI').fill('absent title')
  await page.getByRole('button', { name: 'Search', exact: true }).click()
  await expect(page.getByText('No matching records.')).toBeVisible()
})

test('API failures use the standardized error message; 201 failed run stays failed', async ({ page }) => {
  await mockApi(page)
  await page.route('**/api/analytics/overview*', route => route.fulfill({ status: 503, json: { error: { code: 'database_unavailable', message: 'Database is temporarily unavailable.', details: [] } } }))
  await page.goto('/')
  await expect(page.getByRole('alert')).toContainText('Database is temporarily unavailable.')
  await page.route('**/api/ingestions', async route => {
    if (route.request().method() === 'POST') await route.fulfill({ status: 201, json: { institution: munich.institution, run: { ...run, status: 'failed', error: 'OpenAlex unavailable' } } })
    else await route.continue()
  })
  await page.getByRole('button', { name: 'New ingestion' }).click()
  await page.getByLabel('Institution to ingest').selectOption('I91712215')
  await page.getByRole('button', { name: 'Start ingestion' }).click()
  await expect(page.getByText('Failed', { exact: true })).toBeVisible()
  await expect(page.getByText('OpenAlex unavailable')).toBeVisible()
})

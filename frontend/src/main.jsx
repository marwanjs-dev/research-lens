import React, { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { api, fmt, query, rate, runOutcome } from './api.js'
import './style.css'

const statuses = ['match', 'equivalent', 'explained_difference', 'conflict', 'missing', 'invalid', 'retrieval_error']
const labels = { match: 'Match', equivalent: 'Equivalent', explained_difference: 'Explained difference', conflict: 'Conflict', missing: 'Missing comparison', invalid: 'Invalid', retrieval_error: 'Retrieval error' }
const date = value => value ? new Date(value).toLocaleString() : 'Unknown'
const year = value => value === null || value === undefined ? 'Unknown' : String(value)

function useResource(path, refresh = 0) {
  const [state, setState] = useState({ loading: true, data: null, error: null })
  useEffect(() => {
    if (!path) { setState({ loading: false, data: null, error: null }); return }
    let active = true
    setState(previous => ({ ...previous, loading: true, error: null }))
    api(path).then(data => { if (active) setState({ loading: false, data, error: null }) }).catch(error => { if (active) setState({ loading: false, data: null, error }) })
    return () => { active = false }
  }, [path, refresh])
  return state
}

function Notice({ error }) {
  if (!error) return null
  return <div className="notice error" role="alert"><strong>{error.code === 'database_unavailable' ? 'Database unavailable' : 'Request failed'}</strong><span>{error.message}</span>{error.details?.map((item, index) => <small key={index}>{item.location ? `${item.location}: ` : ''}{item.message || item.name || JSON.stringify(item)}</small>)}</div>
}
function Wait({ state, children, empty = 'No records found.' }) {
  if (state.loading) return <p className="muted" role="status">Loading…</p>
  if (state.error) return <Notice error={state.error} />
  if (!state.data) return <p className="muted">{empty}</p>
  return children(state.data)
}
function Metric({ label, value, note }) { return <div className="metric"><span>{label}</span><strong>{value}</strong>{note && <small>{note}</small>}</div> }
function Status({ value }) { return <span className={`status ${value}`}>{labels[value] || runOutcome({ status: value })}</span> }
function Pager({ total, limit, offset, setOffset }) { return <div className="pager"><button disabled={!offset} onClick={() => setOffset(Math.max(0, offset - limit))}>Previous</button><span>{total ? `${offset + 1}–${Math.min(offset + limit, total)} of ${total}` : '0 results'}</span><button disabled={offset + limit >= total} onClick={() => setOffset(offset + limit)}>Next</button></div> }

function Overview({ institutionId, onPublication }) {
  const suffix = query({ institution_id: institutionId })
  const overview = useResource(`/analytics/overview${suffix}`)
  const trends = useResource(`/analytics/trends${suffix}`)
  const topics = useResource(`/analytics/topics${query({ institution_id: institutionId, limit: 8 })}`)
  const collaboration = useResource(institutionId ? `/analytics/collaboration${query({ institution_id: institutionId, limit: 8 })}` : null)
  const recent = useResource(`/publications${query({ institution_id: institutionId, limit: 5 })}`)
  return <>
    <div className="section-head"><div><p className="eyebrow">Institutional intelligence</p><h2>Overview</h2></div><p className="muted">Stored OpenAlex work records · current database</p></div>
    <Wait state={overview}>{data => <><div className="metrics"><Metric label="Work records" value={fmt(data.work_records)} note="Not confirmed unique publications"/><Metric label="Identity conflicts" value={fmt(data.records_with_identity_conflicts)} /><Metric label="Known citations" value={fmt(data.citations.total)} note={`${fmt(data.citations.known)} known · ${fmt(data.citations.unknown)} unknown`}/><Metric label="Publication years" value={fmt(data.publication_years)} note={`${year(data.first_year)}–${year(data.last_year)}`}/></div><p className="footnote">Citation totals and averages exclude unknown counts. A work shared by institutions appears in each institution's view.</p></>}</Wait>
    <div className="columns"><section className="panel"><h3>Works by publication year</h3><Wait state={trends}>{data => data.years?.length ? <div className="bars">{data.years.map(item => <div className="bar-row" key={item.year}><span>{item.year}</span><div className="track"><div style={{ width: `${100 * item.work_records / Math.max(...data.years.map(row => row.work_records))}%` }} /></div><strong>{item.work_records}</strong></div>)}</div> : <p className="muted">No dated records.</p>}</Wait><p className="footnote">Citations of works published in each year, not citations received during that year.</p></section><section className="panel"><h3>Frequent topics</h3><Wait state={topics}>{data => data.topics?.length ? <ul className="ranked">{data.topics.map(item => <li key={item.openalex_id}><span>{item.name}</span><strong>{item.work_records}</strong></li>)}</ul> : <p className="muted">No topics recorded.</p>}</Wait><p className="footnote">One work can contribute to several topics.</p></section></div>
    <div className="columns"><section className="panel"><h3>Collaborating institutions</h3>{institutionId ? <Wait state={collaboration}>{data => data.collaborators?.length ? <ul className="ranked">{data.collaborators.map(item => <li key={item.openalex_id}><span>{item.name || item.openalex_id}</span><strong>{item.shared_work_records}</strong></li>)}</ul> : <p className="muted">No collaborators recorded.</p>}</Wait> : <p className="muted">Select an institution to see collaborators.</p>}</section><section className="panel"><h3>Work records</h3><Wait state={recent}>{data => data.items.length ? <ul className="work-list">{data.items.map(item => <li key={item.openalex_id}><button className="text-button" onClick={() => onPublication(item.openalex_id)}>{item.title || item.openalex_id}</button><small>{item.publication_year ?? 'Year unknown'} · <Status value={item.reconciliation_status}/></small></li>)}</ul> : <p className="muted">No work records yet.</p>}</Wait></section></div>
  </>
}

function Quality({ institutionId, onPublication }) {
  const data = useResource(`/analytics/quality${query({ institution_id: institutionId })}`)
  const [issueCode, setIssueCode] = useState('')
  const problemWorks = useResource(`/publications${query({ institution_id: institutionId, needs_review: true, limit: 15 })}`)
  return <><div className="section-head"><div><p className="eyebrow">Evidence health</p><h2>Data quality</h2></div><p className="muted">Agreement means the sources agree; it does not prove accuracy.</p></div><Wait state={data}>{result => <><div className="metrics"><Metric label="Work records" value={fmt(result.work_records)}/><Metric label="Reconciled" value={fmt(result.reconciled)}/><Metric label="Needs review" value={fmt(result.needs_review)}/><Metric label="Identity conflicts" value={fmt(result.identity_conflicts?.records_flagged)}/></div><div className="columns"><section className="panel"><h3>Reconciliation outcomes</h3><ul className="ranked">{statuses.map(status => <li key={status}><span><Status value={status}/></span><strong>{fmt(result.status_counts?.[status])}</strong></li>)}</ul><p className="footnote">Counts describe stored work records in this selection.</p></section><section className="panel"><h3>Field agreement</h3><div className="stack">{result.fields?.map(field => <div key={field.field} className="field-row"><strong>{field.field.replaceAll('_', ' ')}</strong><span>Agreement {rate(field.agreement_rate)} · Unresolved {rate(field.unresolved_rate)}</span><small>{fmt(field.compared)} compared</small></div>)}</div></section></div><div className="columns"><section className="panel"><h3>Quality issues</h3>{result.issues?.length ? <ul className="ranked">{result.issues.map(issue => <li key={issue.code}><span>{issue.code.replaceAll('_', ' ')} <small>({issue.severity})</small></span><strong>{issue.records} records</strong></li>)}</ul> : <p className="muted">No quality issues reported.</p>}<p className="footnote">An issue can occur more than once per work record. Affiliation warnings report a source association gap; they do not prove a record belongs elsewhere.</p></section><section className="panel"><h3>Missing metadata and Crossref</h3><ul className="ranked">{result.missing_metadata?.map(item => <li key={item.field}><span>{item.field.replaceAll('_', ' ')} missing</span><strong>{item.missing} · {rate(item.rate)}</strong></li>)}</ul><p className="footnote">Crossref: {fmt(result.crossref?.retrieved)} retrieved · {fmt(result.crossref?.not_found)} not found · {fmt(result.crossref?.error)} errors</p></section></div></>}</Wait>{institutionId === "I223822909" && <div className="notice"><strong>Heidelberg affiliation investigation</strong><p>Nine saved 2025 works have a no_institution_association warning because OpenAlex list responses include only the first 100 authors. Full single-work source records confirm Heidelberg affiliations later in each author list. These works are included in Heidelberg analytics based on the institution-filtered retrieval; the warning remains visible because the saved evidence is truncated.</p></div>}<section className="panel"><h3>Records needing review</h3><Wait state={problemWorks}>{result => result.items?.length ? <ul className="work-list">{result.items.map(item => <li key={item.openalex_id}><button className="text-button" onClick={() => onPublication(item.openalex_id)}>{item.title || item.openalex_id}</button><small>{item.openalex_id} · <Status value={item.reconciliation_status}/></small></li>)}</ul> : <p className="muted">None in this selection.</p>}</Wait></section></>
}

function Publications({ institutionId, onPublication }) {
  const [search, setSearch] = useState('')
  const [submitted, setSubmitted] = useState('')
  const [status, setStatus] = useState('')
  const [yearFilter, setYearFilter] = useState('')
  const [review, setReview] = useState(false)
  const [offset, setOffset] = useState(0)
  const limit = 20
  const data = useResource(`/publications${query({ institution_id: institutionId, year: yearFilter, search: submitted.length >= 2 ? submitted : '', status, needs_review: review || undefined, limit, offset })}`)
  useEffect(() => setOffset(0), [institutionId, yearFilter, status, review, submitted])
  return <><div className="section-head"><div><p className="eyebrow">Browse evidence</p><h2>Work records</h2></div></div><form className="filters" onSubmit={event => { event.preventDefault(); setSubmitted(search.trim()) }}><label>Title or DOI<input value={search} onChange={event => setSearch(event.target.value)} placeholder="Search at least 2 characters"/></label><button type="submit">Search</button><label>Year<input type="number" min="1900" max="2100" value={yearFilter} onChange={event => setYearFilter(event.target.value)} placeholder="All years"/></label><label>Status<select value={status} onChange={event => setStatus(event.target.value)}><option value="">All statuses</option>{statuses.map(value => <option value={value} key={value}>{labels[value]}</option>)}</select></label><label className="check"><input type="checkbox" checked={review} onChange={event => setReview(event.target.checked)}/>Needs review</label></form><Wait state={data}>{result => <><div className="panel table-wrap"><table><thead><tr><th>Title</th><th>Year</th><th>Citations</th><th>Reconciliation</th></tr></thead><tbody>{result.items.map(item => <tr key={item.openalex_id}><td><button className="text-button" onClick={() => onPublication(item.openalex_id)}>{item.title || item.openalex_id}</button><small>{item.openalex_id} · {item.doi || 'DOI unknown'}</small></td><td>{year(item.publication_year)}</td><td>{fmt(item.citation_count)}</td><td><Status value={item.reconciliation_status}/>{item.needs_review && <small>Needs review</small>}</td></tr>)}</tbody></table>{!result.items.length && <p className="muted">No matching records.</p>}</div><Pager total={result.total} limit={limit} offset={offset} setOffset={setOffset}/></>}</Wait></>
}

function Evidence({ workId }) {
  const [open, setOpen] = useState(false)
  const state = useResource(open ? `/publications/${encodeURIComponent(workId)}/evidence` : null)
  return <section className="panel"><h3>Original source evidence</h3><p className="muted">Raw payloads are loaded only when requested. They may be large.</p><button onClick={() => setOpen(value => !value)}>{open ? 'Hide evidence' : 'Load evidence'}</button>{open && <Wait state={state}>{data => <><p className="footnote">{data.sources?.length || 0} latest sources · {data.original_sources?.length || 0} original sources · {data.history?.length || 0} stored versions</p>{[['Latest source payloads', data.sources], ['Original source payloads', data.original_sources]].map(([heading, sources]) => <div key={heading}><h4>{heading}</h4>{sources?.map((source, index) => <details key={`${source.source}-${index}`}><summary>{source.source} · {source.record_id} · {date(source.retrieved_at)}</summary><pre>{pretty(source.raw)}</pre></details>)}</div>)}<details><summary>Reconciliation JSON</summary><pre>{JSON.stringify(data.reconciliation, null, 2)}</pre></details><details><summary>Change history</summary><pre>{JSON.stringify(data.history, null, 2)}</pre></details></>}</Wait>}</section>
}
function pretty(raw) { try { return JSON.stringify(JSON.parse(raw), null, 2) } catch { return raw } }
function PublicationDetail({ workId, back }) {
  const state = useResource(`/publications/${encodeURIComponent(workId)}`)
  return <><button className="back" onClick={back}>← Back to work records</button><Wait state={state}>{data => <><div className="section-head"><div><p className="eyebrow">{workId} · {year(data.publication.publication_year)}</p><h2>{data.publication.title || 'Untitled work'}</h2><p className="muted">{data.publication.doi || 'DOI unknown'} · {data.publication.source?.name || 'Source unknown'}</p></div><Status value={data.reconciliation_status}/></div><div className="metrics"><Metric label="Citations" value={fmt(data.publication.citation_count)}/><Metric label="Authors" value={fmt(data.publication.authors?.length)}/><Metric label="Associated institutions" value={fmt(data.institution_ids?.length)}/><Metric label="Needs review" value={data.needs_review ? 'Yes' : 'No'}/></div><div className="columns"><section className="panel"><h3>Field comparisons</h3>{data.fields?.length ? <div className="stack">{data.fields.map(field => <div className="field-row" key={field.field}><div><strong>{field.field.replaceAll('_', ' ')}</strong> <Status value={field.classification}/></div><span>{field.reason}</span><small>OpenAlex: {fmtText(field.openalex_value)}<br/>Crossref: {fmtText(field.crossref_value)}</small>{field.evidence?.length > 0 && <details><summary>Supporting evidence</summary><ul>{field.evidence.map((item, index) => <li key={index}>{item.source}: {item.description} — {item.value}</li>)}</ul></details>}</div>)}</div> : <p className="muted">No field comparison stored.</p>}</section><section className="panel"><h3>Quality issues</h3>{data.quality_issues?.length ? <ul className="issue-list">{data.quality_issues.map((issue, index) => <li key={index}><strong>{issue.code.replaceAll('_', ' ')}</strong><span>{issue.message}</span></li>)}</ul> : <p className="muted">No quality issues.</p>}<h3>Authors and topics</h3><p>{data.publication.authors?.slice(0, 12).map(author => author.name).filter(Boolean).join(', ') || 'Unknown'}{data.publication.authors?.length > 12 ? `, and ${data.publication.authors.length - 12} more` : ''}</p><p className="muted">{data.publication.topics?.map(topic => topic.name).filter(Boolean).join(' · ') || 'No topics'}</p></section></div><Evidence workId={workId}/></>}</Wait></>
}
function fmtText(value) { return value === null || value === undefined ? 'Unknown' : typeof value === 'string' ? value : JSON.stringify(value) }

function RunDiagnostics({ run }) {
  return <div className="run-diagnostics">
    <h4>Other outcomes</h4>
    <p>Invalid: {fmt(run.counters?.invalid)} · Duplicates: {fmt(run.counters?.duplicates)} · Persistence failures: {fmt(run.counters?.persistence_failures)} · Needs review: {fmt(run.needs_review)}</p>
    <p>Crossref retrieved: {fmt(run.crossref_outcomes?.retrieved)} · Not found: {fmt(run.crossref_outcomes?.not_found)} · Errors: {fmt(run.crossref_outcomes?.error)} · Not attempted: {fmt(run.crossref_outcomes?.not_attempted)}</p>
    <h4>Reconciliation</h4>
    <ul className="ranked">{statuses.map(status => <li key={status}><span>{labels[status]}</span><strong>{fmt(run.reconciliation_outcomes?.[status])}</strong></li>)}</ul>
    <h4>Rejected records</h4>
    {run.rejections?.length ? <ul className="issue-list">{run.rejections.map((item, index) => <li key={index}><strong>{item.identifier || 'Unknown identifier'}</strong><span>{item.reason}</span></li>)}</ul> : <p className="muted">None.</p>}
    <h4>Source failures</h4>
    {run.source_failures?.length ? <ul className="issue-list">{run.source_failures.map((item, index) => <li key={index}><strong>{item.source} · {item.identifier || 'Unknown identifier'}</strong><span>{item.detail || 'No detail recorded'}</span></li>)}</ul> : <p className="muted">None.</p>}
  </div>
}

function Runs({ institutionId }) {
  const [offset, setOffset] = useState(0)
  const [selected, setSelected] = useState(null)
  const limit = 20
  const runs = useResource(`/ingestions${query({ institution_id: institutionId, limit, offset })}`)
  const detail = useResource(selected ? `/ingestions/${selected}` : null)
  useEffect(() => { setOffset(0); setSelected(null) }, [institutionId])
  return <><div className="section-head"><div><p className="eyebrow">Audit trail</p><h2>Ingestion history</h2></div></div><Wait state={runs}>{data => <><div className="panel table-wrap"><table><thead><tr><th>Run</th><th>Institution</th><th>Year range</th><th>Result</th><th>Processed</th></tr></thead><tbody>{data.items?.map(run => <tr key={run.run_id}><td><button className="text-button" onClick={() => setSelected(run.run_id)}>{date(run.started_at)}</button><small>{run.run_id}</small></td><td>{run.institution_id}</td><td>{run.year}{run.to_year ? `–${run.to_year}` : ''}</td><td><Status value={run.status}/></td><td>{fmt(run.counters?.processed)}</td></tr>)}</tbody></table>{!data.items?.length && <p className="muted">No ingestion runs.</p>}</div><Pager total={data.total} limit={limit} offset={offset} setOffset={setOffset}/></>}</Wait>{selected && <section className="panel"><div className="section-head"><h3>Run details</h3><button onClick={() => setSelected(null)}>Close</button></div><Wait state={detail}>{run => <><p><Status value={run.status}/> · {run.institution_id} · {run.year}{run.to_year ? `–${run.to_year}` : ''}</p><p>{run.error || (run.status === 'completed' ? 'Run completed.' : 'No error detail recorded.')}</p><div className="metrics"><Metric label="Retrieved" value={fmt(run.counters?.retrieved)}/><Metric label="Inserted" value={fmt(run.counters?.inserted)}/><Metric label="Updated" value={fmt(run.counters?.updated)}/><Metric label="Unchanged" value={fmt(run.counters?.unchanged)}/></div><p className="footnote">Retrieval stopped: {run.retrieval_stop || 'unknown'} · Available from source: {fmt(run.available)} · Requested limit: {run.record_limit}</p><RunDiagnostics run={run}/></>}</Wait></section>}</>
}

function Ingest({ institutions, refreshAll, onViewInstitution }) {
  const [institutionId, setInstitutionId] = useState('')
  const [lookup, setLookup] = useState('')
  const [lookupQuery, setLookupQuery] = useState('')
  const search = useResource(lookupQuery ? `/institutions/search${query({ q: lookupQuery })}` : null)
  const [fromYear, setFromYear] = useState(new Date().getFullYear() - 1)
  const [toYear, setToYear] = useState('')
  const [limit, setLimit] = useState(20)
  const [pending, setPending] = useState(false)
  const [report, setReport] = useState(null)
  const [error, setError] = useState(null)
  const inFlight = useRef(false)
  async function submit(event) {
    event.preventDefault()
    if (inFlight.current) return
    inFlight.current = true
    setPending(true); setError(null); setReport(null)
    try {
      const body = { institution_id: institutionId, from_year: Number(fromYear), limit: Number(limit) }
      if (toYear !== '') body.to_year = Number(toYear)
      const result = await api('/ingestions', { method: 'POST', body: JSON.stringify(body) })
      setReport(result)
      refreshAll()
    } catch (failure) { setError(failure) }
    finally { inFlight.current = false; setPending(false) }
  }
  return <><div className="section-head"><div><p className="eyebrow">Add live records</p><h2>Ingest from OpenAlex</h2></div></div><div className="columns"><section className="panel"><p>Search results are external OpenAlex candidates. An institution appears in the dashboard only after ingestion. This request waits for the full run and checks each record against Crossref; a 200 record request may take several minutes.</p><form className="lookup" onSubmit={event => { event.preventDefault(); if (lookup.trim().length >= 2) setLookupQuery(lookup.trim()) }}><label>Search OpenAlex institutions<input value={lookup} onChange={event => setLookup(event.target.value)} minLength="2" placeholder="Name, e.g. Heidelberg University"/></label><button type="submit">Find</button></form>{lookupQuery && <Wait state={search}>{data => data.items?.length ? <div className="search-results">{data.items.map(item => <button key={item.openalex_id} onClick={() => setInstitutionId(item.openalex_id)} className={institutionId === item.openalex_id ? 'chosen' : ''}>{item.name} · {item.country_code || 'country unknown'} · {item.openalex_id}</button>)}</div> : <p className="muted">No institutions found.</p>}</Wait>}<form className="ingest-form" onSubmit={submit}><label>Institution to ingest<select required value={institutionId} onChange={event => setInstitutionId(event.target.value)}><option value="">Choose an institution</option>{[...institutions.map(item => item.institution), ...(search.data?.items || [])].filter((item, index, all) => all.findIndex(other => other.openalex_id === item.openalex_id) === index).map(item => <option value={item.openalex_id} key={item.openalex_id}>{item.name} ({item.openalex_id})</option>)}</select></label><label>From year<input type="number" min="1900" max="2100" required value={fromYear} onChange={event => setFromYear(event.target.value)}/></label><label>To year (optional)<input type="number" min="1900" max="2100" value={toYear} onChange={event => setToYear(event.target.value)}/></label><label>Record limit<input type="number" min="1" max="200" required value={limit} onChange={event => setLimit(event.target.value)}/></label><button type="submit" disabled={pending}>{pending ? 'Ingestion running…' : 'Start ingestion'}</button></form>{pending && <p className="notice" role="status">Waiting for the backend to finish. Keep this page open; progress percentages are unavailable.</p>}<Notice error={error}/>{error?.code === 'network_error' && <p className="footnote">If the request timed out, check ingestion history before trying again.</p>}</section><section className="panel"><h3>Run result</h3>{report ? <><p><Status value={report.run.status}/></p><p>{report.run.error || (report.run.status === 'completed' ? 'All requested records were processed.' : 'Inspect the run details for its outcome.')}</p><div className="metrics"><Metric label="Processed" value={fmt(report.run.counters?.processed)}/><Metric label="Inserted" value={fmt(report.run.counters?.inserted)}/><Metric label="Updated" value={fmt(report.run.counters?.updated)}/><Metric label="Unchanged" value={fmt(report.run.counters?.unchanged)}/></div>{report.run.counters?.processed > 0 && <button onClick={() => onViewInstitution(report.institution.openalex_id)}>View institution overview</button>}<p className="footnote">Run ID: {report.run.run_id} · Retrieval stopped: {report.run.retrieval_stop || 'unknown'}</p></> : <p className="muted">The completed, partial, or failed result will appear here.</p>}</section></div></>
}

function App() {
  const [page, setPage] = useState('overview')
  const [institutionId, setInstitutionId] = useState('')
  const [workId, setWorkId] = useState(null)
  const [refresh, setRefresh] = useState(0)
  const institutions = useResource('/institutions', refresh)
  const items = institutions.data?.items || []
  const institution = items.find(item => item.institution.openalex_id === institutionId)
  function choosePage(value) { setPage(value); setWorkId(null) }
  function chooseWork(id) { setWorkId(id); setPage('publications'); window.scrollTo(0, 0) }
  return <div className="shell"><aside className="sidebar"><div className="brand"><div className="brand-icon">R</div><div><strong>ResearchLens</strong><small>Evidence driven intelligence</small></div></div><nav aria-label="Main navigation">{[['overview','Overview'],['quality','Data quality'],['publications','Work records'],['runs','Ingestion history'],['ingest','New ingestion']].map(([value,label]) => <button key={value} className={page === value ? 'active' : ''} onClick={() => choosePage(value)}>{label}</button>)}</nav><div className="side-bottom">Live institutional data<br/><small>OpenAlex · Crossref</small></div></aside><main><header className="topbar"><div><span className="eyebrow">ResearchLens / {page.replaceAll('_', ' ')}</span><h1>{institution?.institution.name || (institutionId ? institutionId : 'All institutions')}</h1></div><div className="top-actions"><label>Onboarded institutions<select aria-label="Onboarded institutions" value={institutionId} onChange={event => { setInstitutionId(event.target.value); setWorkId(null) }}><option value="">All institutions</option>{items.map(item => <option key={item.institution.openalex_id} value={item.institution.openalex_id}>{item.institution.name}</option>)}</select></label><button onClick={() => choosePage("ingest")}>Add institution</button><button onClick={() => setRefresh(value => value + 1)}>Refresh</button></div></header><p className="onboarding-hint">Institutions appear in the dashboard after onboarding. Use Add institution to find one in OpenAlex and ingest its work records.</p><Notice error={institutions.error}/>{page === 'overview' && <Overview institutionId={institutionId} onPublication={chooseWork}/ >}{page === 'quality' && <Quality institutionId={institutionId} onPublication={chooseWork}/ >}{page === 'publications' && (workId ? <PublicationDetail workId={workId} back={() => setWorkId(null)}/> : <Publications institutionId={institutionId} onPublication={chooseWork}/>)}{page === 'runs' && <Runs institutionId={institutionId}/ >}{page === 'ingest' && <Ingest institutions={items} refreshAll={() => setRefresh(value => value + 1)} onViewInstitution={id => { setInstitutionId(id); choosePage("overview") }}/>}</main></div>
}

createRoot(document.getElementById('root')).render(<App />)

# ResearchLens: five-minute demonstration

**Before the interview:** From the repository root run `docker compose up -d --build`.
In another terminal run `cd frontend`, `npm ci`, then `npm run dev`. Open
`http://127.0.0.1:5173/`. Keep the existing 130 live work records and six
completed runs; do not press **Start ingestion** during this short demo.

| Time | Show | Say |
|---|---|---|
| 0:00–0:40 | Overview, all institutions | “These are 130 stored OpenAlex work records, not 130 proven unique publications. OpenAlex supplies candidates; Crossref supplies an independent comparison.” |
| 0:40–1:25 | Select Heidelberg University | “The institution filter drives the same analytics and work list. Heidelberg has 20 work records. Citations are known for this sample, but unknown values would remain unknown.” |
| 1:25–2:20 | Data quality | “18 records match and two conflict. Agreement means the sources agree, not that they are correct. Nine affiliation warnings reflect truncated OpenAlex list evidence; full single-work records place Heidelberg authors beyond the first 100.” |
| 2:20–3:30 | Open “Euclid: I. Overview…” from **Records needing review** | “The title differs: OpenAlex gives the full mission title, Crossref gives a short tagged title. We keep both values and the reason for the conflict.” Click **Load evidence**, then expand one source payload. “Raw evidence is fetched only when requested.” |
| 3:30–4:20 | Ingestion history, open Heidelberg run | “The run records exactly what happened: 20 retrieved and inserted. A 201 response means a run was created; its `run.status` tells us whether it completed, partially completed, or failed.” |
| 4:20–5:00 | New ingestion form, without submitting | “The request is synchronous, limited to 200 records, and the UI waits without a fictional progress percentage or duplicate submission. The demo leaves the live data untouched.” |

If the live API is unavailable, show the existing milestone reports and run
`cd frontend; npm test; npm run build`. Do not substitute synthetic fixtures
for live institutional results.

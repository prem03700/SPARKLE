import { useEffect, useState, type FormEvent } from 'react'
import { apiRequest } from '../lib/api'

type Source = { source_id: string; source_type: string; title: string; locator: string | null; sensitivity: string; status: string }
type SearchResult = { chunk_id: string; document_id: string; source_id: string; document_title: string; source_title: string; sensitivity: string; ordinal: number; start_offset: number; end_offset: number; excerpt: string; score: number }
type Evidence = { evidence_id: string; chunk_id: string; source_id: string; source_title: string; document_title: string; relation: string; excerpt: string }
type Claim = { claim_id: string; statement: string; claim_type: string; status: string; confidence: number; evidence: Evidence[] }

async function readError(response: Response): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: string | { message?: string; code?: string } }
    if (typeof body.detail === 'string') return body.detail
    if (body.detail?.code) return body.detail.code
  } catch { /* response may not be JSON */ }
  return `HTTP ${response.status}`
}

export default function KnowledgePanel({ refreshKey }: { refreshKey: number }) {
  const [sources, setSources] = useState<Source[]>([])
  const [claims, setClaims] = useState<Claim[]>([])
  const [sourceType, setSourceType] = useState('user_note')
  const [sourceTitle, setSourceTitle] = useState('')
  const [locator, setLocator] = useState('')
  const [sensitivity, setSensitivity] = useState('personal')
  const [selectedSource, setSelectedSource] = useState('')
  const [documentTitle, setDocumentTitle] = useState('')
  const [content, setContent] = useState('')
  const [query, setQuery] = useState('')
  const [results, setResults] = useState<SearchResult[]>([])
  const [selectedChunks, setSelectedChunks] = useState<string[]>([])
  const [claimText, setClaimText] = useState('')
  const [claimType, setClaimType] = useState('fact')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  async function load() {
    const [sourceResponse, claimResponse] = await Promise.all([
      apiRequest('/knowledge/sources'), apiRequest('/knowledge/claims'),
    ])
    if (!sourceResponse.ok) throw new Error(await readError(sourceResponse))
    if (!claimResponse.ok) throw new Error(await readError(claimResponse))
    const nextSources = (await sourceResponse.json()) as Source[]
    setSources(nextSources)
    setClaims((await claimResponse.json()) as Claim[])
    setSelectedSource((current) => nextSources.some((item) => item.source_id === current) ? current : nextSources[0]?.source_id || '')
  }

  useEffect(() => {
    load().catch((reason: Error) => setError(reason.message))
  }, [refreshKey])

  async function createSource(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError(null); setNotice(null)
    try {
      const response = await apiRequest('/knowledge/sources', { method: 'POST', body: JSON.stringify({
        source_type: sourceType, title: sourceTitle, locator: locator || null, sensitivity, confirmed_by_user: true,
      }) })
      if (!response.ok) throw new Error(await readError(response))
      const created = (await response.json()) as Source
      setSourceTitle(''); setLocator(''); setSelectedSource(created.source_id)
      setNotice('Source registered. Add its text document next.')
      await load()
    } catch (reason) { setError((reason as Error).message) } finally { setBusy(false) }
  }

  async function ingestDocument(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); if (!selectedSource) return
    setBusy(true); setError(null); setNotice(null)
    try {
      const response = await apiRequest(`/knowledge/sources/${selectedSource}/documents`, { method: 'POST', body: JSON.stringify({
        title: documentTitle, content, confirmed_by_user: true,
      }) })
      if (!response.ok) throw new Error(await readError(response))
      const body = (await response.json()) as { chunk_count: number; replayed: boolean }
      setContent(''); setDocumentTitle('')
      setNotice(`${body.replayed ? 'Existing document replayed' : 'Document indexed'} · ${body.chunk_count} chunks`)
    } catch (reason) { setError((reason as Error).message) } finally { setBusy(false) }
  }

  async function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError(null); setSelectedChunks([])
    try {
      const response = await apiRequest(`/knowledge/search?q=${encodeURIComponent(query)}&limit=30`)
      if (!response.ok) throw new Error(await readError(response))
      setResults((await response.json()) as SearchResult[])
    } catch (reason) { setError((reason as Error).message) } finally { setBusy(false) }
  }

  async function createClaim(event: FormEvent<HTMLFormElement>) {
    event.preventDefault(); setBusy(true); setError(null); setNotice(null)
    try {
      const response = await apiRequest('/knowledge/claims', { method: 'POST', body: JSON.stringify({
        statement: claimText, claim_type: claimType,
        evidence: selectedChunks.map((chunk_id) => ({ chunk_id, relation: 'supports' })),
        confirmed_by_user: true,
      }) })
      if (!response.ok) throw new Error(await readError(response))
      setClaimText(''); setSelectedChunks([]); setNotice('Claim saved as UNVERIFIED with linked evidence.')
      await load()
    } catch (reason) { setError((reason as Error).message) } finally { setBusy(false) }
  }

  async function reviewClaim(claimId: string, decision: 'verify' | 'reject') {
    setBusy(true); setError(null); setNotice(null)
    try {
      const response = await apiRequest(`/knowledge/claims/${claimId}/${decision}`, { method: 'POST', body: JSON.stringify({ confirmed_by_user: true }) })
      if (!response.ok) throw new Error(await readError(response))
      setNotice(`Claim ${decision === 'verify' ? 'verified' : 'rejected'} by the local user.`)
      await load()
    } catch (reason) { setError((reason as Error).message) } finally { setBusy(false) }
  }

  async function deleteSource(sourceId: string) {
    setBusy(true); setError(null); setNotice(null)
    try {
      const response = await apiRequest(`/knowledge/sources/${sourceId}`, { method: 'DELETE', body: JSON.stringify({ confirmed_by_user: true }) })
      if (!response.ok) throw new Error(await readError(response))
      setResults([]); setSelectedChunks([]); setNotice('Source, documents, chunks, search entries and unsupported claims were purged.')
      await load()
    } catch (reason) { setError((reason as Error).message) } finally { setBusy(false) }
  }

  function toggleChunk(id: string) {
    setSelectedChunks((current) => current.includes(id) ? current.filter((item) => item !== id) : [...current, id])
  }

  return <section className="knowledge-panel">
    <div className="panel-heading"><div><small>PHASE 4 / KNOWLEDGE ENGINE</small><h2>Sources, evidence and claims</h2></div><span className="panel-state">LOCAL · PRIVATE</span></div>
    <p className="knowledge-note">This release ingests user-supplied UTF-8 text only. A source locator is descriptive metadata; SPARKLE does not fetch URLs or external content.</p>
    <div className="knowledge-grid">
      <form className="knowledge-form" onSubmit={createSource}>
        <h3>01 / REGISTER SOURCE</h3>
        <label>Source type<select value={sourceType} onChange={(event) => setSourceType(event.target.value)}><option value="user_note">User note</option><option value="text_document">Text document</option><option value="imported_text">Imported text</option></select></label>
        <label>Source title<input required maxLength={300} value={sourceTitle} onChange={(event) => setSourceTitle(event.target.value)} /></label>
        <label>Reference locator · optional<input maxLength={2048} value={locator} onChange={(event) => setLocator(event.target.value)} placeholder="Notebook, URL reference, file origin…" /></label>
        <label>Sensitivity<select value={sensitivity} onChange={(event) => setSensitivity(event.target.value)}><option value="normal">Normal</option><option value="personal">Personal</option><option value="sensitive">Sensitive</option><option value="restricted">Restricted</option></select></label>
        <button disabled={busy || !sourceTitle.trim()}>REGISTER SOURCE</button>
      </form>
      <form className="knowledge-form" onSubmit={ingestDocument}>
        <h3>02 / INGEST TEXT</h3>
        <label>Target source<select required value={selectedSource} onChange={(event) => setSelectedSource(event.target.value)}><option value="">Select source</option>{sources.map((source) => <option key={source.source_id} value={source.source_id}>{source.title}</option>)}</select></label>
        <label>Document title<input required maxLength={300} value={documentTitle} onChange={(event) => setDocumentTitle(event.target.value)} /></label>
        <label>UTF-8 text content<textarea required rows={7} maxLength={2000000} value={content} onChange={(event) => setContent(event.target.value)} placeholder="Paste notes, research text or documentation…" /></label>
        <button disabled={busy || !selectedSource || !documentTitle.trim() || !content.trim()}>INGEST & INDEX</button>
      </form>
    </div>
    <div className="knowledge-section-head"><h3>REGISTERED SOURCES</h3><span>{sources.length} ACTIVE</span></div>
    <div className="knowledge-source-list">{sources.length ? sources.map((source) => <div className="knowledge-source" key={source.source_id}><div><strong>{source.title}</strong><span>{source.source_type} · {source.sensitivity} · {source.locator || 'No locator'}</span></div><button className="danger" disabled={busy} onClick={() => deleteSource(source.source_id)}>PURGE SOURCE</button></div>) : <p className="knowledge-note">No sources yet. Register a source after enabling Knowledge Storage consent in Identity.</p>}</div>
    <form className="knowledge-search" onSubmit={search}><h3>03 / SEARCH KNOWLEDGE</h3><div><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search documents and notes…" required maxLength={200} /><button disabled={busy || !query.trim()}>SEARCH</button></div></form>
    <div className="knowledge-results">{results.map((result) => <label className="knowledge-result" key={result.chunk_id}><input type="checkbox" checked={selectedChunks.includes(result.chunk_id)} onChange={() => toggleChunk(result.chunk_id)} /><div><strong>{result.document_title}</strong><span>{result.source_title} · chunk {result.ordinal + 1} · {result.sensitivity}</span><p>{result.excerpt}</p></div></label>)}</div>
    {results.length > 0 && <form className="knowledge-claim-form" onSubmit={createClaim}><h3>04 / CREATE EVIDENCE-LINKED CLAIM</h3><label>Claim statement<input required minLength={5} maxLength={2000} value={claimText} onChange={(event) => setClaimText(event.target.value)} placeholder="State one verifiable claim…" /></label><div><select value={claimType} onChange={(event) => setClaimType(event.target.value)}><option value="fact">Fact</option><option value="hypothesis">Hypothesis</option><option value="decision">Decision</option><option value="question">Question</option></select><span>{selectedChunks.length} evidence chunks selected</span><button disabled={busy || !claimText.trim() || selectedChunks.length === 0}>SAVE UNVERIFIED CLAIM</button></div></form>}
    <div className="knowledge-section-head"><h3>CLAIM REVIEW</h3><span>{claims.length} CLAIMS</span></div>
    <div className="knowledge-claims">{claims.map((claim) => <article className="knowledge-claim" key={claim.claim_id}><div className="knowledge-claim-head"><strong>{claim.statement}</strong><span className={`claim-state ${claim.status}`}>{claim.status.toUpperCase()}</span></div><small>{claim.claim_type} · confidence {claim.confidence.toFixed(2)} · {claim.evidence.length} evidence links</small>{claim.evidence.map((item) => <blockquote key={item.evidence_id}><b>{item.relation.toUpperCase()} · {item.source_title} / {item.document_title}</b><p>{item.excerpt}</p></blockquote>)}{claim.status === 'unverified' && <div className="knowledge-claim-actions"><button disabled={busy} onClick={() => reviewClaim(claim.claim_id, 'verify')}>VERIFY CLAIM</button><button className="secondary" disabled={busy} onClick={() => reviewClaim(claim.claim_id, 'reject')}>REJECT</button></div>}</article>)}</div>
    {notice && <p className="knowledge-notice">{notice}</p>}{error && <p className="panel-error">{error}</p>}
    <p className="fine-print">Claims start unverified. Verification requires at least one supporting evidence link and explicit user confirmation. Deleting a source removes its derived text and evidence links.</p>
  </section>
}

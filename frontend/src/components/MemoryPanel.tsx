import { useEffect, useState, type FormEvent } from 'react'
import { apiRequest } from '../lib/api'
import AgentGrantPanel from './AgentGrantPanel'

type Memory = {
  memory_id: string
  category: string
  slot: string | null
  scope: string
  status: string
  sensitivity: string
  content: string
  confidence: number
  current_version: number
  created_at: string
  updated_at: string
  approved_at: string | null
  expires_at: string | null
}

type SearchResult = { memory: Memory; rank: number }
type ConsentStatus = { allowed: boolean }

type MemorySeed = { content: string; sourceRef: string; revision: number }

export default function MemoryPanel({
  refreshKey,
  seed,
}: {
  refreshKey: number
  seed: MemorySeed | null
}) {
  const [profileReady, setProfileReady] = useState(false)
  const [consent, setConsent] = useState(false)
  const [active, setActive] = useState<Memory[]>([])
  const [proposals, setProposals] = useState<Memory[]>([])
  const [query, setQuery] = useState('')
  const [results, setResults] = useState<SearchResult[] | null>(null)
  const [content, setContent] = useState('')
  const [sourceRef, setSourceRef] = useState<string | null>(null)
  const [category, setCategory] = useState('semantic')
  const [sensitivity, setSensitivity] = useState('personal')
  const [busy, setBusy] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  async function load() {
    setError(null)
    const profile = await apiRequest('/identity/profile')
    if (!profile.ok) {
      setProfileReady(false)
      setActive([])
      setProposals([])
      return
    }
    setProfileReady(true)
    const consentResponse = await apiRequest(
      '/identity/consents/status?purpose=memory_persistence&scope=local',
    )
    if (!consentResponse.ok) throw new Error('Memory consent status unavailable')
    const consentBody = (await consentResponse.json()) as ConsentStatus
    setConsent(consentBody.allowed)

    const responses = await Promise.all([apiRequest('/memory'), apiRequest('/memory/proposals')])
    if (!responses[0].ok || !responses[1].ok) throw new Error('Memory records could not be loaded')
    setActive((await responses[0].json()) as Memory[])
    setProposals((await responses[1].json()) as Memory[])
  }

  useEffect(() => {
    load().catch((reason: Error) => setError(reason.message))
  }, [refreshKey])

  useEffect(() => {
    if (seed) {
      setContent(seed.content)
      setSourceRef(seed.sourceRef)
    }
  }, [seed])

  async function submitProposal(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!content.trim()) return
    setBusy(true)
    setError(null)
    try {
      const response = await apiRequest('/memory/proposals', {
        method: 'POST',
        body: JSON.stringify({
          content: content.trim(),
          category,
          sensitivity,
          source_type: sourceRef ? 'conversation' : 'user_statement',
          source_ref: sourceRef,
        }),
      })
      if (!response.ok) throw new Error('Memory proposal failed (HTTP ' + response.status + ')')
      setContent('')
      setSourceRef(null)
      await load()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function decide(memoryId: string, decision: 'approve' | 'reject') {
    setBusy(true)
    setError(null)
    try {
      const response = await apiRequest('/memory/' + memoryId + '/' + decision, { method: 'POST' })
      if (!response.ok) throw new Error('Memory ' + decision + ' failed (HTTP ' + response.status + ')')
      await load()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function purge(memoryId: string) {
    if (confirmDelete !== memoryId) {
      setConfirmDelete(memoryId)
      return
    }
    setBusy(true)
    setError(null)
    try {
      const response = await apiRequest('/memory/' + memoryId, { method: 'DELETE' })
      if (!response.ok) throw new Error('Memory purge failed (HTTP ' + response.status + ')')
      setConfirmDelete(null)
      setResults(null)
      await load()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function search(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!query.trim()) return
    setBusy(true)
    setError(null)
    try {
      const response = await apiRequest('/memory/search?q=' + encodeURIComponent(query.trim()))
      if (!response.ok) throw new Error('Memory search failed (HTTP ' + response.status + ')')
      setResults((await response.json()) as SearchResult[])
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="memory-panel">
      <div className="panel-heading">
        <div><small>PHASE 2 / MEMORY ENGINE</small><h2>Your durable memory</h2></div>
        <span className="panel-state">USER APPROVED</span>
      </div>
      {!profileReady ? (
        <p className="memory-note">Create your local profile above to manage memory.</p>
      ) : (
        <>
          <form className="memory-create" onSubmit={submitProposal}>
            {sourceRef && <p className="memory-note">Prefilled from an assistant response. Review and edit it before submitting; it will remain a proposal until you approve it.</p>}
            <label>MEMORY CONTENT<textarea value={content} onChange={(event) => setContent(event.target.value)} maxLength={4000} rows={3} placeholder="A fact or preference you explicitly want SPARKLE to remember…" /></label>
            <div className="memory-fields">
              <label>CATEGORY<select value={category} onChange={(event) => setCategory(event.target.value)}><option value="semantic">Semantic fact</option><option value="identity">Identity</option><option value="episodic">Event</option><option value="procedural">Preference / procedure</option><option value="prospective">Future intention</option></select></label>
              <label>SENSITIVITY<select value={sensitivity} onChange={(event) => setSensitivity(event.target.value)}><option value="normal">Normal</option><option value="personal">Personal</option><option value="sensitive">Sensitive</option><option value="restricted">Restricted</option></select></label>
              <button disabled={busy || !consent || !content.trim()} type="submit">SUBMIT FOR REVIEW</button>
            </div>
            {!consent && <p className="memory-note">Memory storage is disabled. Enable it in the Identity panel to submit new memories. Existing memories remain accessible and deletable.</p>}
          </form>

          <div className="memory-section-heading"><h3>Pending review</h3><span>{proposals.length} PROPOSALS</span></div>
          {proposals.length === 0 && <p className="memory-note">No memories awaiting your approval.</p>}
          <div className="memory-list">
            {proposals.map((memory) => (
              <article className="memory-card proposed" key={memory.memory_id}>
                <div className="memory-meta"><span>{memory.category.toUpperCase()}</span><span>{memory.sensitivity.toUpperCase()}</span><span>PROPOSED</span></div>
                <p>{memory.content}</p>
                <div className="memory-actions">
                  <button disabled={busy || !consent} onClick={() => void decide(memory.memory_id, 'approve')}>APPROVE</button>
                  <button className="secondary" disabled={busy} onClick={() => void decide(memory.memory_id, 'reject')}>REJECT</button>
                  {confirmDelete === memory.memory_id ? (
                    <><button className="danger" disabled={busy} onClick={() => void purge(memory.memory_id)}>CONFIRM PERMANENT PURGE</button><button className="secondary" onClick={() => setConfirmDelete(null)}>CANCEL</button></>
                  ) : <button className="text-button" disabled={busy} onClick={() => void purge(memory.memory_id)}>PURGE</button>}
                </div>
              </article>
            ))}
          </div>

          <AgentGrantPanel enabled={consent} refreshKey={refreshKey} />
          <div className="memory-section-heading"><h3>Approved memories</h3><span>{active.length} ACTIVE</span></div>
          <form className="memory-search" onSubmit={search}>
            <input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Search your approved memories…" maxLength={200} />
            <button disabled={busy || !query.trim()} type="submit">SEARCH</button>
            {results && <button className="secondary" type="button" onClick={() => setResults(null)}>CLEAR</button>}
          </form>
          {results && (
            <div className="memory-list">
              {results.map((result) => (
                <article className="memory-card" key={result.memory.memory_id}>
                  <div className="memory-meta"><span>{result.memory.category.toUpperCase()}</span><span>{result.memory.sensitivity.toUpperCase()}</span><span>SEARCH RESULT</span></div>
                  <p>{result.memory.content}</p>
                </article>
              ))}
              {results.length === 0 && <p className="memory-note">No matching approved memories.</p>}
            </div>
          )}
          {!results && (
            <div className="memory-list">
              {active.map((memory) => (
                <article className="memory-card" key={memory.memory_id}>
                  <div className="memory-meta"><span>{memory.category.toUpperCase()}</span><span>{memory.sensitivity.toUpperCase()}</span><span>VERSION {memory.current_version}</span></div>
                  <p>{memory.content}</p>
                  <div className="memory-actions">
                    {confirmDelete === memory.memory_id ? (
                      <><button className="danger" disabled={busy} onClick={() => void purge(memory.memory_id)}>CONFIRM PERMANENT PURGE</button><button className="secondary" onClick={() => setConfirmDelete(null)}>CANCEL</button></>
                    ) : <button className="secondary" disabled={busy} onClick={() => void purge(memory.memory_id)}>DELETE MEMORY</button>}
                  </div>
                </article>
              ))}
              {active.length === 0 && <p className="memory-note">No approved memories yet. Submit a proposal above.</p>}
            </div>
          )}
        </>
      )}
      {error && <p className="panel-error">{error}</p>}
      <p className="fine-print">Proposals are invisible to retrieval until approved. Deletion purges stored content, provenance excerpts, embeddings and full-text index entries.</p>
    </section>
  )
}

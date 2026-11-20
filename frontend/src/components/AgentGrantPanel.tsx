import { useEffect, useState, type FormEvent } from 'react'
import { apiRequest } from '../lib/api'

type Agent = { id: string; name: string; description: string }
type Grant = {
  grant_id: string
  agent_id: string
  scope: string
  categories: string[]
  max_sensitivity: string
  can_read: boolean
  can_propose: boolean
  created_at: string
  expires_at: string | null
  revoked_at: string | null
}

const categories = [
  ['identity', 'Identity'],
  ['semantic', 'Facts'],
  ['episodic', 'Events'],
  ['procedural', 'Preferences'],
  ['prospective', 'Future intentions'],
] as const

export default function AgentGrantPanel({ enabled, refreshKey }: { enabled: boolean; refreshKey: number }) {
  const [agents, setAgents] = useState<Agent[]>([])
  const [grants, setGrants] = useState<Grant[]>([])
  const [agentId, setAgentId] = useState('')
  const [scope, setScope] = useState('personal')
  const [selectedCategories, setSelectedCategories] = useState<string[]>(['semantic'])
  const [sensitivity, setSensitivity] = useState('normal')
  const [canRead, setCanRead] = useState(true)
  const [canPropose, setCanPropose] = useState(false)
  const [expiresOn, setExpiresOn] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function load() {
    const [agentResponse, grantResponse] = await Promise.all([apiRequest('/agents'), apiRequest('/memory/agent-grants')])
    if (!agentResponse.ok || !grantResponse.ok) throw new Error('Agent grant data could not be loaded')
    const agentBody = (await agentResponse.json()) as { agents: Agent[] }
    setAgents(agentBody.agents)
    setGrants((await grantResponse.json()) as Grant[])
    setAgentId((current) => current || agentBody.agents[0]?.id || '')
  }

  useEffect(() => {
    load().catch((reason: Error) => setError(reason.message))
  }, [enabled, refreshKey])

  function toggleCategory(value: string) {
    setSelectedCategories((current) => current.includes(value) ? current.filter((item) => item !== value) : [...current, value])
  }

  async function createGrant(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const response = await apiRequest('/memory/agent-grants', {
        method: 'POST',
        body: JSON.stringify({
          agent_id: agentId,
          scope: scope.trim(),
          categories: selectedCategories,
          max_sensitivity: sensitivity,
          can_read: canRead,
          can_propose: canPropose,
          expires_at: expiresOn ? new Date(expiresOn + 'T23:59:59').toISOString() : null,
        }),
      })
      if (!response.ok) {
        const body = await response.json().catch(() => null) as { error?: { message?: string }; message?: string } | null
        throw new Error(body?.error?.message || body?.message || ('Grant creation failed (HTTP ' + response.status + ')'))
      }
      await load()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function revoke(grantId: string) {
    setBusy(true)
    setError(null)
    try {
      const response = await apiRequest('/memory/agent-grants/' + grantId, { method: 'DELETE' })
      if (!response.ok) throw new Error('Grant revocation failed (HTTP ' + response.status + ')')
      await load()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="agent-grants">
      <div className="memory-section-heading"><h3>Agent memory permissions</h3><span>{grants.filter((grant) => !grant.revoked_at).length} ACTIVE GRANTS</span></div>
      {!enabled ? (
        <p className="memory-note">Enable memory persistence consent to create agent grants. Existing grants remain visible and can still be revoked.</p>
      ) : (
        <>
          <form className="agent-grant-form" onSubmit={createGrant}>
            <label>REGISTERED AGENT
              <select value={agentId} onChange={(event) => setAgentId(event.target.value)} required>
                {agents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
              </select>
            </label>
            <label>MEMORY SCOPE
              <input value={scope} onChange={(event) => setScope(event.target.value)} maxLength={80} required />
            </label>
            <fieldset>
              <legend>ALLOWED MEMORY CATEGORIES</legend>
              <div className="agent-category-grid">
                {categories.map(([value, label]) => (
                  <label key={value}><input type="checkbox" checked={selectedCategories.includes(value)} onChange={() => toggleCategory(value)} />{label}</label>
                ))}
              </div>
            </fieldset>
            <label>MAXIMUM SENSITIVITY
              <select value={sensitivity} onChange={(event) => setSensitivity(event.target.value)}>
                <option value="normal">Normal</option><option value="personal">Personal</option><option value="sensitive">Sensitive</option><option value="restricted">Restricted</option>
              </select>
            </label>
            <div className="agent-permissions">
              <label><input type="checkbox" checked={canRead} onChange={(event) => setCanRead(event.target.checked)} />Read approved memories</label>
              <label><input type="checkbox" checked={canPropose} onChange={(event) => setCanPropose(event.target.checked)} />Authorize memory proposals</label>
            </div>
            <label>OPTIONAL EXPIRY DATE
              <input type="date" value={expiresOn} onChange={(event) => setExpiresOn(event.target.value)} />
            </label>
            <button disabled={busy || !agentId || !scope.trim() || !selectedCategories.length || (!canRead && !canPropose)} type="submit">CREATE EXPLICIT GRANT</button>
          </form>
          <p className="memory-note">Agents receive memory only when a workflow explicitly requests it and the individual agent has a matching active grant. Agent proposals are stored as pending review and are never activated until you approve them.</p>
        </>
      )}
      <div className="agent-grant-list">
        {grants.map((grant) => (
          <article className="agent-grant-card" key={grant.grant_id}>
            <div><strong>{agents.find((agent) => agent.id === grant.agent_id)?.name || grant.agent_id}</strong><span>{grant.scope} · {grant.categories.join(', ')}</span><span>Read: {grant.can_read ? 'yes' : 'no'} · Propose: {grant.can_propose ? 'yes' : 'no'} · Sensitivity: {grant.max_sensitivity}</span><span>{grant.revoked_at ? 'REVOKED' : grant.expires_at ? 'Expires ' + new Date(grant.expires_at).toLocaleString() : 'NO EXPIRY'}</span></div>
            {!grant.revoked_at && <button className="secondary" disabled={busy} onClick={() => void revoke(grant.grant_id)}>REVOKE</button>}
          </article>
        ))}
        {enabled && grants.length === 0 && <p className="memory-note">No agent has permission to access memory.</p>}
      </div>
      {error && <p className="panel-error">{error}</p>}
    </section>
  )
}

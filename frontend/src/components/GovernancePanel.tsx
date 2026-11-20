import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import { apiRequest } from '../lib/api'

type Adapter = {
  tool_id: string
  version: string
  description: string
  required_capabilities: string[]
  side_effect: string
  risk_class: string
  requires_approval: boolean
  requires_workspace: boolean
  input_schema: Record<string, unknown>
}
type Agent = { id: string; name: string; description: string }
type Proposal = {
  proposal_id: string
  action_type: string
  adapter: string
  adapter_version: string
  proposal_digest: string
  risk_class: string
  requires_approval: boolean
  status: string
  parameters: Record<string, unknown>
  rationale_summary: string
  expected_side_effects: string[]
  reversible: boolean
  workspace_id: string | null
  created_at: string
  expires_at: string
  approval_id: string | null
  approval_expires_at: string | null
}
type Grant = {
  grant_id: string
  actor_kind: string
  actor_id: string
  capability: string
  reason: string
  created_at: string
  expires_at: string | null
  revoked_at: string | null
  active: boolean
}
type Workspace = {
  workspace_id: string
  name: string
  root_path: string
  status: 'active' | 'disabled'
  created_at: string
  disabled_at: string | null
}
type ExecutionResult = {
  execution_id: string
  status: string
  state: string
  replayed: boolean
  data: Record<string, unknown> | null
  error: { code: string; message: string } | null
}
type AuditEvent = {
  event_id: string
  event_type: string
  actor: string
  subject_id: string
  occurred_at: string
  metadata: Record<string, unknown>
}
type Catalog = { agents: Agent[]; adapters: Adapter[] }

async function parseError(response: Response): Promise<string> {
  const body = await response.json().catch(() => null) as { detail?: { message?: string }; error?: { message?: string } } | null
  return body?.detail?.message || body?.error?.message || ('Request failed (HTTP ' + response.status + ')')
}

export default function GovernancePanel() {
  const [catalog, setCatalog] = useState<Catalog>({ agents: [], adapters: [] })
  const [proposals, setProposals] = useState<Proposal[]>([])
  const [grants, setGrants] = useState<Grant[]>([])
  const [audit, setAudit] = useState<AuditEvent[]>([])
  const [workspaces, setWorkspaces] = useState<Workspace[]>([])
  const [workspaceName, setWorkspaceName] = useState('')
  const [workspacePath, setWorkspacePath] = useState('')
  const [executionResults, setExecutionResults] = useState<Record<string, ExecutionResult>>({})
  const [adapterId, setAdapterId] = useState('system.info')
  const [actionType, setActionType] = useState('read_system_info')
  const [parameters, setParameters] = useState('{}')
  const [rationale, setRationale] = useState('')
  const [effects, setEffects] = useState('')
  const [workspaceId, setWorkspaceId] = useState('')
  const [reversible, setReversible] = useState(true)
  const [agentId, setAgentId] = useState('')
  const [capability, setCapability] = useState('')
  const [grantReason, setGrantReason] = useState('')
  const [grantExpiry, setGrantExpiry] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const selectedAdapter = useMemo(
    () => catalog.adapters.find((item) => item.tool_id === adapterId),
    [catalog.adapters, adapterId],
  )
  const availableCapabilities = useMemo(
    () => [...new Set(catalog.adapters.flatMap((item) => item.required_capabilities))].sort(),
    [catalog.adapters],
  )

  const load = useCallback(async () => {
    const responses = await Promise.all([
      apiRequest('/governance/catalog'),
      apiRequest('/governance/proposals'),
      apiRequest('/governance/capability-grants'),
      apiRequest('/governance/audit?limit=20'),
      apiRequest('/governance/workspaces'),
    ])
    for (const response of responses) if (!response.ok) throw new Error(await parseError(response))
    const [nextCatalog, nextProposals, nextGrants, nextAudit, nextWorkspaces] = await Promise.all(
      responses.map((response) => response.json()),
    ) as [Catalog, Proposal[], Grant[], AuditEvent[], Workspace[]]
    setCatalog(nextCatalog)
    setProposals(nextProposals)
    setGrants(nextGrants)
    setAudit(nextAudit)
    setWorkspaces(nextWorkspaces)
    setAgentId((current) => current || nextCatalog.agents[0]?.id || '')
    setWorkspaceId((current) => nextWorkspaces.some((item) => item.workspace_id === current && item.status === 'active')
      ? current
      : nextWorkspaces.find((item) => item.status === 'active')?.workspace_id || '')
    setCapability((current) => current || nextCatalog.adapters[0]?.required_capabilities[0] || '')
    setAdapterId((current) => nextCatalog.adapters.some((item) => item.tool_id === current)
      ? current
      : nextCatalog.adapters[0]?.tool_id || '')
  }, [])

  useEffect(() => {
    load().catch((reason: Error) => setError(reason.message))
  }, [load])

  async function createProposal(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const parsed = JSON.parse(parameters) as Record<string, unknown>
      if (!parsed || Array.isArray(parsed) || typeof parsed !== 'object') throw new Error('Parameters must be a JSON object')
      const response = await apiRequest('/governance/proposals', {
        method: 'POST',
        body: JSON.stringify({
          action_type: actionType,
          adapter: adapterId,
          adapter_version: selectedAdapter?.version,
          parameters: parsed,
          rationale_summary: rationale,
          expected_side_effects: effects.split('\n').map((item) => item.trim()).filter(Boolean),
          reversible,
          idempotency_key: 'ui-' + crypto.randomUUID(),
          workspace_id: selectedAdapter?.requires_workspace ? workspaceId : null,
        }),
      })
      if (!response.ok) throw new Error(await parseError(response))
      const created = await response.json() as Proposal
      setNotice('Proposal recorded: ' + created.status.replace('_', ' ') + ' · ' + created.proposal_id)
      await load()
    } catch (reason) {
      setError(reason instanceof SyntaxError ? 'Parameters are not valid JSON.' : (reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function decide(proposal: Proposal, decision: 'approve' | 'reject') {
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const response = await apiRequest('/governance/proposals/' + proposal.proposal_id + '/decision', {
        method: 'POST',
        body: JSON.stringify({
          proposal_digest: proposal.proposal_digest,
          decision,
          reason: '',
          expires_in_seconds: 300,
          confirmed_by_user: true,
        }),
      })
      if (!response.ok) throw new Error(await parseError(response))
      setNotice(decision === 'approve' ? 'Proposal approved. Execution still requires a separate confirmation.' : 'Proposal rejected.')
      await load()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function revokeApproval(proposal: Proposal) {
    if (!proposal.approval_id) return
    setBusy(true)
    setError(null)
    try {
      const response = await apiRequest('/governance/approvals/' + proposal.approval_id, { method: 'DELETE' })
      if (!response.ok) throw new Error(await parseError(response))
      setNotice('Approval revoked. The proposal returned to pending review.')
      await load()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function createGrant(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const response = await apiRequest('/governance/capability-grants', {
        method: 'POST',
        body: JSON.stringify({
          actor_kind: 'agent',
          actor_id: agentId,
          capability,
          reason: grantReason,
          expires_at: grantExpiry ? new Date(grantExpiry).toISOString() : null,
          confirmed_by_user: true,
        }),
      })
      if (!response.ok) throw new Error(await parseError(response))
      setNotice('Capability ' + capability + ' granted to ' + agentId + '.')
      setGrantReason('')
      await load()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function registerWorkspace(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const response = await apiRequest('/governance/workspaces', {
        method: 'POST',
        body: JSON.stringify({
          name: workspaceName,
          root_path: workspacePath,
          confirmed_by_user: true,
        }),
      })
      if (!response.ok) throw new Error(await parseError(response))
      const workspace = await response.json() as Workspace
      setNotice('Workspace approved: ' + workspace.name)
      setWorkspaceName('')
      setWorkspacePath('')
      await load()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function disableWorkspace(workspace: Workspace) {
    setBusy(true)
    setError(null)
    try {
      const response = await apiRequest('/governance/workspaces/' + workspace.workspace_id, { method: 'DELETE' })
      if (!response.ok) throw new Error(await parseError(response))
      setNotice('Workspace disabled. New executions cannot access it.')
      await load()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function executeProposal(proposal: Proposal) {
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const response = await apiRequest('/execution/proposals/' + proposal.proposal_id + '/execute', {
        method: 'POST',
        body: JSON.stringify({ confirmed_by_user: true }),
      })
      if (!response.ok) throw new Error(await parseError(response))
      const result = await response.json() as ExecutionResult
      setExecutionResults((current) => ({ ...current, [proposal.proposal_id]: result }))
      setNotice(result.state === 'SUCCEEDED'
        ? (result.replayed ? 'Returned the stored execution result; no action was repeated.' : 'Execution completed successfully.')
        : 'Execution ended: ' + result.state + (result.error ? ' · ' + result.error.code : ''))
      await load()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function revokeGrant(grant: Grant) {
    setBusy(true)
    setError(null)
    try {
      const response = await apiRequest('/governance/capability-grants/' + grant.grant_id, { method: 'DELETE' })
      if (!response.ok) throw new Error(await parseError(response))
      setNotice(grant.capability + ' revoked from ' + grant.actor_id + '.')
      await load()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="governance-panel">
      <div className="panel-kicker">05 / GOVERNANCE ENGINE</div>
      <div className="memory-section-heading"><h2>Action control</h2><span>USER AUTHORITY · DEFAULT DENY</span></div>
      <p className="memory-note">Agents can propose actions. Only the user can grant capabilities, approve consequential actions and explicitly start execution. Approval and execution are separate steps; filesystem adapters are confined to registered workspace roots.</p>

      <div className="governance-columns">
        <form className="governance-form" onSubmit={createProposal}>
          <h3>NEW ACTION PROPOSAL</h3>
          <label>ACTION TYPE<input value={actionType} onChange={(event) => setActionType(event.target.value)} minLength={3} maxLength={64} required /></label>
          <label>REGISTERED ADAPTER
            <select value={adapterId} onChange={(event) => setAdapterId(event.target.value)}>
              {catalog.adapters.map((adapter) => <option key={adapter.tool_id} value={adapter.tool_id}>{adapter.tool_id}</option>)}
            </select>
          </label>
          {selectedAdapter && <div className="governance-adapter-info"><span>{selectedAdapter.description}</span><span>Effect: {selectedAdapter.side_effect} · Risk: {selectedAdapter.risk_class} · Approval: {selectedAdapter.requires_approval ? 'required' : 'not required'}</span><span>Capabilities: {selectedAdapter.required_capabilities.join(', ')}</span><pre>{JSON.stringify(selectedAdapter.input_schema, null, 2)}</pre></div>}
          <label>PARAMETERS — JSON OBJECT<textarea rows={5} value={parameters} onChange={(event) => setParameters(event.target.value)} spellCheck={false} /></label>
          {selectedAdapter?.requires_workspace && <label>APPROVED WORKSPACE
            <select value={workspaceId} onChange={(event) => setWorkspaceId(event.target.value)} required>
              {workspaces.filter((item) => item.status === 'active').map((item) => <option key={item.workspace_id} value={item.workspace_id}>{item.name}</option>)}
            </select>
          </label>}
          {selectedAdapter?.requires_workspace && workspaces.every((item) => item.status !== 'active') && <p className="memory-note">Register an approved workspace before proposing this action.</p>}
          <label>RATIONALE<input value={rationale} onChange={(event) => setRationale(event.target.value)} maxLength={1000} placeholder="Why is this action needed?" /></label>
          <label>EXPECTED SIDE EFFECTS — ONE PER LINE<textarea rows={2} value={effects} onChange={(event) => setEffects(event.target.value)} /></label>
          <label className="governance-check"><input type="checkbox" checked={reversible} onChange={(event) => setReversible(event.target.checked)} /> Action is reversible</label>
          <button type="submit" disabled={busy || !selectedAdapter || Boolean(selectedAdapter.requires_workspace && !workspaceId)}>SUBMIT ACTION PROPOSAL</button>
        </form>

        <form className="governance-form" onSubmit={createGrant}>
          <h3>AGENT CAPABILITY GRANT</h3>
          <label>REGISTERED AGENT
            <select value={agentId} onChange={(event) => setAgentId(event.target.value)}>
              {catalog.agents.map((agent) => <option key={agent.id} value={agent.id}>{agent.name}</option>)}
            </select>
          </label>
          <label>CAPABILITY
            <select value={capability} onChange={(event) => setCapability(event.target.value)}>
              {availableCapabilities.map((item) => <option key={item} value={item}>{item}</option>)}
            </select>
          </label>
          <label>EXPIRY — OPTIONAL<input type="datetime-local" value={grantExpiry} onChange={(event) => setGrantExpiry(event.target.value)} /></label>
          <label>REASON<input value={grantReason} onChange={(event) => setGrantReason(event.target.value)} maxLength={300} /></label>
          <button type="submit" disabled={busy || !agentId || !capability}>GRANT CAPABILITY</button>
          <p className="memory-note">Grant only the capability required for a specific task. No agent receives capabilities by default. The registered agent manifest must also allow the adapter; a grant alone does not expand its tool list.</p>
        </form>

        <form className="governance-form" onSubmit={registerWorkspace}>
          <h3>APPROVED WORKSPACE REGISTRY</h3>
          <label>WORKSPACE NAME<input value={workspaceName} onChange={(event) => setWorkspaceName(event.target.value)} maxLength={100} required /></label>
          <label>EXISTING DIRECTORY PATH<input value={workspacePath} onChange={(event) => setWorkspacePath(event.target.value)} maxLength={1024} placeholder="/home/user/Projects/my-project" required /></label>
          <button type="submit" disabled={busy || !workspaceName.trim() || !workspacePath.trim()}>APPROVE WORKSPACE ROOT</button>
          <p className="memory-note">Only the selected directory is exposed to filesystem adapters. System roots and sensitive directories are blocked. Disabling a workspace blocks new executions.</p>
        </form>
      </div>

      {error && <p className="panel-error">{error}</p>}
      {notice && <p className="governance-notice">{notice}</p>}

      <div className="memory-section-heading"><h3>Action proposals</h3><span>{proposals.length} RECORDED</span></div>
      <div className="governance-list">
        {proposals.map((proposal) => (
          <article className="governance-item" key={proposal.proposal_id}>
            <div className="governance-item-main">
              <div className="governance-item-title"><strong>{proposal.action_type}</strong><span className={'governance-risk risk-' + proposal.risk_class}>{proposal.risk_class.toUpperCase()}</span><span className="governance-status">{proposal.status.replace('_', ' ').toUpperCase()}</span></div>
              <span>{proposal.adapter} · v{proposal.adapter_version} · {proposal.proposal_id}</span>
              {proposal.rationale_summary && <p>{proposal.rationale_summary}</p>}
              <pre>{JSON.stringify(proposal.parameters, null, 2)}</pre>
              <span>Digest: {proposal.proposal_digest}</span>
              {proposal.approval_expires_at && <span>Approval expiry: {new Date(proposal.approval_expires_at).toLocaleString()}</span>}
            </div>
            <div className="governance-actions">
              {proposal.status === 'pending_approval' && <><button disabled={busy} onClick={() => void decide(proposal, 'approve')}>APPROVE</button><button className="secondary" disabled={busy} onClick={() => void decide(proposal, 'reject')}>REJECT</button></>}
              {proposal.status === 'approved' && proposal.approval_id && <button className="secondary" disabled={busy} onClick={() => void revokeApproval(proposal)}>REVOKE APPROVAL</button>}
              {(proposal.status === 'ready' || proposal.status === 'approved') && <button disabled={busy} onClick={() => void executeProposal(proposal)}>EXECUTE</button>}
              {proposal.status === 'executed' && <button className="secondary" disabled={busy} onClick={() => void executeProposal(proposal)}>REPLAY RESULT</button>}
            </div>
            {executionResults[proposal.proposal_id] && <pre className="governance-execution-result">{JSON.stringify(executionResults[proposal.proposal_id], null, 2)}</pre>}
          </article>
        ))}
        {proposals.length === 0 && <p className="memory-note">No action proposals recorded.</p>}
      </div>

      <div className="memory-section-heading"><h3>Capability grants</h3><span>{grants.filter((grant) => grant.active).length} ACTIVE</span></div>
      <div className="governance-list">
        {grants.map((grant) => (
          <article className="governance-item compact" key={grant.grant_id}>
            <div className="governance-item-main"><strong>{grant.actor_id} · {grant.capability}</strong><span>{grant.reason || 'No reason supplied'} · {grant.expires_at ? 'Expires ' + new Date(grant.expires_at).toLocaleString() : 'No expiry'}</span><span>{grant.active ? 'ACTIVE' : grant.revoked_at ? 'REVOKED' : 'EXPIRED'}</span></div>
            {grant.active && <button className="secondary" disabled={busy} onClick={() => void revokeGrant(grant)}>REVOKE</button>}
          </article>
        ))}
        {grants.length === 0 && <p className="memory-note">No agent capabilities granted.</p>}
      </div>

      <div className="memory-section-heading"><h3>Approved workspaces</h3><span>{workspaces.filter((item) => item.status === 'active').length} ACTIVE</span></div>
      <div className="governance-list">
        {workspaces.map((workspace) => (
          <article className="governance-item compact" key={workspace.workspace_id}>
            <div className="governance-item-main"><strong>{workspace.name}</strong><span>{workspace.root_path}</span><span>{workspace.status.toUpperCase()} · {workspace.workspace_id}</span></div>
            {workspace.status === 'active' && <button className="secondary" disabled={busy} onClick={() => void disableWorkspace(workspace)}>DISABLE</button>}
          </article>
        ))}
        {workspaces.length === 0 && <p className="memory-note">No workspace roots have been approved.</p>}
      </div>

      <div className="memory-section-heading"><h3>Governance audit</h3><span>LAST {audit.length} EVENTS</span></div>
      <div className="governance-audit">
        {audit.map((event) => <div key={event.event_id}><strong>{event.event_type}</strong><span>{event.actor} · {new Date(event.occurred_at).toLocaleString()}</span><code>{JSON.stringify(event.metadata)}</code></div>)}
      </div>
    </section>
  )
}

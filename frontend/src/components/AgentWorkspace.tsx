import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react'
import { apiRequest } from '../lib/api'

type AgentManifest = {
  id: string; name: string; version: string; description: string
  capabilities: string[]; max_concurrency: number; max_delegation_depth: number
  allowed_tools: string[]; requires_governance: boolean
}
type WorkflowTask = {
  task_id: string; agent_id: string; objective: string; state: string
  attempt: number; dependencies: string[]; output: Record<string, unknown> | null; error: string | null
}
type Workspace = { workspace_id: string; name: string; status: 'active' | 'disabled' }
type Workflow = {
  workflow_id: string; state: string; goal: string; tasks: WorkflowTask[]
  result: Record<string, unknown> | null; created_at: string; updated_at: string
}
const terminal = new Set(['SUCCEEDED', 'FAILED', 'CANCELLED', 'ABANDONED'])
const active = new Set(['CREATED', 'QUEUED', 'RUNNING', 'WAITING', 'CANCEL_REQUESTED'])

function State({ value }: { value: string }) {
  const tone = value === 'SUCCEEDED' ? 'state-good' : ['FAILED', 'ABANDONED'].includes(value) ? 'state-bad' : active.has(value) ? 'state-active' : 'state-muted'
  return <span className={'workflow-state ' + tone}>{value.replaceAll('_', ' ')}</span>
}

export default function AgentWorkspace() {
  const [agents, setAgents] = useState<AgentManifest[]>([])
  const [workflows, setWorkflows] = useState<Workflow[]>([])
  const [selected, setSelected] = useState<Workflow | null>(null)
  const [goal, setGoal] = useState('')
  const [priority, setPriority] = useState(5)
  const [maxRuntime, setMaxRuntime] = useState(120)
  const [maxTokens, setMaxTokens] = useState(8192)
  const [maxTasks, setMaxTasks] = useState(20)
  const [workspaces, setWorkspaces] = useState<Workspace[]>([])
  const [actionWorkspaceId, setActionWorkspaceId] = useState('')
  const [allowActionProposals, setAllowActionProposals] = useState(false)
  const [maxActionProposals, setMaxActionProposals] = useState(2)
  const [busy, setBusy] = useState(false)
  const [runningId, setRunningId] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [lastUpdated, setLastUpdated] = useState<string | null>(null)
  const selectedIdRef = useRef<string | null>(null)

  useEffect(() => { selectedIdRef.current = selected?.workflow_id ?? null }, [selected])

  const loadAgents = useCallback(async () => {
    const response = await apiRequest('/agents')
    if (!response.ok) throw new Error('Agent registry unavailable (HTTP ' + response.status + ')')
    const body = await response.json() as { agents: AgentManifest[] }
    setAgents(body.agents)
  }, [])

  const loadWorkspaces = useCallback(async () => {
    const response = await apiRequest('/governance/workspaces')
    if (!response.ok) throw new Error('Approved workspace registry unavailable (HTTP ' + response.status + ')')
    const rows = await response.json() as Workspace[]
    const activeRows = rows.filter((item) => item.status === 'active')
    setWorkspaces(rows)
    setActionWorkspaceId((current) => activeRows.some((item) => item.workspace_id === current)
      ? current : activeRows[0]?.workspace_id || '')
  }, [])

  const refreshWorkflows = useCallback(async () => {
    const response = await apiRequest('/workflows?limit=50&offset=0')
    if (!response.ok) throw new Error('Workflow history unavailable (HTTP ' + response.status + ')')
    const body = await response.json() as { items: Workflow[]; limit: number; offset: number }
    const rows = body.items
    setWorkflows(rows)
    const selectedId = selectedIdRef.current
    if (selectedId) setSelected(rows.find((row) => row.workflow_id === selectedId) ?? null)
    setLastUpdated(new Date().toLocaleTimeString())
  }, [])

  useEffect(() => {
    let alive = true
    loadAgents().catch((reason: Error) => { if (alive) setError(reason.message) })
    loadWorkspaces().catch((reason: Error) => { if (alive) setError(reason.message) })
    refreshWorkflows().catch((reason: Error) => { if (alive) setError(reason.message) })
    return () => { alive = false }
  }, [loadAgents, loadWorkspaces, refreshWorkflows])

  useEffect(() => {
    if (!workflows.some((item) => !terminal.has(item.state))) return
    const timer = window.setInterval(() => {
      void refreshWorkflows().catch((reason: Error) => setError(reason.message))
    }, 2500)
    return () => window.clearInterval(timer)
  }, [workflows, refreshWorkflows])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (goal.trim().length < 5) return
    setBusy(true)
    setError(null)
    try {
      const response = await apiRequest('/workflows', {
        method: 'POST',
        body: JSON.stringify({
          goal: goal.trim(), priority,
          budget: { max_runtime_seconds: maxRuntime, max_inference_tokens: maxTokens, max_tasks: maxTasks, max_delegation_depth: 3, max_retries: 2 },
          idempotency_key: crypto.randomUUID(), requested_capabilities: [],
          ...(allowActionProposals ? { action_proposals: { workspace_id: actionWorkspaceId, max_proposals: maxActionProposals } } : {}),
        }),
      })
      if (!response.ok) throw new Error('Workflow submission rejected (HTTP ' + response.status + '): ' + await response.text())
      const row = await response.json() as Workflow
      setWorkflows((current) => [row, ...current.filter((item) => item.workflow_id !== row.workflow_id)])
      setSelected(row)
      setGoal('')
    } catch (reason) { setError((reason as Error).message) }
    finally { setBusy(false) }
  }

  async function run(workflow: Workflow) {
    setRunningId(workflow.workflow_id); setError(null)
    try {
      const response = await apiRequest('/workflows/' + workflow.workflow_id + '/run', { method: 'POST' })
      if (!response.ok) throw new Error('Workflow execution failed (HTTP ' + response.status + '): ' + await response.text())
      const row = await response.json() as Workflow
      setWorkflows((current) => [row, ...current.filter((item) => item.workflow_id !== row.workflow_id)])
      setSelected(row)
    } catch (reason) { setError((reason as Error).message) }
    finally { setRunningId(null) }
  }

  async function cancel(workflow: Workflow) {
    if (!window.confirm('Request cancellation for this workflow?')) return
    setBusy(true)
    try {
      const response = await apiRequest('/workflows/' + workflow.workflow_id + '/cancel', { method: 'POST' })
      if (!response.ok) throw new Error('Cancellation request failed (HTTP ' + response.status + ')')
      const row = await response.json() as Workflow
      setWorkflows((current) => current.map((item) => item.workflow_id === row.workflow_id ? row : item))
      setSelected(row)
    } catch (reason) { setError((reason as Error).message) }
    finally { setBusy(false) }
  }

  return <section className="agent-workspace">
    <div className="panel-heading"><div><small>ORCHESTRATION / REGISTERED AGENTS</small><h2>Agent workspace</h2></div><span className="panel-state">{agents.length} REGISTERED AGENTS</span></div>
    <p className="workspace-intro">Agents are registered runtime manifests. Submit a goal to create a durable workflow, then explicitly run it. Consequential operations remain behind Governance approval.</p>
    <div className="agent-catalog">
      {agents.map((agent) => <article className="agent-card" key={agent.id}>
        <div className="agent-card-top"><strong>{agent.name}</strong><span>v{agent.version}</span></div><p>{agent.description}</p>
        <div className="agent-capabilities">{agent.capabilities.map((capability) => <span key={capability}>{capability}</span>)}</div>
        <small>{agent.requires_governance ? 'GOVERNANCE REQUIRED' : 'STANDARD AGENT'} · {agent.allowed_tools.length} ALLOWED TOOLS</small>
      </article>)}
      {!agents.length && <p className="workspace-muted">No agent manifests returned by the backend.</p>}
    </div>
    <div className="workflow-layout">
      <form className="workflow-form" onSubmit={submit}>
        <div><small>NEW WORKFLOW</small><h3>Submit a goal</h3></div>
        <label>OBJECTIVE<textarea value={goal} onChange={(event) => setGoal(event.target.value)} minLength={5} maxLength={12000} rows={5} required placeholder="Describe the outcome you need. The planner allocates work to registered agents." /></label>
        <div className="workflow-form-grid">
          <label>PRIORITY<select value={priority} onChange={(event) => setPriority(Number(event.target.value))}>{Array.from({ length: 10 }, (_, index) => <option value={index + 1} key={index}>{index + 1}</option>)}</select></label>
          <label>MAX RUNTIME<select value={maxRuntime} onChange={(event) => setMaxRuntime(Number(event.target.value))}><option value={60}>60 seconds</option><option value={120}>2 minutes</option><option value={300}>5 minutes</option><option value={600}>10 minutes</option><option value={1800}>30 minutes</option></select></label>
          <label>INFERENCE TOKENS<select value={maxTokens} onChange={(event) => setMaxTokens(Number(event.target.value))}><option value={2048}>2,048</option><option value={4096}>4,096</option><option value={8192}>8,192</option><option value={16384}>16,384</option></select></label>
          <label>MAX TASKS<select value={maxTasks} onChange={(event) => setMaxTasks(Number(event.target.value))}><option value={5}>5</option><option value={10}>10</option><option value={20}>20</option><option value={50}>50</option><option value={100}>100</option></select></label>
        </div>
        <div className="workflow-action-optin">
          <label><input type="checkbox" checked={allowActionProposals} disabled={!workspaces.some((item) => item.status === 'active') || !agents.some((item) => item.allowed_tools.length > 0)} onChange={(event) => setAllowActionProposals(event.target.checked)} /> ALLOW AGENTS TO SUBMIT ACTION PROPOSALS</label>
          {!workspaces.some((item) => item.status === 'active') && <p>Register an active workspace in Governance before enabling action proposals.</p>}
          {!agents.some((item) => item.allowed_tools.length > 0) && <p>All current agent manifests have empty tool allowlists. Proposal intake remains disabled until an agent is explicitly allowlisted in the trusted manifest.</p>}
          {allowActionProposals && <div className="workflow-action-options">
            <label>APPROVED WORKSPACE<select value={actionWorkspaceId} onChange={(event) => setActionWorkspaceId(event.target.value)} required>{workspaces.filter((item) => item.status === 'active').map((item) => <option key={item.workspace_id} value={item.workspace_id}>{item.name}</option>)}</select></label>
            <label>MAX PROPOSALS<select value={maxActionProposals} onChange={(event) => setMaxActionProposals(Number(event.target.value))}><option value={1}>1</option><option value={2}>2</option><option value={3}>3</option></select></label>
          </div>}
          <button type="button" className="secondary" onClick={() => void loadWorkspaces().catch((reason: Error) => setError(reason.message))}>REFRESH APPROVED WORKSPACES</button>
          <p>Opt-in permits proposal submission only. Governance approval and explicit execution remain separate user actions.</p>
        </div>
        <button type="submit" disabled={busy || goal.trim().length < 5 || Boolean(allowActionProposals && !actionWorkspaceId)}>{busy ? 'SUBMITTING…' : 'SUBMIT WORKFLOW'}</button>
        <p className="fine-print">Submission creates a durable workflow. It does not execute it. Run is a separate explicit action. Memory and action-proposal access are not requested by default.</p>
      </form>
      <div className="workflow-history">
        <div className="workflow-history-heading"><div><small>DURABLE EXECUTION RECORDS</small><h3>Workflow history</h3></div><button type="button" className="secondary" onClick={() => void refreshWorkflows().catch((reason: Error) => setError(reason.message))}>REFRESH</button></div>
        {!workflows.length && <p className="workspace-muted">No workflows loaded in this page session. Submit a goal to begin.</p>}
        {workflows.map((workflow) => <button type="button" className={'workflow-row' + (selected?.workflow_id === workflow.workflow_id ? ' selected' : '')} key={workflow.workflow_id} onClick={() => setSelected(workflow)}>
          <span><strong>{workflow.goal}</strong><small>{workflow.workflow_id}</small></span><State value={workflow.state} />
        </button>)}
        {lastUpdated && <p className="fine-print">STATUS POLLED · {lastUpdated} · 2.5 SECOND INTERVAL WHILE ACTIVE</p>}
      </div>
    </div>
    {selected && <div className="workflow-detail">
      <div className="workflow-history-heading"><div><small>WORKFLOW DETAIL</small><h3>{selected.goal}</h3></div><State value={selected.state} /></div>
      <div className="workflow-actions">
        {!terminal.has(selected.state) && selected.state !== 'RUNNING' && <button type="button" disabled={runningId !== null} onClick={() => void run(selected)}>{runningId === selected.workflow_id ? 'STARTING…' : 'RUN WORKFLOW'}</button>}
        {active.has(selected.state) && <button type="button" className="secondary" disabled={busy} onClick={() => void cancel(selected)}>REQUEST CANCELLATION</button>}
      </div>
      <div className="workflow-tasks">{selected.tasks.map((task) => <article className="workflow-task" key={task.task_id}>
        <div className="workflow-task-heading"><strong>{task.agent_id}</strong><State value={task.state} /></div><p>{task.objective}</p><small>ATTEMPT {task.attempt} · {task.dependencies.length} DEPENDENCIES · {task.task_id}</small>
        {task.error && <p className="panel-error">{task.error}</p>}{task.output && <pre>{JSON.stringify(task.output, null, 2)}</pre>}
      </article>)}</div>
      {selected.result && <><h4 className="result-heading">WORKFLOW RESULT</h4><pre className="workflow-result">{JSON.stringify(selected.result, null, 2)}</pre></>}
      <p className="fine-print">Execution visibility uses persisted status polling. Live WebSocket events are not currently exposed by the backend.</p>
    </div>}
    {error && <p className="panel-error" role="alert">{error}</p>}
  </section>
}

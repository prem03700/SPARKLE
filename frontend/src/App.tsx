import { useEffect, useMemo, useState } from 'react'
import { BrowserRouter, Link, Navigate, NavLink, Route, Routes, useLocation } from 'react-router-dom'
import { bootstrapLocalSession } from './lib/api'
import IdentityPanel from './components/IdentityPanel'
import ConversationPanel from './components/ConversationPanel'
import MemoryPanel from './components/MemoryPanel'
import KnowledgePanel from './components/KnowledgePanel'
import GovernancePanel from './components/GovernancePanel'
import AgentWorkspace from './components/AgentWorkspace'
import AuditTimeline from './components/AuditTimeline'

type Health = { status: string; service: string; version: string; request_id: string }
type MemorySeed = { content: string; sourceRef: string; revision: number }

type WorkspaceLink = {
  label: string
  path: string
  icon: string
  availability: 'live' | 'partial' | 'planned'
}

const workspaceGroups: { title: string; items: WorkspaceLink[] }[] = [
  { title: 'OVERVIEW', items: [
    { label: 'Dashboard', path: '/dashboard', icon: '⌂', availability: 'partial' },
  ] },
  { title: 'INTELLIGENCE', items: [
    { label: 'AI Conversation', path: '/conversation', icon: '◉', availability: 'live' },
    { label: 'Personal Memory', path: '/memory', icon: '◇', availability: 'live' },
    { label: 'Knowledge Library', path: '/knowledge', icon: '▤', availability: 'live' },
    { label: 'Research Workspace', path: '/research', icon: '⌕', availability: 'planned' },
    { label: 'Learning Workspace', path: '/learning', icon: '▱', availability: 'planned' },
  ] },
  { title: 'EXECUTION', items: [
    { label: 'Agent Workspace', path: '/agents', icon: '⌘', availability: 'live' },
    { label: 'Task Manager', path: '/tasks', icon: '☷', availability: 'partial' },
    { label: 'Coding Workspace', path: '/coding', icon: '‹›', availability: 'planned' },
    { label: 'R&D Workspace', path: '/rnd', icon: '⌬', availability: 'planned' },
    { label: 'Automation Manager', path: '/automations', icon: '⟳', availability: 'planned' },
  ] },
  { title: 'CONTROL', items: [
    { label: 'System Settings', path: '/settings', icon: '⚙', availability: 'partial' },
    { label: 'Security & Permissions', path: '/security', icon: '⛨', availability: 'live' },
    { label: 'Audit Timeline', path: '/audit', icon: '≋', availability: 'live' },
  ] },
]

const allWorkspaces = workspaceGroups.flatMap((group) => group.items)

function Availability({ value }: { value: WorkspaceLink['availability'] }) {
  return <span className={'nav-availability nav-' + value} title={value === 'live' ? 'Connected to implemented backend capability' : value === 'partial' ? 'Partially implemented' : 'Not implemented yet'} aria-label={value === 'live' ? 'Available' : value === 'partial' ? 'Partial' : 'Planned'} />
}

function Dashboard({ health, sessionReady }: { health: Health | null; sessionReady: boolean }) {
  const cards = [
    { label: 'Conversation', detail: 'Consent-gated local model interaction.', to: '/conversation', state: 'CONNECTED' },
    { label: 'Agent orchestration', detail: 'Submit durable workflows and inspect execution.', to: '/agents', state: 'CONNECTED' },
    { label: 'Personal memory', detail: 'Review proposed memories and search approved records.', to: '/memory', state: 'CONNECTED' },
    { label: 'Knowledge library', detail: 'Register sources, index documents and inspect evidence.', to: '/knowledge', state: 'CONNECTED' },
    { label: 'Governance', detail: 'Review proposals, grants and approved workspaces.', to: '/security', state: 'CONNECTED' },
    { label: 'Audit timeline', detail: 'Inspect persisted Governance audit events.', to: '/audit', state: 'CONNECTED' },
  ]
  return <section className="dashboard-workspace">
    <div className="dashboard-hero">
      <div><small>STRATEGIC PERSONAL AI / GEN 4</small><h2>Think clearly.<br /><em>Execute deliberately.</em></h2><p>One governed environment for personal intelligence, knowledge and execution. Local-first by design.</p></div>
      <div className="dashboard-health">
        <div><span>CORE API</span><strong className={health ? 'ok' : 'bad'}>{health ? 'CONNECTED · ' + health.version : 'UNAVAILABLE'}</strong></div>
        <div><span>LOCAL SESSION</span><strong className={sessionReady ? 'ok' : 'bad'}>{sessionReady ? 'SECURED' : 'UNAVAILABLE'}</strong></div>
      </div>
    </div>
    <div className="dashboard-section-heading"><div><small>WORKSPACE LAUNCHER</small><h3>Continue your work</h3></div><span>6 CONNECTED AREAS</span></div>
    <div className="dashboard-launch-grid">
      {cards.map((card, index) => <Link className="dashboard-launch-card" to={card.to} key={card.to}>
        <div><span className="dashboard-card-index">0{index + 1}</span><span className="dashboard-card-state">{card.state}</span></div>
        <strong>{card.label}</strong><p>{card.detail}</p><span className="dashboard-open">OPEN WORKSPACE ↗</span>
      </Link>)}
    </div>
    <div className="dashboard-section-heading"><div><small>PLATFORM COVERAGE</small><h3>Capability status</h3></div></div>
    <div className="capability-summary">
      <p><span className="capability-dot live" /> Connected — backed by current API contracts.</p>
      <p><span className="capability-dot partial" /> Partial — functionality exists but is not a complete dedicated workspace.</p>
      <p><span className="capability-dot planned" /> Planned — no functional workspace implementation yet.</p>
    </div>
  </section>
}

function WorkspacePlaceholder({ title, description, dependency, target }: {
  title: string; description: string; dependency: string; target: string
}) {
  return <section className="workspace-placeholder">
    <div className="placeholder-icon">⌬</div>
    <small>WORKSPACE / NOT YET CONNECTED</small>
    <h2>{title}</h2>
    <p>{description}</p>
    <div className="placeholder-dependency"><span>REQUIRED BACKEND CAPABILITY</span><strong>{dependency}</strong></div>
    <p className="fine-print">This workspace is intentionally not simulated. It will become available when the backend contract and end-to-end behavior are implemented and verified.</p>
    <Link to={target} className="placeholder-link">OPEN CURRENTLY AVAILABLE WORKSPACE ↗</Link>
  </section>
}

function TaskWorkspace() {
  return <WorkspacePlaceholder
    title="Task Manager"
    description="Task state, dependencies, attempts, outputs and cancellation are currently available inside Agent Workspace at the durable workflow level. A dedicated cross-project task board is not implemented."
    dependency="Cross-workflow task query, filtering and assignment APIs"
    target="/agents"
  />
}

function SettingsWorkspace({ onAccessChange }: { onAccessChange: () => void }) {
  return <>
    <section className="workspace-context-note"><strong>Current scope:</strong> identity profile and explicit data-processing consent controls. General application preferences and device configuration are not yet exposed by the backend.</section>
    <IdentityPanel onAccessChange={onAccessChange} />
  </>
}

function AppShell({ health, sessionReady, identityRevision, memorySeed, setMemorySeed, onAccessChange }: {
  health: Health | null
  sessionReady: boolean
  identityRevision: number
  memorySeed: MemorySeed | null
  setMemorySeed: (value: MemorySeed) => void
  onAccessChange: () => void
}) {
  const location = useLocation()
  const [mobileOpen, setMobileOpen] = useState(false)
  const current = useMemo(() => allWorkspaces.find((item) => item.path === location.pathname), [location.pathname])

  useEffect(() => { setMobileOpen(false) }, [location.pathname])

  return <div className="os-shell">
    <aside className={'os-sidebar' + (mobileOpen ? ' mobile-open' : '')}>
      <Link to="/dashboard" className="os-brand"><span className="brand-mark">S</span><span><strong>SPARKLE</strong><small>GEN 4 · LOCAL OS</small></span></Link>
      <div className="sidebar-local-state"><i /> LOCAL ENVIRONMENT</div>
      <nav aria-label="Primary workspace navigation" className="workspace-nav">
        {workspaceGroups.map((group) => <div className="nav-group" key={group.title}>
          <p>{group.title}</p>
          {group.items.map((item) => <NavLink key={item.path} to={item.path} className={({ isActive }) => 'workspace-nav-link' + (isActive ? ' active' : '')} end>
            <span className="nav-icon" aria-hidden="true">{item.icon}</span><span className="nav-label">{item.label}</span><Availability value={item.availability} />
          </NavLink>)}
        </div>)}
      </nav>
      <div className="sidebar-footer"><span>SPARKLE GEN 4</span><small>LOCAL BUILD · 0.2.0</small></div>
    </aside>
    {mobileOpen && <button className="sidebar-scrim" aria-label="Close navigation" onClick={() => setMobileOpen(false)} />}
    <div className="os-main">
      <header className="os-topbar">
        <button className="mobile-nav-toggle" aria-label="Open navigation" onClick={() => setMobileOpen(true)}>☰</button>
        <div className="topbar-breadcrumb"><span>SPARKLE</span><b>/</b><strong>{current?.label ?? 'Dashboard'}</strong></div>
        <div className="topbar-runtime"><span className={health ? 'runtime-dot live' : 'runtime-dot'} />{health ? 'CORE ONLINE' : 'CORE OFFLINE'}<span className="runtime-divider" />{sessionReady ? 'SESSION SECURED' : 'SESSION LOCKED'}</div>
      </header>
      <main className="workspace-content">
        <h1 className="visually-hidden">{current?.label ?? 'Dashboard'}</h1>
        {!sessionReady ? <section className="session-gate" role="status"><div className="placeholder-icon">S</div><h2>Establishing local session</h2><p>Your private workspace will appear after the local browser session is secured.</p></section> : <Routes>
          <Route path="/" element={<Navigate to="/dashboard" replace />} />
          <Route path="/dashboard" element={<Dashboard health={health} sessionReady={sessionReady} />} />
          <Route path="/conversation" element={<ConversationPanel refreshKey={identityRevision} onProposeMemory={(content, sourceRef) => setMemorySeed({ content, sourceRef, revision: (memorySeed?.revision ?? 0) + 1 })} />} />
          <Route path="/agents" element={<AgentWorkspace />} />
          <Route path="/tasks" element={<TaskWorkspace />} />
          <Route path="/memory" element={<MemoryPanel refreshKey={identityRevision} seed={memorySeed} />} />
          <Route path="/knowledge" element={<KnowledgePanel refreshKey={identityRevision} />} />
          <Route path="/research" element={<WorkspacePlaceholder title="Research Workspace" description="Evidence-led research project management, source evaluation and research synthesis are not yet available as a dedicated workspace." dependency="Research project, source collection and evidence synthesis APIs" target="/knowledge" />} />
          <Route path="/learning" element={<WorkspacePlaceholder title="Learning Workspace" description="Personal curricula, lessons, assessments and learning progress are not yet connected to a backend capability." dependency="Curriculum, lesson, assessment and progress APIs" target="/conversation" />} />
          <Route path="/coding" element={<WorkspacePlaceholder title="Coding Workspace" description="A governed code workspace with repository context, editor integration, patch review and test execution is not implemented yet." dependency="Repository workspace, code artifact and test execution APIs" target="/agents" />} />
          <Route path="/rnd" element={<WorkspacePlaceholder title="R&D Workspace" description="Experiment tracking, hypotheses, research artifacts and reproducibility controls are not yet implemented." dependency="Experiment registry, artifact storage and reproducibility APIs" target="/research" />} />
          <Route path="/automations" element={<WorkspacePlaceholder title="Automation Manager" description="Recurring triggers, schedules, execution policies and automation history are not yet available as a user-facing backend contract." dependency="Automation definition, scheduler and run-history APIs" target="/agents" />} />
          <Route path="/settings" element={<SettingsWorkspace onAccessChange={onAccessChange} />} />
          <Route path="/security" element={<GovernancePanel />} />
          <Route path="/audit" element={<AuditTimeline />} />
          <Route path="*" element={<Navigate to="/dashboard" replace />} />
        </Routes>}
      </main>
    </div>
  </div>
}

export default function App() {
  const [health, setHealth] = useState<Health | null>(null)
  const [sessionReady, setSessionReady] = useState(false)
  const [identityRevision, setIdentityRevision] = useState(0)
  const [memorySeed, setMemorySeed] = useState<MemorySeed | null>(null)

  useEffect(() => {
    bootstrapLocalSession().then(() => setSessionReady(true)).catch(() => setSessionReady(false))
    fetch('/api/v1/health')
      .then(async (response) => {
        if (!response.ok) throw new Error('Health API returned HTTP ' + response.status)
        return await response.json() as Health
      })
      .then(setHealth)
      .catch(() => setHealth(null))
  }, [])

  return <BrowserRouter>
    <AppShell
      health={health}
      sessionReady={sessionReady}
      identityRevision={identityRevision}
      memorySeed={memorySeed}
      setMemorySeed={setMemorySeed}
      onAccessChange={() => setIdentityRevision((value) => value + 1)}
    />
  </BrowserRouter>
}

import { useCallback, useEffect, useState } from 'react'
import { apiRequest } from '../lib/api'

type AuditEvent = {
  event_id: string
  event_type: string
  actor: string
  subject_id: string
  occurred_at: string
  correlation_id: string | null
  metadata: Record<string, unknown>
}

export default function AuditTimeline() {
  const [events, setEvents] = useState<AuditEvent[]>([])
  const [busy, setBusy] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    setBusy(true)
    setError(null)
    try {
      const response = await apiRequest('/governance/audit?limit=100')
      if (!response.ok) throw new Error('Audit timeline unavailable (HTTP ' + response.status + ')')
      setEvents(await response.json() as AuditEvent[])
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }, [])

  useEffect(() => { void load() }, [load])

  return <section className="audit-workspace">
    <div className="panel-heading">
      <div><small>CONTROL PLANE / GOVERNANCE JOURNAL</small><h2>Audit timeline</h2></div>
      <button type="button" className="audit-refresh" onClick={() => void load()} disabled={busy}>REFRESH</button>
    </div>
    <p className="workspace-intro">Events are read from the persisted Governance audit API. This timeline does not fabricate agent activity or infer events from UI actions.</p>
    {error && <p className="panel-error" role="alert">{error}</p>}
    {busy && <p className="workspace-muted">Loading persisted audit events…</p>}
    {!busy && events.length === 0 && <p className="workspace-muted">No Governance audit events are currently recorded.</p>}
    <div className="audit-event-list">
      {events.map((event) => <article className="audit-event" key={event.event_id}>
        <div className="audit-event-marker" aria-hidden="true" />
        <div className="audit-event-body">
          <div className="audit-event-heading"><strong>{event.event_type.replaceAll('_', ' ')}</strong><time dateTime={event.occurred_at}>{new Date(event.occurred_at).toLocaleString()}</time></div>
          <p>Actor: {event.actor}</p>
          <p>Subject: <code>{event.subject_id}</code></p>
          {event.correlation_id && <p>Correlation: <code>{event.correlation_id}</code></p>}
          <details><summary>Event metadata</summary><pre>{JSON.stringify(event.metadata, null, 2)}</pre></details>
        </div>
      </article>)}
    </div>
    <p className="fine-print">Showing up to 100 most recent events. Pagination and cross-domain execution events are not currently exposed by the backend contract.</p>
  </section>
}

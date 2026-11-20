import { useEffect, useState, type FormEvent } from 'react'
import { apiRequest } from '../lib/api'

type Conversation = {
  conversation_id: string
  title: string
  created_at: string
  updated_at: string
  message_count: number
}

type Message = {
  message_id: string
  role: 'user' | 'assistant'
  content: string
  status: 'complete' | 'failed'
  model_id: string | null
  error_code: string | null
  created_at: string
  output_trust: 'untrusted' | null
}

type Detail = {
  conversation_id: string
  title: string
  created_at: string
  updated_at: string
  messages: Message[]
}

type Gate = 'checking' | 'profile-required' | 'consent-required' | 'ready' | 'error'

export default function ConversationPanel({
  refreshKey,
  onProposeMemory,
}: {
  refreshKey: number
  onProposeMemory: (content: string, messageId: string) => void
}) {
  const [gate, setGate] = useState<Gate>('checking')
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [active, setActive] = useState<Detail | null>(null)
  const [draft, setDraft] = useState('')
  const [pendingTurnKey, setPendingTurnKey] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function loadDetail(id: string) {
    const response = await apiRequest(`/conversations/${id}`)
    if (!response.ok) throw new Error(`Conversation load failed (HTTP ${response.status})`)
    setActive((await response.json()) as Detail)
  }

  async function loadAccess() {
    setGate('checking')
    setError(null)
    try {
      const profile = await apiRequest('/identity/profile')
      if (profile.status === 404) {
        setGate('profile-required')
        setConversations([])
        setActive(null)
        return
      }
      if (!profile.ok) throw new Error(`Identity check failed (HTTP ${profile.status})`)
      const consent = await apiRequest(
        '/identity/consents/status?purpose=local_model_processing&scope=ollama',
      )
      if (!consent.ok) throw new Error(`Consent check failed (HTTP ${consent.status})`)
      const status = (await consent.json()) as { allowed: boolean }
      if (!status.allowed) {
        setGate('consent-required')
        setConversations([])
        setActive(null)
        return
      }
      setGate('ready')
      const list = await apiRequest('/conversations')
      if (!list.ok) throw new Error(`Conversation list failed (HTTP ${list.status})`)
      const rows = (await list.json()) as Conversation[]
      setConversations(rows)
      if (active && rows.some((row) => row.conversation_id === active.conversation_id)) {
        await loadDetail(active.conversation_id)
      } else if (rows.length > 0) {
        await loadDetail(rows[0].conversation_id)
      } else {
        setActive(null)
      }
    } catch (reason) {
      setGate('error')
      setError((reason as Error).message)
    }
  }

  useEffect(() => {
    void loadAccess()
  }, [refreshKey])

  async function createConversation() {
    setBusy(true)
    setError(null)
    try {
      const response = await apiRequest('/conversations', {
        method: 'POST',
        body: JSON.stringify({ title: 'New conversation' }),
      })
      if (!response.ok) throw new Error(`Conversation creation failed (HTTP ${response.status})`)
      const row = (await response.json()) as Conversation
      setConversations((current) => [row, ...current])
      await loadDetail(row.conversation_id)
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function sendMessage(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!active || !draft.trim()) return
    setBusy(true)
    setError(null)
    const idempotencyKey = pendingTurnKey ?? crypto.randomUUID()
    setPendingTurnKey(idempotencyKey)
    try {
      const response = await apiRequest(`/conversations/${active.conversation_id}/messages`, {
        method: 'POST',
        headers: { 'Idempotency-Key': idempotencyKey },
        body: JSON.stringify({ content: draft.trim() }),
      })
      if (response.status === 502) {
        await loadDetail(active.conversation_id)
        throw new Error('Local model unavailable. Your message was saved. Retry to resume this same turn.')
      }
      if (!response.ok) throw new Error(`Message failed (HTTP ${response.status})`)
      setDraft('')
      setPendingTurnKey(null)
      await loadDetail(active.conversation_id)
      const list = await apiRequest('/conversations')
      if (list.ok) setConversations((await list.json()) as Conversation[])
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function deleteConversation() {
    if (!active) return
    setBusy(true)
    try {
      const response = await apiRequest(`/conversations/${active.conversation_id}`, {
        method: 'DELETE',
      })
      if (!response.ok) throw new Error(`Delete failed (HTTP ${response.status})`)
      setActive(null)
      await loadAccess()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="conversation-panel">
      <div className="panel-heading">
        <div><small>PHASE 2 / CONVERSATION ENGINE</small><h2>Local conversations</h2></div>
        {gate === 'ready' && <button disabled={busy} onClick={createConversation}>NEW CHAT</button>}
      </div>
      {gate === 'checking' && <p className="chat-gate">Checking profile and local-model consent…</p>}
      {gate === 'profile-required' && <p className="chat-gate">Create your profile above to activate conversations.</p>}
      {gate === 'consent-required' && <p className="chat-gate">Local model processing is disabled. Grant Ollama consent in the Identity panel to activate chat.</p>}
      {gate === 'error' && <p className="panel-error">{error || 'Conversation access unavailable.'}</p>}
      {gate === 'ready' && (
        <div className="chat-layout">
          <aside className="chat-list">
            {conversations.length === 0 && <p>No conversations yet.</p>}
            {conversations.map((conversation) => (
              <button
                className={active?.conversation_id === conversation.conversation_id ? 'chat-list-item selected' : 'chat-list-item'}
                key={conversation.conversation_id}
                disabled={busy}
                onClick={() => void loadDetail(conversation.conversation_id)}
              >
                <strong>{conversation.title}</strong><span>{conversation.message_count} messages</span>
              </button>
            ))}
          </aside>
          <div className="chat-main">
            {active ? (
              <>
                <div className="chat-title"><strong>{active.title}</strong><button className="text-button" disabled={busy} onClick={deleteConversation}>DELETE</button></div>
                <div className="chat-messages">
                  {active.messages.map((message) => (
                    <article className={message.role === 'user' ? 'chat-message user-message' : 'chat-message assistant-message'} key={message.message_id}>
                      <small>{message.role === 'user' ? 'YOU' : 'SPARKLE · UNTRUSTED OUTPUT'}</small>
                      <p>{message.content}</p>
                      {message.role === 'assistant' && (
                        <button
                          className="memory-propose-button"
                          disabled={busy}
                          onClick={() => onProposeMemory(message.content, message.message_id)}
                        >
                          PROPOSE AS MEMORY
                        </button>
                      )}
                    </article>
                  ))}
                  {active.messages.length === 0 && <p className="chat-gate">Start with a question. Local model use is consent-gated.</p>}
                </div>
                <form className="chat-compose" onSubmit={sendMessage}>
                  <textarea value={draft} onChange={(event) => setDraft(event.target.value)} maxLength={40000} rows={3} placeholder="Message SPARKLE…" />
                  <button disabled={busy || !draft.trim()} type="submit">{busy ? 'WORKING…' : 'SEND'}</button>
                </form>
              </>
            ) : (
              <div className="chat-empty"><p>Create a conversation to begin.</p><button disabled={busy} onClick={createConversation}>CREATE CONVERSATION</button></div>
            )}
            {error && <p className="panel-error">{error}</p>}
          </div>
        </div>
      )}
      <p className="fine-print">Local Ollama only · no tools · model output is untrusted · conversations stay in the local database</p>
    </section>
  )
}

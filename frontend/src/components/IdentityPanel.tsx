import { useEffect, useState, type FormEvent } from 'react'
import { apiRequest } from '../lib/api'

type Profile = {
  user_id: string
  display_name: string
  preferred_name: string | null
  locale: string
  timezone: string
  sensitivity: string
  version: number
}

type ConsentStatus = { allowed: boolean; decision: string | null; expires_at: string | null }

export default function IdentityPanel({ onAccessChange }: { onAccessChange: () => void }) {
  const [profile, setProfile] = useState<Profile | null>(null)
  const [profileMissing, setProfileMissing] = useState(false)
  const [displayName, setDisplayName] = useState('')
  const [preferredName, setPreferredName] = useState('')
  const [locale, setLocale] = useState('en')
  const [timezone, setTimezone] = useState('Asia/Kolkata')
  const [consent, setConsent] = useState<ConsentStatus | null>(null)
  const [memoryConsent, setMemoryConsent] = useState<ConsentStatus | null>(null)
  const [knowledgeConsent, setKnowledgeConsent] = useState<ConsentStatus | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function loadConsent() {
    const [modelResponse, memoryResponse, knowledgeResponse] = await Promise.all([
      apiRequest('/identity/consents/status?purpose=local_model_processing&scope=ollama'),
      apiRequest('/identity/consents/status?purpose=memory_persistence&scope=local'),
      apiRequest('/identity/consents/status?purpose=knowledge_persistence&scope=local'),
    ])
    if (!modelResponse.ok || !memoryResponse.ok || !knowledgeResponse.ok) throw new Error('Consent status unavailable')
    setConsent((await modelResponse.json()) as ConsentStatus)
    setMemoryConsent((await memoryResponse.json()) as ConsentStatus)
    setKnowledgeConsent((await knowledgeResponse.json()) as ConsentStatus)
  }

  useEffect(() => {
    apiRequest('/identity/profile')
      .then(async (response) => {
        if (response.status === 404) {
          setProfileMissing(true)
          return
        }
        if (!response.ok) throw new Error(`Identity API returned HTTP ${response.status}`)
        setProfile((await response.json()) as Profile)
        await loadConsent()
      })
      .catch((reason: Error) => setError(reason.message))
  }, [])

  async function createProfile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const response = await apiRequest('/identity/profile', {
        method: 'POST',
        body: JSON.stringify({
          display_name: displayName,
          preferred_name: preferredName || null,
          locale,
          timezone,
        }),
      })
      if (!response.ok) throw new Error(`Profile creation failed (HTTP ${response.status})`)
      setProfile((await response.json()) as Profile)
      setProfileMissing(false)
      await loadConsent()
      onAccessChange()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  async function recordConsent(
    purpose: 'local_model_processing' | 'memory_persistence' | 'knowledge_persistence',
    scope: 'ollama' | 'local',
    decision: 'granted' | 'revoked',
  ) {
    setBusy(true)
    setError(null)
    try {
      const response = await apiRequest('/identity/consents', {
        method: 'POST',
        body: JSON.stringify({
          purpose,
          scope,
          decision,
          policy_version: '1.0',
          confirmed_by_user: true,
        }),
      })
      if (!response.ok) throw new Error(`Consent update failed (HTTP ${response.status})`)
      await loadConsent()
      onAccessChange()
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="identity-panel">
      <div className="panel-heading">
        <div><small>PHASE 2 / IDENTITY ENGINE</small><h2>Your local identity</h2></div>
        <span className="panel-state">USER CONTROLLED</span>
      </div>
      {profileMissing && (
        <form className="identity-form" onSubmit={createProfile}>
          <p>No profile exists. SPARKLE will not infer or create one for you.</p>
          <label>Display name<input required maxLength={120} value={displayName} onChange={(e) => setDisplayName(e.target.value)} /></label>
          <label>Preferred name<input maxLength={120} value={preferredName} onChange={(e) => setPreferredName(e.target.value)} /></label>
          <div className="form-row">
            <label>Locale<input required maxLength={20} value={locale} onChange={(e) => setLocale(e.target.value)} /></label>
            <label>Timezone<input required maxLength={64} value={timezone} onChange={(e) => setTimezone(e.target.value)} /></label>
          </div>
          <button disabled={busy || !displayName.trim()} type="submit">{busy ? 'SAVING…' : 'CREATE MY PROFILE'}</button>
        </form>
      )}
      {profile && (
        <div className="profile-view">
          <div><span>DISPLAY NAME</span><strong>{profile.display_name}</strong></div>
          <div><span>PREFERRED NAME</span><strong>{profile.preferred_name || 'Not set'}</strong></div>
          <div><span>LOCALE / TIMEZONE</span><strong>{profile.locale} · {profile.timezone}</strong></div>
          <div><span>PROFILE VERSION</span><strong>v{profile.version}</strong></div>
          <div className="consent-row">
            <div><span>LOCAL MODEL PROCESSING · OLLAMA</span><strong>{consent?.allowed ? 'EXPLICITLY GRANTED' : 'NOT GRANTED'}</strong></div>
            {consent?.allowed
              ? <button className="secondary" disabled={busy} onClick={() => recordConsent('local_model_processing', 'ollama', 'revoked')}>REVOKE</button>
              : <button disabled={busy} onClick={() => recordConsent('local_model_processing', 'ollama', 'granted')}>GRANT LOCAL USE</button>}
          </div>
          <div className="consent-row">
            <div><span>DURABLE MEMORY STORAGE · LOCAL DATABASE</span><strong>{memoryConsent?.allowed ? 'EXPLICITLY GRANTED' : 'NOT GRANTED'}</strong></div>
            {memoryConsent?.allowed
              ? <button className="secondary" disabled={busy} onClick={() => recordConsent('memory_persistence', 'local', 'revoked')}>REVOKE</button>
              : <button disabled={busy} onClick={() => recordConsent('memory_persistence', 'local', 'granted')}>ENABLE MEMORY</button>}
          </div>
          <div className="consent-row">
            <div><span>KNOWLEDGE STORAGE · LOCAL DOCUMENTS AND NOTES</span><strong>{knowledgeConsent?.allowed ? 'EXPLICITLY GRANTED' : 'NOT GRANTED'}</strong></div>
            {knowledgeConsent?.allowed
              ? <button className="secondary" disabled={busy} onClick={() => recordConsent('knowledge_persistence', 'local', 'revoked')}>REVOKE</button>
              : <button disabled={busy} onClick={() => recordConsent('knowledge_persistence', 'local', 'granted')}>ENABLE KNOWLEDGE</button>}
          </div>
          <p className="fine-print">Each consent is independent and revocable. Revoking memory or knowledge storage blocks new writes; it does not block access to or deletion of existing records.</p>
        </div>
      )}
      {error && <p className="panel-error">{error}</p>}
    </section>
  )
}

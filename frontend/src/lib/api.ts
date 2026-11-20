let sessionToken: string | null = null

export async function bootstrapLocalSession(): Promise<void> {
  const response = await fetch('/api/v1/session', { headers: { Accept: 'application/json' } })
  if (!response.ok) throw new Error(`Local session bootstrap failed (HTTP ${response.status})`)
  const body = (await response.json()) as { access_token?: string; token_type?: string }
  if (body.token_type !== 'Bearer' || !body.access_token) {
    throw new Error('Local session response was invalid')
  }
  sessionToken = body.access_token
}

export async function apiRequest(path: string, init: RequestInit = {}): Promise<Response> {
  if (!sessionToken) await bootstrapLocalSession()
  const headers = new Headers(init.headers)
  headers.set('Authorization', `Bearer ${sessionToken}`)
  if (init.body && !headers.has('Content-Type')) headers.set('Content-Type', 'application/json')
  return fetch(`/api/v1${path}`, { ...init, headers })
}

import { beforeEach, describe, expect, it, vi } from 'vitest'

describe('local session API client', () => {
  beforeEach(() => {
    vi.resetModules()
    vi.unstubAllGlobals()
  })

  it('bootstraps a local bearer session before a private API request', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ token_type: 'Bearer', access_token: 'local-test-token' }),
      })
      .mockResolvedValueOnce({ ok: true, status: 200 })
    vi.stubGlobal('fetch', fetchMock)

    const { apiRequest } = await import('./api')
    const response = await apiRequest('/identity/profile')

    expect(response.status).toBe(200)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/session')
    expect(fetchMock.mock.calls[1][0]).toBe('/api/v1/identity/profile')
    const requestInit = fetchMock.mock.calls[1][1] as RequestInit
    expect(new Headers(requestInit.headers).get('Authorization')).toBe('Bearer local-test-token')
  })

  it('does not issue the private request when session bootstrap fails', async () => {
    const fetchMock = vi.fn().mockResolvedValueOnce({
      ok: false,
      status: 403,
      json: async () => ({}),
    })
    vi.stubGlobal('fetch', fetchMock)

    const { apiRequest } = await import('./api')
    await expect(apiRequest('/memory')).rejects.toThrow('Local session bootstrap failed (HTTP 403)')
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('sets JSON content type for requests with a body', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({ token_type: 'Bearer', access_token: 'write-test-token' }),
      })
      .mockResolvedValueOnce({ ok: true, status: 202 })
    vi.stubGlobal('fetch', fetchMock)

    const { apiRequest } = await import('./api')
    await apiRequest('/workflows', {
      method: 'POST',
      body: JSON.stringify({ goal: 'Test a workflow submission' }),
    })

    const requestInit = fetchMock.mock.calls[1][1] as RequestInit
    expect(new Headers(requestInit.headers).get('Content-Type')).toBe('application/json')
    expect(new Headers(requestInit.headers).get('Authorization')).toBe('Bearer write-test-token')
  })
})

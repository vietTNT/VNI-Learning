import axios from 'axios'
import { afterEach, expect, test, vi } from 'vitest'

afterEach(() => {
  vi.unstubAllEnvs()
  vi.restoreAllMocks()
  vi.resetModules()
  localStorage.clear()
  sessionStorage.clear()
})

function tokenWithExpiration(exp) {
  const payload = window.btoa(JSON.stringify({ exp }))
    .replace(/\+/g, '-')
    .replace(/\//g, '_')
    .replace(/=+$/, '')
  return `header.${payload}.signature`
}

test('uses a relative API base URL by default', async () => {
  vi.stubEnv('VITE_API_BASE_URL', '')

  const { default: api } = await import('./api')

  expect(api.defaults.baseURL).toBe('/api')
})

test('reads the API base URL from the environment', async () => {
  vi.stubEnv('VITE_API_BASE_URL', 'https://api.example.test/v1')

  const { default: api } = await import('./api')

  expect(api.defaults.baseURL).toBe('https://api.example.test/v1')
})

test('refreshes once and retries the original request after a 401', async () => {
  vi.stubEnv('VITE_API_BASE_URL', '/api')
  localStorage.setItem('token', 'expired-access')
  localStorage.setItem('refreshToken', 'valid-refresh')
  vi.spyOn(axios, 'post').mockResolvedValue({
    data: { access: 'new-access', refresh: 'rotated-refresh' },
  })
  const adapter = vi.fn((config) => {
    if (!config._retry) {
      return Promise.reject({ config, response: { status: 401 } })
    }
    return Promise.resolve({ data: { ok: true }, status: 200, statusText: 'OK', headers: {}, config })
  })
  const { default: api } = await import('./api')

  const response = await api.get('private/', { adapter })

  expect(response.data).toEqual({ ok: true })
  expect(adapter).toHaveBeenCalledTimes(2)
  expect(axios.post).toHaveBeenCalledTimes(1)
  expect(adapter.mock.calls[1][0].headers.Authorization).toBe('Bearer new-access')
})

test('an invalid refresh does not create a retry loop', async () => {
  vi.stubEnv('VITE_API_BASE_URL', '/api')
  localStorage.setItem('token', 'expired-access')
  localStorage.setItem('refreshToken', 'invalid-refresh')
  vi.spyOn(axios, 'post').mockRejectedValue(
    Object.assign(new Error('invalid refresh'), { response: { status: 401 } }),
  )
  const adapter = vi.fn((config) =>
    Promise.reject({ config, response: { status: 401 } }),
  )
  const { default: api } = await import('./api')

  await expect(api.get('private/', { adapter })).rejects.toThrow('invalid refresh')

  expect(adapter).toHaveBeenCalledOnce()
  expect(axios.post).toHaveBeenCalledOnce()
  expect(localStorage.getItem('token')).toBeNull()
  expect(localStorage.getItem('refreshToken')).toBeNull()
})

test('proactively refreshes an expiring access token before sending the request', async () => {
  vi.stubEnv('VITE_API_BASE_URL', '/api')
  localStorage.setItem('token', tokenWithExpiration(Math.floor(Date.now() / 1000) + 20))
  localStorage.setItem('refreshToken', 'valid-refresh')
  vi.spyOn(axios, 'post').mockResolvedValue({
    data: { access: 'fresh-access', refresh: 'rotated-refresh' },
  })
  const adapter = vi.fn((config) =>
    Promise.resolve({ data: { ok: true }, status: 200, statusText: 'OK', headers: {}, config }),
  )
  const { default: api } = await import('./api')

  await api.get('private/', { adapter })

  expect(axios.post).toHaveBeenCalledOnce()
  expect(adapter).toHaveBeenCalledOnce()
  expect(adapter.mock.calls[0][0].headers.Authorization).toBe('Bearer fresh-access')
  expect(localStorage.getItem('refreshToken')).toBe('rotated-refresh')
})

test('shares one refresh request across concurrent API calls', async () => {
  vi.stubEnv('VITE_API_BASE_URL', '/api')
  localStorage.setItem('token', tokenWithExpiration(Math.floor(Date.now() / 1000) + 20))
  localStorage.setItem('refreshToken', 'valid-refresh')
  vi.spyOn(axios, 'post').mockResolvedValue({
    data: { access: 'fresh-access', refresh: 'rotated-refresh' },
  })
  const adapter = vi.fn((config) =>
    Promise.resolve({ data: { ok: true }, status: 200, statusText: 'OK', headers: {}, config }),
  )
  const { default: api } = await import('./api')

  await Promise.all([
    api.get('first-private/', { adapter }),
    api.get('second-private/', { adapter }),
  ])

  expect(axios.post).toHaveBeenCalledOnce()
  expect(adapter).toHaveBeenCalledTimes(2)
  expect(adapter.mock.calls[0][0].headers.Authorization).toBe('Bearer fresh-access')
  expect(adapter.mock.calls[1][0].headers.Authorization).toBe('Bearer fresh-access')
})

test('shares concurrent GET requests for the same endpoint and parameters', async () => {
  vi.stubEnv('VITE_API_BASE_URL', '/api')
  const adapter = vi.fn((config) =>
    Promise.resolve({ data: { results: [] }, status: 200, statusText: 'OK', headers: {}, config }),
  )
  const { getDeduped } = await import('./api')

  const first = getDeduped('my-decks/', { params: { page: 1 }, adapter })
  const second = getDeduped('my-decks/', { params: { page: 1 }, adapter })

  expect(second).toBe(first)
  await Promise.all([first, second])
  expect(adapter).toHaveBeenCalledOnce()
})

test('reuses a fresh community collection response during the current browser session', async () => {
  vi.stubEnv('VITE_API_BASE_URL', '/api')
  const adapter = vi.fn((config) =>
    Promise.resolve({ data: { results: [{ id: 1, name: 'Sách N2' }] }, status: 200, statusText: 'OK', headers: {}, config }),
  )
  const { default: api } = await import('./api')
  const config = { params: { page: 1, page_size: 12, level: 'n2' }, adapter }

  const first = await api.get('community-books/', config)
  const second = await api.get('community-books/', config)

  expect(second.data).toEqual(first.data)
  expect(adapter).toHaveBeenCalledOnce()
})

test('keeps community collection caches separate for different filters', async () => {
  vi.stubEnv('VITE_API_BASE_URL', '/api')
  const adapter = vi.fn((config) =>
    Promise.resolve({ data: { results: [] }, status: 200, statusText: 'OK', headers: {}, config }),
  )
  const { default: api } = await import('./api')

  await api.get('community-decks/', { params: { page: 1, level: 'n2' }, adapter })
  await api.get('community-decks/', { params: { page: 1, level: 'n3' }, adapter })

  expect(adapter).toHaveBeenCalledTimes(2)
})

test('clears cached community data after a successful public visibility change', async () => {
  vi.stubEnv('VITE_API_BASE_URL', '/api')
  const getAdapter = vi.fn((config) =>
    Promise.resolve({ data: { results: [] }, status: 200, statusText: 'OK', headers: {}, config }),
  )
  const mutationAdapter = vi.fn((config) =>
    Promise.resolve({ data: { is_public: true }, status: 200, statusText: 'OK', headers: {}, config }),
  )
  const { default: api } = await import('./api')
  const config = { params: { page: 1, page_size: 12, level: 'n2' }, adapter: getAdapter }

  await api.get('community-books/', config)
  await api.get('community-books/', config)
  await api.post('books/21/toggle-public/', {}, { adapter: mutationAdapter })
  await api.get('community-books/', config)

  expect(getAdapter).toHaveBeenCalledTimes(2)
})

test('clears cached community data after bulk deck publication', async () => {
  vi.stubEnv('VITE_API_BASE_URL', '/api')
  const getAdapter = vi.fn((config) =>
    Promise.resolve({ data: { results: [] }, status: 200, statusText: 'OK', headers: {}, config }),
  )
  const mutationAdapter = vi.fn((config) =>
    Promise.resolve({ data: { is_public: true }, status: 200, statusText: 'OK', headers: {}, config }),
  )
  const { default: api } = await import('./api')
  const config = { params: { page: 1, page_size: 12, level: 'n2' }, adapter: getAdapter }

  await api.get('community-decks/', config)
  await api.get('community-decks/', config)
  await api.post('decks/bulk-public/', { deck_ids: [1, 2], is_public: true }, { adapter: mutationAdapter })
  await api.get('community-decks/', config)

  expect(getAdapter).toHaveBeenCalledTimes(2)
})

test('expires a community collection cache entry after thirty seconds', async () => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date('2026-08-02T00:00:00Z'))
  vi.stubEnv('VITE_API_BASE_URL', '/api')
  const adapter = vi.fn((config) =>
    Promise.resolve({ data: { results: [] }, status: 200, statusText: 'OK', headers: {}, config }),
  )
  const { default: api } = await import('./api')
  const config = { params: { page: 1, page_size: 12, level: 'n2' }, adapter }

  await api.get('community-books/', config)
  vi.advanceTimersByTime(30_001)
  await api.get('community-books/', config)

  expect(adapter).toHaveBeenCalledTimes(2)
})

test('restores a community collection cache entry after the API module reloads', async () => {
  vi.stubEnv('VITE_API_BASE_URL', '/api')
  const adapter = vi.fn((config) =>
    Promise.resolve({ data: { results: [{ id: 1 }] }, status: 200, statusText: 'OK', headers: {}, config }),
  )
  const config = { params: { page: 1, page_size: 12, level: 'n2' }, adapter }
  const { default: firstApi } = await import('./api')

  await firstApi.get('community-books/', config)
  vi.resetModules()
  const { default: reloadedApi } = await import('./api')
  await reloadedApi.get('community-books/', config)

  expect(adapter).toHaveBeenCalledOnce()
})

test('ignores malformed session cache data and falls back to the network', async () => {
  vi.stubEnv('VITE_API_BASE_URL', '/api')
  const adapter = vi.fn((config) =>
    Promise.resolve({ data: { results: [] }, status: 200, statusText: 'OK', headers: {}, config }),
  )
  const config = { params: { page: 1, page_size: 12, level: 'n2' }, adapter }
  const { default: firstApi } = await import('./api')

  await firstApi.get('community-books/', config)
  const cacheKey = sessionStorage.key(0)
  sessionStorage.setItem(cacheKey, '{malformed')
  vi.resetModules()
  const { default: reloadedApi } = await import('./api')
  await reloadedApi.get('community-books/', config)

  expect(adapter).toHaveBeenCalledTimes(2)
})

test('does not cache private collection requests', async () => {
  vi.stubEnv('VITE_API_BASE_URL', '/api')
  const adapter = vi.fn((config) =>
    Promise.resolve({ data: { results: [] }, status: 200, statusText: 'OK', headers: {}, config }),
  )
  const { default: api } = await import('./api')

  await api.get('books/', { params: { page: 1 }, adapter })
  await api.get('books/', { params: { page: 1 }, adapter })

  expect(adapter).toHaveBeenCalledTimes(2)
})

test('releases a failed deduplicated request so it can be retried', async () => {
  vi.stubEnv('VITE_API_BASE_URL', '/api')
  const adapter = vi
    .fn()
    .mockRejectedValueOnce(new Error('network unavailable'))
    .mockResolvedValueOnce({ data: { results: [] }, status: 200, statusText: 'OK', headers: {} })
  const { getDeduped } = await import('./api')

  await expect(getDeduped('community-decks/', { params: { page: 1 }, adapter })).rejects.toThrow('network unavailable')
  await expect(getDeduped('community-decks/', { params: { page: 1 }, adapter })).resolves.toMatchObject({ data: { results: [] } })

  expect(adapter).toHaveBeenCalledTimes(2)
})

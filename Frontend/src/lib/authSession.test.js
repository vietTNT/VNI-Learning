import { beforeEach, expect, test, vi } from 'vitest'

import {
  clearTokens,
  accessTokenNeedsRefresh,
  getAccessTokenExpiration,
  getAccessToken,
  getRefreshToken,
  hasStoredAuthSession,
  refreshAuthSession,
  setTokens,
  shouldAttemptTokenRefresh,
} from './authSession'

function tokenWithExpiration(exp) {
  const payload = window.btoa(JSON.stringify({ exp }))
    .replace(/\+/g, '-')
    .replace(/\//g, '_')
    .replace(/=+$/, '')
  return `header.${payload}.signature`
}

beforeEach(() => {
  localStorage.clear()
})

test('stores and clears access and refresh tokens together', () => {
  setTokens({ access: 'access-token', refresh: 'refresh-token' })

  expect(getAccessToken()).toBe('access-token')
  expect(getRefreshToken()).toBe('refresh-token')

  clearTokens()
  expect(getAccessToken()).toBeNull()
  expect(getRefreshToken()).toBeNull()
})

test('refreshes and rotates tokens through the bare HTTP client', async () => {
  setTokens({ access: 'expired', refresh: 'old-refresh' })
  const post = vi.fn().mockResolvedValue({
    data: { access: 'new-access', refresh: 'new-refresh' },
  })

  const access = await refreshAuthSession(post, '/api')

  expect(access).toBe('new-access')
  expect(post).toHaveBeenCalledOnce()
  expect(post).toHaveBeenCalledWith('/api/token/refresh/', { refresh: 'old-refresh' })
  expect(getRefreshToken()).toBe('new-refresh')
})

test('invalid refresh clears tokens without retrying', async () => {
  setTokens({ access: 'expired', refresh: 'invalid-refresh' })
  const error = Object.assign(new Error('invalid refresh'), {
    response: { status: 401 },
  })
  const post = vi.fn().mockRejectedValue(error)

  await expect(refreshAuthSession(post, '/api')).rejects.toThrow('invalid refresh')

  expect(post).toHaveBeenCalledOnce()
  expect(getAccessToken()).toBeNull()
  expect(getRefreshToken()).toBeNull()
})

test('retries a temporary tunnel failure without clearing the session', async () => {
  setTokens({ access: 'expired', refresh: 'valid-refresh' })
  const post = vi
    .fn()
    .mockRejectedValueOnce(new Error('network unavailable'))
    .mockResolvedValueOnce({ data: { access: 'new-access' } })

  await expect(refreshAuthSession(post, '/api')).resolves.toBe('new-access')

  expect(post).toHaveBeenCalledTimes(2)
  expect(getAccessToken()).toBe('new-access')
  expect(getRefreshToken()).toBe('valid-refresh')
})

test('keeps tokens when the tunnel remains temporarily unavailable', async () => {
  setTokens({ access: 'expired', refresh: 'valid-refresh' })
  const post = vi.fn().mockRejectedValue(new Error('network unavailable'))

  await expect(refreshAuthSession(post, '/api')).rejects.toThrow('network unavailable')

  expect(post).toHaveBeenCalledTimes(2)
  expect(getAccessToken()).toBe('expired')
  expect(getRefreshToken()).toBe('valid-refresh')
})

test('uses a refresh token rotated by another browser tab', async () => {
  setTokens({ access: 'expired', refresh: 'old-refresh' })
  const rejectedOldToken = Object.assign(new Error('token is blacklisted'), {
    response: { status: 401 },
  })
  const post = vi
    .fn()
    .mockImplementationOnce(async () => {
      setTokens({ refresh: 'newer-refresh' })
      throw rejectedOldToken
    })
    .mockResolvedValueOnce({ data: { access: 'new-access', refresh: 'latest-refresh' } })

  await expect(refreshAuthSession(post, '/api')).resolves.toBe('new-access')

  expect(post).toHaveBeenNthCalledWith(2, '/api/token/refresh/', {
    refresh: 'newer-refresh',
  })
  expect(getRefreshToken()).toBe('latest-refresh')
})

test('never refreshes an already retried request or an auth endpoint', () => {
  setTokens({ access: 'expired', refresh: 'refresh-token' })

  expect(
    shouldAttemptTokenRefresh({ response: { status: 401 }, config: { url: 'decks/', _retry: true } })
  ).toBe(false)
  expect(
    shouldAttemptTokenRefresh({ response: { status: 401 }, config: { url: 'token/' } })
  ).toBe(false)
  expect(
    shouldAttemptTokenRefresh({ response: { status: 401 }, config: { url: 'decks/' } })
  ).toBe(true)
})

test('detects a JWT that is near expiry without trusting malformed token data', () => {
  const nowSeconds = Math.floor(Date.now() / 1000)
  const expiring = tokenWithExpiration(nowSeconds + 30)
  const fresh = tokenWithExpiration(nowSeconds + 300)

  expect(getAccessTokenExpiration(expiring)).toBe((nowSeconds + 30) * 1000)
  expect(accessTokenNeedsRefresh(expiring)).toBe(true)
  expect(accessTokenNeedsRefresh(fresh)).toBe(false)
  expect(accessTokenNeedsRefresh('opaque-test-token')).toBe(false)
})

test('handles an empty or malformed stored access token safely', () => {
  expect(hasStoredAuthSession()).toBe(false)
  expect(getAccessTokenExpiration()).toBeNull()
  expect(getAccessTokenExpiration('header.not-base64.signature')).toBeNull()
  expect(accessTokenNeedsRefresh()).toBe(true)
})

test('does not attempt a refresh when no refresh token is stored', async () => {
  const post = vi.fn()

  await expect(refreshAuthSession(post, '/api')).rejects.toThrow('Refresh token is unavailable')

  expect(post).not.toHaveBeenCalled()
})

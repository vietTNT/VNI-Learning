const ACCESS_TOKEN_KEY = 'token'
const REFRESH_TOKEN_KEY = 'refreshToken'
const AUTH_ENDPOINTS = ['token/', 'token/refresh/', 'google-login/', 'register/', 'logout/']
const DEFAULT_REFRESH_SKEW_MS = 60_000

function notifyAuthChange() {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new Event('auth:tokens-changed'))
  }
}

export function getAccessToken() {
  return localStorage.getItem(ACCESS_TOKEN_KEY)
}

export function getRefreshToken() {
  return localStorage.getItem(REFRESH_TOKEN_KEY)
}

export function hasStoredAuthSession() {
  return Boolean(getAccessToken() || getRefreshToken())
}

export function isAuthEndpoint(url = '') {
  return AUTH_ENDPOINTS.some((endpoint) => url.includes(endpoint))
}

export function getAccessTokenExpiration(token = getAccessToken()) {
  if (!token || typeof token !== 'string') return null
  try {
    const payload = token.split('.')[1]
    if (!payload) return null
    const normalized = payload.replace(/-/g, '+').replace(/_/g, '/')
    const padded = normalized.padEnd(Math.ceil(normalized.length / 4) * 4, '=')
    const decoded = JSON.parse(window.atob(padded))
    return Number.isFinite(decoded.exp) ? decoded.exp * 1000 : null
  } catch {
    return null
  }
}

export function accessTokenNeedsRefresh(
  token = getAccessToken(),
  skewMs = DEFAULT_REFRESH_SKEW_MS,
) {
  if (!token) return true
  const expiresAt = getAccessTokenExpiration(token)
  return expiresAt !== null && expiresAt <= Date.now() + skewMs
}

export function setTokens({ access, refresh }) {
  if (access) localStorage.setItem(ACCESS_TOKEN_KEY, access)
  if (refresh) localStorage.setItem(REFRESH_TOKEN_KEY, refresh)
  notifyAuthChange()
}

export function clearTokens() {
  localStorage.removeItem(ACCESS_TOKEN_KEY)
  localStorage.removeItem(REFRESH_TOKEN_KEY)
  notifyAuthChange()
}

export function shouldAttemptTokenRefresh(error) {
  const config = error?.config || {}
  const url = config.url || ''
  return Boolean(
    error?.response?.status === 401 &&
      !config._retry &&
      getRefreshToken() &&
      !isAuthEndpoint(url),
  )
}

function isRejectedRefreshToken(error) {
  const status = error?.response?.status
  return status === 400 || status === 401 || status === 403
}

async function requestNewAccessToken(post, baseURL, refresh) {
  const response = await post(`${baseURL}/token/refresh/`, { refresh })
  setTokens({
    access: response.data.access,
    refresh: response.data.refresh || refresh,
  })
  return response.data.access
}

export async function refreshAuthSession(post, baseURL) {
  let refresh = getRefreshToken()
  if (!refresh) throw new Error('Refresh token is unavailable')

  for (let attempt = 0; attempt < 2; attempt += 1) {
    try {
      return await requestNewAccessToken(post, baseURL, refresh)
    } catch (error) {
      const latestRefresh = getRefreshToken()

      // Another browser tab may have rotated the refresh token while this
      // request was in flight. Retry once with the newest shared token.
      if (latestRefresh && latestRefresh !== refresh) {
        refresh = latestRefresh
        continue
      }

      if (isRejectedRefreshToken(error)) {
        // Only an explicit rejection means the session is no longer valid.
        // Network, tunnel and 5xx failures must not sign the user out.
        if (getRefreshToken() === refresh) clearTokens()
        throw error
      }

      if (attempt === 1) throw error
    }
  }

  throw new Error('Unable to refresh the session')
}

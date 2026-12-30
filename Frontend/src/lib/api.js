import axios from 'axios'
import {
  accessTokenNeedsRefresh,
  getAccessTokenExpiration,
  getAccessToken,
  getRefreshToken,
  isAuthEndpoint,
  refreshAuthSession,
  shouldAttemptTokenRefresh,
} from './authSession'

const baseURL = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/+$/, '')

const api = axios.create({ baseURL })
let refreshPromise = null
let proactiveRefreshTimer = null
const pendingGetRequests = new Map()
const communityCollectionCache = new Map()
const COMMUNITY_COLLECTION_CACHE_PREFIX = 'vni-learning:community-collection:'
const COMMUNITY_COLLECTION_CACHE_TTL_MS = 30_000
const CACHEABLE_COMMUNITY_ENDPOINTS = new Set([
  'community-books/',
  'community-decks/',
])

function normalizedEndpoint(url = '') {
  return String(url)
    .replace(/^https?:\/\/[^/]+/i, '')
    .split('?')[0]
    .replace(/^\/+/, '')
    .replace(/^api\//, '')
}

function paramsCacheKey(params = {}) {
  return Object.entries(params || {})
    .filter(([, value]) => value !== undefined)
    .sort(([left], [right]) => left.localeCompare(right))
    .map(([key, value]) => `${key}=${JSON.stringify(value)}`)
    .join('&')
}

function getCommunityCollectionCacheKey(config = {}) {
  return `${normalizedEndpoint(config.url)}::${paramsCacheKey(config.params)}`
}

function getSessionStorage() {
  try {
    return typeof window === 'undefined' ? null : window.sessionStorage
  } catch {
    return null
  }
}

function removeCommunityCollectionCacheEntry(key) {
  communityCollectionCache.delete(key)
  try {
    getSessionStorage()?.removeItem(`${COMMUNITY_COLLECTION_CACHE_PREFIX}${key}`)
  } catch {
    // A blocked browser storage should not stop API requests.
  }
}

function readCommunityCollectionCache(config) {
  const key = getCommunityCollectionCacheKey(config)
  let entry = communityCollectionCache.get(key)

  if (!entry) {
    try {
      const stored = getSessionStorage()?.getItem(`${COMMUNITY_COLLECTION_CACHE_PREFIX}${key}`)
      entry = stored ? JSON.parse(stored) : null
      if (entry) communityCollectionCache.set(key, entry)
    } catch {
      entry = null
    }
  }

  const age = Date.now() - Number(entry?.savedAt)
  if (!entry || !Number.isFinite(age) || age < 0 || age >= COMMUNITY_COLLECTION_CACHE_TTL_MS) {
    if (entry) removeCommunityCollectionCacheEntry(key)
    return null
  }

  return entry
}

export function peekCommunityCollectionCache(url, params) {
  const config = { url, params }
  const entry = readCommunityCollectionCache(config)
  return entry ? entry.data : null
}

function writeCommunityCollectionCache(config, data) {
  const key = getCommunityCollectionCacheKey(config)
  const entry = { savedAt: Date.now(), data }
  communityCollectionCache.set(key, entry)
  try {
    getSessionStorage()?.setItem(
      `${COMMUNITY_COLLECTION_CACHE_PREFIX}${key}`,
      JSON.stringify(entry),
    )
  } catch {
    // The in-memory copy still speeds up route changes if storage is unavailable.
  }
}

export function clearCommunityCollectionCache() {
  communityCollectionCache.clear()
  const storage = getSessionStorage()
  if (!storage) return
  try {
    for (let index = storage.length - 1; index >= 0; index -= 1) {
      const key = storage.key(index)
      if (key?.startsWith(COMMUNITY_COLLECTION_CACHE_PREFIX)) storage.removeItem(key)
    }
  } catch {
    // Keep cache invalidation best-effort when the browser blocks storage access.
  }
}

function isCacheableCommunityRequest(config = {}) {
  return (
    String(config.method || 'get').toLowerCase() === 'get' &&
    CACHEABLE_COMMUNITY_ENDPOINTS.has(normalizedEndpoint(config.url))
  )
}

function changesCommunityCollection(config = {}) {
  const method = String(config.method || 'get').toLowerCase()
  if (method === 'get' || method === 'head' || method === 'options') return false

  const endpoint = normalizedEndpoint(config.url)
  return (
    endpoint === 'books/' ||
    /^books\/\d+\/?(?:toggle-public\/?)?$/.test(endpoint) ||
    /^deck\/\d+\/toggle-public\/?$/.test(endpoint) ||
    endpoint === 'decks/bulk-public/' ||
    /^(?:decks\/(?:create-ai|create-manual)\/|decks\/\d+\/?)$/.test(endpoint)
  )
}

function getRequestKey(url, config = {}) {
  return `${url}::${JSON.stringify(config.params || {})}`
}

export function getDeduped(url, config = {}) {
  const key = getRequestKey(url, config)
  const pendingRequest = pendingGetRequests.get(key)
  if (pendingRequest) return pendingRequest

  const request = api.get(url, config)
  pendingGetRequests.set(key, request)
  request.then(
    () => {
      if (pendingGetRequests.get(key) === request) pendingGetRequests.delete(key)
    },
    () => {
      if (pendingGetRequests.get(key) === request) pendingGetRequests.delete(key)
    },
  )
  return request
}

// Expose the shared GET coalescer on the client too, so feature modules can
// use it without importing a named helper (which keeps lightweight test mocks
// and older integrations compatible).
api.getDeduped = getDeduped
api.peekCommunityCollectionCache = peekCommunityCollectionCache

function refreshAccessTokenOnce() {
  if (!refreshPromise) {
    refreshPromise = refreshAuthSession(axios.post, baseURL).finally(() => {
      refreshPromise = null
    })
  }
  return refreshPromise
}

export async function ensureFreshAccessToken() {
  const access = getAccessToken()
  if (!getRefreshToken() || (access && !accessTokenNeedsRefresh(access))) return access
  return refreshAccessTokenOnce()
}

api.interceptors.request.use(async (config) => {
  let access = getAccessToken()
  if (!isAuthEndpoint(config.url || '') && getRefreshToken() && accessTokenNeedsRefresh(access)) {
    access = await ensureFreshAccessToken()
  }
  if (access) {
    config.headers = config.headers || {}
    config.headers.Authorization = `Bearer ${access}`
  }

  if (isCacheableCommunityRequest(config)) {
    const cached = readCommunityCollectionCache(config)
    if (cached) {
      config.__vniCommunityCacheHit = true
      config.adapter = () => Promise.resolve({
        data: cached.data,
        status: 200,
        statusText: 'OK',
        headers: { 'x-vni-cache': 'HIT' },
        config,
      })
    }
  }
  return config
})

api.interceptors.response.use(
  (response) => {
    if (isCacheableCommunityRequest(response.config) && !response.config.__vniCommunityCacheHit) {
      writeCommunityCollectionCache(response.config, response.data)
    }
    if (changesCommunityCollection(response.config)) clearCommunityCollectionCache()
    return response
  },
  async (error) => {
    if (!shouldAttemptTokenRefresh(error)) return Promise.reject(error)

    const originalRequest = error.config
    originalRequest._retry = true
    try {
      const access = await refreshAccessTokenOnce()
      originalRequest.headers = originalRequest.headers || {}
      originalRequest.headers.Authorization = `Bearer ${access}`
      return api(originalRequest)
    } catch (refreshError) {
      return Promise.reject(refreshError)
    }
  },
)

function scheduleProactiveRefresh() {
  if (proactiveRefreshTimer) window.clearTimeout(proactiveRefreshTimer)
  proactiveRefreshTimer = null
  if (!getRefreshToken()) return

  const expiresAt = getAccessTokenExpiration()
  const delay = expiresAt === null
    ? (getAccessToken() ? null : 0)
    : Math.max(expiresAt - Date.now() - 60_000, 0)
  if (delay === null) return

  proactiveRefreshTimer = window.setTimeout(() => {
    ensureFreshAccessToken().catch(() => {
      // refreshAuthSession only clears the session when the server explicitly
      // rejects the refresh token; temporary network errors keep it intact.
    })
  }, delay)
}

if (typeof window !== 'undefined') {
  window.__vniAuthRefreshCleanup?.()
  const handleStorageChange = (event) => {
    if (event.key === 'token' || event.key === 'refreshToken') scheduleProactiveRefresh()
  }
  window.addEventListener('auth:tokens-changed', scheduleProactiveRefresh)
  window.addEventListener('storage', handleStorageChange)
  window.__vniAuthRefreshCleanup = () => {
    if (proactiveRefreshTimer) window.clearTimeout(proactiveRefreshTimer)
    window.removeEventListener('auth:tokens-changed', scheduleProactiveRefresh)
    window.removeEventListener('storage', handleStorageChange)
  }
  scheduleProactiveRefresh()
}

export default api

const FORBIDDEN_CLIENT_ENV_KEYS = new Set(['VITE_GOOGLE_CLIENT_SECRET'])
const FORBIDDEN_CLIENT_SECRET_MARKERS = [...FORBIDDEN_CLIENT_ENV_KEYS]

export function findForbiddenClientEnvKeys(content) {
  return content
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith('#') && line.includes('='))
    .map((line) => line.slice(0, line.indexOf('=')).trim())
    .filter((key) => FORBIDDEN_CLIENT_ENV_KEYS.has(key))
}

export function findForbiddenClientSecretMarkers(content) {
  return FORBIDDEN_CLIENT_SECRET_MARKERS.filter((marker) => content.includes(marker))
}

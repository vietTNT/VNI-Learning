export const LIST_STUDY_COLUMNS_KEY = 'vni-learning:list-study:column-visibility'
export const LEGACY_LIST_STUDY_COLUMNS_KEY = 'vni-learning:list-study-columns'
export const DEFAULT_COLUMN_VISIBILITY = Object.freeze({
  kanji: true,
  hiragana: true,
  meaning: true,
})

const COLUMN_KEYS = ['kanji', 'hiragana', 'meaning']

export function sanitizeColumnVisibility(value) {
  const normalized = { ...DEFAULT_COLUMN_VISIBILITY }
  if (value && typeof value === 'object' && !Array.isArray(value)) {
    COLUMN_KEYS.forEach((key) => {
      if (typeof value[key] === 'boolean') normalized[key] = value[key]
    })
  }
  return COLUMN_KEYS.some((key) => normalized[key])
    ? normalized
    : { ...DEFAULT_COLUMN_VISIBILITY }
}

export function canHideColumn(columnKey, visibilityState) {
  if (!COLUMN_KEYS.includes(columnKey) || !visibilityState?.[columnKey]) {
    return false
  }
  return COLUMN_KEYS.filter((key) => visibilityState[key] === true).length > 1
}

export function readStoredColumnVisibility(storage) {
  if (!storage) return { ...DEFAULT_COLUMN_VISIBILITY }
  try {
    const currentValue = storage.getItem(LIST_STUDY_COLUMNS_KEY)
    const legacyValue = storage.getItem(LEGACY_LIST_STUDY_COLUMNS_KEY)
    const storedValue = currentValue ?? legacyValue
    const sanitized = sanitizeColumnVisibility(
      storedValue === null ? null : JSON.parse(storedValue),
    )
    if (currentValue === null && legacyValue !== null) {
      storage.setItem(LIST_STUDY_COLUMNS_KEY, JSON.stringify(sanitized))
    }
    return sanitized
  } catch {
    return { ...DEFAULT_COLUMN_VISIBILITY }
  }
}

import { expect, test } from 'vitest'

import { getUploadWarning } from './uploadWarnings'

test('returns a user-facing warning when uploaded content was truncated', () => {
  expect(getUploadWarning({ content_truncated: true })).toMatch(/cắt bớt/i)
})

test('returns no warning when all uploaded content was processed', () => {
  expect(getUploadWarning({ content_truncated: false })).toBeNull()
})

test('warns when one AI source was skipped but other cards succeeded', () => {
  expect(getUploadWarning({ skipped_ai_sources: 1 })).toMatch(/1 nguồn không đọc được/i)
})

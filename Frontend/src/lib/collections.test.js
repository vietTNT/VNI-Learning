import { expect, test } from 'vitest'

import { collectionItems } from './collections'

test('unwraps paginated API responses', () => {
  expect(collectionItems({ count: 1, results: [{ id: 1 }] })).toEqual([{ id: 1 }])
})

test('keeps legacy array responses compatible', () => {
  expect(collectionItems([{ id: 1 }])).toEqual([{ id: 1 }])
})

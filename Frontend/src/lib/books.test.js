import { describe, expect, test } from 'vitest'
import { appendPageResults, createN2DungMoriBook, deckLearningStatus, getPagePayload, isN2BookDeck, isN2StandaloneDeck, levelFilterValue, nextPageNumber, splitN2VocabularyDecks } from './books'

describe('book presentation adapter', () => {
  test('groups legacy decks and derives progress only from supplied statuses', () => {
    const book = createN2DungMoriBook([
      { id: 1, title: 'Bài 1', card_count: 10, status: 'completed' },
      { id: 2, title: 'Bài 2', card_count: 8, status: 'learning' },
      { id: 3, title: 'Bài 3', card_count: 6 },
    ])
    expect(book.id).toBe('n2-dung-mori')
    expect(book.totalDecks).toBe(3)
    expect(book.totalCards).toBe(24)
    expect(book.progressSummary).toMatchObject({ completedDecks: 1, learningDecks: 1, percent: 33 })
    expect(deckLearningStatus({ status: 'new' })).toBe('not-started')
  })

  test('normalizes one response page and leaves subsequent pages to an explicit user action', () => {
    const page = getPagePayload({ data: { count: 2, results: [{ id: 1 }], next: 'https://api.example.test/decks/?page=2' } })

    expect(page.results).toEqual([{ id: 1 }])
    expect(page.count).toBe(2)
    expect(nextPageNumber(page.next, 1)).toBe(2)
    expect(appendPageResults([{ id: 1 }], [{ id: 1 }, { id: 2 }])).toEqual([{ id: 1 }, { id: 2 }])
  })

  test('maps the visible level selection to an API filter', () => {
    expect(levelFilterValue('Tất cả')).toBe('')
    expect(levelFilterValue('Bảng chữ cái')).toBe('alphabet')
    expect(levelFilterValue('N2')).toBe('n2')
  })

  test('numbers lessons from the earliest deck creation time', () => {
    const book = createN2DungMoriBook([
      { id: 3, title: 'Tạo cuối', created_at: '2026-07-30T10:00:00Z' },
      { id: 1, title: 'Tạo đầu', created_at: '2026-07-01T10:00:00Z' },
      { id: 2, title: 'Tạo giữa', created_at: '2026-07-15T10:00:00Z' },
    ])
    expect(book.decks.map((deck) => deck.title)).toEqual(['Tạo đầu', 'Tạo giữa', 'Tạo cuối'])
  })

  test('keeps Bài 39 – chương 4 outside the N2 vocabulary book', () => {
    const decks = [
      { id: 38, title: 'Bài 38', card_count: 20 },
      { id: 39, title: 'Bài 39 – chương 4', card_count: 234 },
    ]
    const { bookDecks, outsideBook } = splitN2VocabularyDecks(decks)
    const book = createN2DungMoriBook(decks)

    expect(bookDecks.map((deck) => deck.id)).toEqual([38])
    expect(outsideBook.map((deck) => deck.title)).toEqual(['Bài 39 – chương 4'])
    expect(book.totalDecks).toBe(1)
  })

  test('also matches the hyphenated title returned by the API', () => {
    const { bookDecks, outsideBook } = splitN2VocabularyDecks([
      { id: 39, title: 'Bài 39- chương 4', card_count: 234 },
    ])

    expect(bookDecks).toHaveLength(0)
    expect(outsideBook).toHaveLength(1)
  })

  test('keeps a descriptive Bài 39 – chương 4 title outside the book', () => {
    expect(isN2StandaloneDeck({ title: 'Bài 39 – chương 4: Mẫu câu' })).toBe(true)
  })

  test('uses backend book metadata so unrelated community decks stay separate', () => {
    expect(isN2BookDeck({ title: 'Bài 1', book_id: 'n2-dung-mori' })).toBe(true)
    expect(isN2BookDeck({ title: 'Bài 1', book_id: '' })).toBe(false)
  })
})

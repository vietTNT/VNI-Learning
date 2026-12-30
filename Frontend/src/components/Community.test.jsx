import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import Community from './Community'
import api from '../lib/api'

const navigate = vi.fn()
vi.mock('../lib/api', () => ({ default: { get: vi.fn() } }))
vi.mock('react-router-dom', async () => ({
  ...(await vi.importActual('react-router-dom')),
  useNavigate: () => navigate,
  useLocation: () => ({ pathname: window.location.pathname, search: window.location.search }),
}))

function installIntersectionObserver() {
  let callback
  const observer = {
    observe: vi.fn(),
    unobserve: vi.fn(),
    disconnect: vi.fn(),
  }

  vi.stubGlobal('IntersectionObserver', function MockIntersectionObserver(nextCallback) {
    callback = nextCallback
    return observer
  })

  return {
    waitUntilObserved: () => waitFor(() => expect(callback).toEqual(expect.any(Function))),
    enterViewport: () => {
      const calls = observer.observe.mock.calls
      const target = calls[calls.length - 1]?.[0]
      act(() => callback([{ isIntersecting: true, target }]))
    },
  }
}

beforeEach(() => {
  navigate.mockClear()
  api.get.mockReset()
  api.get.mockResolvedValue({ data: { results: [{ id: 7, title: 'Từ vựng N2', card_count: 25 }] } })
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  window.history.pushState({}, '', '/community')
})

test('renders the shared community decks as one book', async () => {
  render(<Community />)
  expect(await screen.findByRole('heading', { name: 'Sách Từ Vựng N2' })).toBeInTheDocument()
  expect(screen.getByText(/Khám phá các bộ thẻ/)).toBeInTheDocument()
  expect(api.get).toHaveBeenCalledWith('community-decks/', { params: { page: 1, page_size: 12, level: 'n2' } })
})

test('loads public books and standalone public flashcards in the community', async () => {
  api.get.mockImplementation((url) => Promise.resolve({
    data: {
      results: url === 'community-books/'
        ? [{ id: 21, name: 'Public book', level: 'n2', is_public: true, deck_count: 2, total_card_count: 10 }]
        : [{ id: 22, title: 'Public flashcards', level: 'n2', book_id: '', card_count: 5 }],
    },
  }))

  render(<Community />)

  expect(await screen.findByRole('heading', { name: 'Public book' })).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'Public flashcards' })).toBeInTheDocument()
  expect(screen.queryByText('Flashcard cộng đồng')).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /công khai|riêng tư/i })).not.toBeInTheDocument()
  expect(api.get).toHaveBeenCalledWith('community-books/', { params: { page: 1, page_size: 12, level: 'n2' } })
  expect(api.get).toHaveBeenCalledWith('community-decks/', { params: { page: 1, page_size: 12, level: 'n2' } })
})

test('trình bày flashcard độc lập bằng thẻ có minh hoạ và metadata rõ ràng', async () => {
  api.get.mockImplementation((url) => Promise.resolve({
    data: {
      results: url === 'community-books/'
        ? []
        : [{
          id: 22,
          title: 'chuong 4',
          level: 'n2',
          book_id: '',
          card_count: 234,
          author_name: 'ledounghuy.7.8.5@gmail.com',
        }],
    },
  }))

  render(<Community />)

  const card = await screen.findByRole('link', { name: 'Mở chuong 4' })
  expect(card).toHaveClass('book-standalone-card')
  expect(card.querySelector('.standalone-deck-visual')).toBeInTheDocument()
  expect(card.querySelector('.standalone-deck-summary')).toBeInTheDocument()
  expect(card.querySelector('.standalone-deck-details')).toBeInTheDocument()
  expect(screen.getByText('Đăng bởi ledounghuy.7.8.5@gmail.com')).toBeInTheDocument()
})

test('không hiển thị nút Tải thêm trên trang cộng đồng', async () => {
  api.get.mockImplementation((url) => Promise.resolve({
    data: {
      count: 24,
      next: '?page=2',
      results: url === 'community-books/'
        ? [{ id: 21, name: 'Public book', level: 'n2', deck_count: 1, total_card_count: 5 }]
        : [{ id: 22, title: 'Public flashcards', level: 'n2', book_id: '', card_count: 5 }],
    },
  }))

  render(<Community />)

  expect(await screen.findByRole('heading', { name: 'Public flashcards' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Tải thêm' })).not.toBeInTheDocument()
})

test('loads the next community pages automatically when the list reaches the viewport', async () => {
  const viewport = installIntersectionObserver()
  api.get.mockImplementation((url, { params }) => Promise.resolve({
    data: {
      results: url === 'community-books/'
        ? [{
            id: params.page,
            name: `Public book ${params.page}`,
            level: 'n2',
            deck_count: 1,
            total_card_count: 5,
          }]
        : [{
            id: params.page,
            title: `Public flashcards ${params.page}`,
            level: 'n2',
            book_id: '',
            card_count: 5,
          }],
      next: params.page === 1 ? '?page=2' : null,
    },
  }))

  render(<Community />)

  expect(await screen.findByRole('heading', { name: 'Public book 1' })).toBeInTheDocument()
  await viewport.waitUntilObserved()
  viewport.enterViewport()
  viewport.enterViewport()

  await waitFor(() => {
    expect(api.get).toHaveBeenCalledWith('community-books/', {
      params: { page: 2, page_size: 12, level: 'n2' },
    })
    expect(api.get).toHaveBeenCalledWith('community-decks/', {
      params: { page: 2, page_size: 12, level: 'n2' },
    })
  })
  expect(await screen.findByRole('heading', { name: 'Public book 2' })).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'Public flashcards 2' })).toBeInTheDocument()
  expect(api.get.mock.calls.filter(([url, config]) => (
    url === 'community-decks/' && config.params.page === 2
  ))).toHaveLength(1)
  expect(screen.queryByRole('button', { name: /tải thêm/i })).not.toBeInTheDocument()
})

test('community view query can show only books or only flashcards', async () => {
  window.history.pushState({}, '', '/community?view=books')
  api.get.mockImplementation((url) => Promise.resolve({
    data: {
      results: url === 'community-books/'
        ? [{ id: 21, name: 'Public book', level: 'n2', deck_count: 2, total_card_count: 10 }]
        : [{ id: 22, title: 'Public flashcards', level: 'n2', book_id: '', card_count: 5 }],
    },
  }))

  const { rerender } = render(<Community />)

  expect(await screen.findByRole('heading', { name: 'Public book' })).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Public flashcards' })).not.toBeInTheDocument()
  window.history.pushState({}, '', '/community?view=flashcards')
  rerender(<Community />)

  render(<Community />)

  expect(await screen.findByRole('heading', { name: 'Public flashcards' })).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Public book' })).not.toBeInTheDocument()
  window.history.pushState({}, '', '/community')
})

test('opens the community book detail in community mode', async () => {
  render(<Community />)
  fireEvent.click(await screen.findByRole('button', { name: /xem bộ thẻ/i }))
  await waitFor(() => expect(navigate).toHaveBeenCalledWith('/books/n2-dung-mori?source=community'))
})

test('shows Bài 39 – chương 4 as an independent N2 flashcard deck', async () => {
  api.get.mockResolvedValue({
    data: {
      results: [
        { id: 38, title: 'Bài 38', card_count: 25 },
        { id: 39, title: 'Bài 39 – chương 4', card_count: 234 },
      ],
    },
  })

  render(<Community />)

  expect(await screen.findByText('Bài 39 – chương 4')).toBeInTheDocument()
  expect(screen.getByText(/không thuộc sách từ vựng n2/i)).toBeInTheDocument()
  expect(screen.getByText('1 bộ thẻ')).toBeInTheDocument()
})

test('uses a compact level picker instead of a horizontal level tab row', async () => {
  render(<Community />)

  const trigger = await screen.findByRole('button', { name: /chọn level/i })
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument()

  fireEvent.click(trigger)
  expect(screen.getByRole('listbox', { name: /chọn level/i })).toBeInTheDocument()
  expect(screen.getByRole('option', { name: 'N2' })).toHaveAttribute('aria-selected', 'true')

  fireEvent.click(screen.getByRole('option', { name: 'N3' }))
  expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
  await waitFor(() => expect(api.get).toHaveBeenLastCalledWith('community-decks/', { params: { page: 1, page_size: 12, level: 'n3' } }))
})

test('debounces server-side search instead of requesting on every keystroke', async () => {
  vi.useFakeTimers()
  render(<Community />)
  await act(async () => { await Promise.resolve() })

  fireEvent.click(screen.getByRole('button', { name: /mở tìm kiếm/i }))
  const input = screen.getByRole('searchbox', { name: /tìm kiếm sách/i })
  const initialCalls = api.get.mock.calls.length
  fireEvent.change(input, { target: { value: 'Kana' } })

  expect(api.get.mock.calls).toHaveLength(initialCalls)
  await act(async () => {
    vi.advanceTimersByTime(250)
    await Promise.resolve()
  })

  expect(api.get).toHaveBeenLastCalledWith('community-decks/', {
    params: { page: 1, page_size: 12, level: 'n2', search: 'Kana' },
  })
})

test('ignores an older response after the filter changes', async () => {
  let resolveFirstBooks
  let resolveFirstDecks
  let resolveSecondBooks
  let resolveSecondDecks
  const firstBooks = new Promise((resolve) => { resolveFirstBooks = resolve })
  const firstDecks = new Promise((resolve) => { resolveFirstDecks = resolve })
  const secondBooks = new Promise((resolve) => { resolveSecondBooks = resolve })
  const secondDecks = new Promise((resolve) => { resolveSecondDecks = resolve })
  api.get
    .mockImplementationOnce(() => firstBooks)
    .mockImplementationOnce(() => firstDecks)
    .mockImplementationOnce(() => secondBooks)
    .mockImplementationOnce(() => secondDecks)

  render(<Community />)
  await waitFor(() => expect(api.get).toHaveBeenCalledTimes(2))
  fireEvent.click(screen.getByRole('button', { name: /chọn level/i }))
  fireEvent.click(screen.getByRole('option', { name: 'N3' }))
  await waitFor(() => expect(api.get).toHaveBeenCalledTimes(4))

  await act(async () => {
    resolveSecondBooks({ data: { results: [] } })
    resolveSecondDecks({ data: { results: [{ id: 3, title: 'N3 mới', level: 'n3', book_id: '', card_count: 1 }] } })
    await Promise.resolve()
  })
  expect(await screen.findByText('N3 mới')).toBeInTheDocument()

  await act(async () => {
    resolveFirstBooks({ data: { results: [{ id: 2, name: 'N2 cũ', level: 'n2', deck_count: 1, total_card_count: 1 }] } })
    resolveFirstDecks({ data: { results: [] } })
    await Promise.resolve()
  })
  expect(screen.queryByText('N2 cũ')).not.toBeInTheDocument()
  expect(screen.getByText('N3 mới')).toBeInTheDocument()
})

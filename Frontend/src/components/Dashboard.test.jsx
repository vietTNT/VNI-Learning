import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import Dashboard from './Dashboard'
import api, { getDeduped } from '../lib/api'

const navigate = vi.fn()
vi.mock('../lib/api', () => ({ default: { get: vi.fn(), post: vi.fn() }, getDeduped: vi.fn() }))
vi.mock('react-router-dom', async () => ({ ...(await vi.importActual('react-router-dom')), useNavigate: () => navigate }))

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
  window.history.pushState({}, '', '/')
  navigate.mockClear()
  getDeduped.mockImplementation((...args) => api.get(...args))
  api.post.mockReset()
  api.get.mockImplementation((url) => Promise.resolve({
    data: { results: url === 'books/' ? [] : [{ id: 1, title: 'Từ vựng N2', level: 'n2', book_id: 'n2-dung-mori', card_count: 12 }] },
  }))
})

afterEach(() => {
  vi.unstubAllGlobals()
})

function mockMixedLibrary() {
  api.get.mockImplementation((url) => Promise.resolve({
    data: { results: url === 'books/'
      ? [{ id: 9, name: 'Sổ tay N3', level: 'n3', cover: { type: 'system', key: 'fuji_sunrise' }, deck_count: 1 }]
      : [{ id: 1, title: 'Flashcard N3', level: 'n3', book_id: '', card_count: 12 }] },
  }))
}

test('renders one book instead of a raw personal deck list', async () => {
  render(<Dashboard account={{ is_n2_book_creator: true }} />)
  expect(await screen.findByRole('heading', { name: 'Sách Từ Vựng N2' })).toBeInTheDocument()
  expect(screen.getByRole('img', { name: 'Bìa Sách Từ Vựng N2' })).toHaveAttribute('src', '/assets/book_n2_vocabulary_cutout.png')
  expect(screen.getAllByRole('link', { name: 'Mở Sách Từ Vựng N2' })).toHaveLength(1)
  expect(screen.queryByText('Từ vựng N2')).not.toBeInTheDocument()
  expect(getDeduped).toHaveBeenCalledWith('my-decks/', { params: { page: 1, page_size: 12 } })
  expect(getDeduped).toHaveBeenCalledWith('books/', { params: { page: 1, page_size: 12 } })
})

test('does not show a load more control when more results are available', async () => {
  api.get.mockImplementation((url, { params }) => Promise.resolve({
    data: {
      results: url === 'books/' ? [] : [{ id: params.page, title: `Deck ${params.page}`, level: 'n3', book_id: '', card_count: 1 }],
      next: url === 'books/' || params.page !== 1 ? null : 'https://api.example.test/my-decks/?page=2',
    },
  }))

  render(<Dashboard account={{ email: 'learner@gmail.com' }} />)

  expect(await screen.findByRole('heading', { name: 'Deck 1' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /tải thêm/i })).not.toBeInTheDocument()
})

test('loads the next library page automatically when the list reaches the viewport', async () => {
  const viewport = installIntersectionObserver()
  api.get.mockImplementation((url, { params }) => Promise.resolve({
    data: {
      results: url === 'books/'
        ? []
        : [{ id: params.page, title: `Deck ${params.page}`, level: 'n3', book_id: '', card_count: 1 }],
      next: url === 'books/' || params.page !== 1
        ? null
        : 'https://api.example.test/my-decks/?page=2',
    },
  }))

  render(<Dashboard account={{ email: 'learner@gmail.com' }} />)

  expect(await screen.findByRole('heading', { name: 'Deck 1' })).toBeInTheDocument()
  await viewport.waitUntilObserved()
  viewport.enterViewport()
  viewport.enterViewport()

  await waitFor(() => expect(getDeduped).toHaveBeenCalledWith('my-decks/', {
    params: { page: 2, page_size: 12 },
  }))
  expect(await screen.findByRole('heading', { name: 'Deck 2' })).toBeInTheDocument()
  expect(getDeduped.mock.calls.filter(([url, config]) => (
    url === 'my-decks/' && config.params.page === 2
  ))).toHaveLength(1)
  expect(screen.queryByRole('button', { name: /tải thêm/i })).not.toBeInTheDocument()
})

test('opens the book detail screen from the library card', async () => {
  render(<Dashboard account={{ is_n2_book_creator: true }} />)
  fireEvent.click(await screen.findByRole('button', { name: /xem bộ thẻ/i }))
  await waitFor(() => expect(navigate).toHaveBeenCalledWith('/books/n2-dung-mori?source=library'))
})

test('keeps standalone flashcards visible for a user without books', async () => {
  api.get.mockImplementation((url) => Promise.resolve({
    data: { results: url === 'books/' ? [] : [{ id: 1, title: 'Từ vựng N2', level: 'n2', book_id: '', card_count: 12 }] },
  }))
  render(<Dashboard account={{ email: 'daiviet1601@gmail.com' }} />)
  expect(await screen.findByRole('heading', { name: 'Từ vựng N2' })).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Sách Từ Vựng N2' })).not.toBeInTheDocument()
})

test('lets the owner toggle visibility from personal book and flashcard cards', async () => {
  api.get.mockImplementation((url) => Promise.resolve({
    data: {
      results: url === 'books/'
        ? [{ id: 21, name: 'Sổ tay N3', level: 'n3', is_public: false, cover: { type: 'system', key: 'fuji_sunrise' }, deck_count: 1 }]
        : [{ id: 22, title: 'Flashcard N3', level: 'n3', book_id: '', is_public: false, card_count: 12 }],
    },
  }))
  api.post.mockResolvedValue({ data: { is_public: true } })

  render(<Dashboard account={{ email: 'learner@gmail.com' }} />)

  const bookToggle = await screen.findByRole('button', { name: 'Công khai sách' })
  expect(bookToggle.parentElement).toHaveClass('book-card-badge-row')
  fireEvent.click(bookToggle)
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('books/21/toggle-public/'))
  expect(await screen.findByRole('button', { name: 'Chuyển sách sang riêng tư' })).toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: 'Công khai flashcard' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('deck/22/toggle-public/'))
  expect(await screen.findByRole('button', { name: 'Chuyển flashcard sang riêng tư' })).toBeInTheDocument()
})

test('asks the server to publish the whole legacy book idempotently', async () => {
  api.get.mockImplementation((url) => Promise.resolve({
    data: {
      results: url === 'books/'
        ? []
        : [
            { id: 101, title: 'Bài 1', level: 'n2', book_id: 'n2-dung-mori', is_public: false, card_count: 8 },
          ],
      next: url === 'books/' ? null : 'https://api.example.test/my-decks/?page=2',
    },
  }))
  api.post.mockResolvedValue({ data: { is_public: true, updated_count: 38 } })

  render(<Dashboard account={{ is_n2_book_creator: true }} />)

  const bookToggle = await screen.findByRole('button', { name: 'Công khai sách' })
  expect(bookToggle.parentElement).toHaveClass('book-card-badge-row')
  fireEvent.click(bookToggle)

  await waitFor(() => {
    expect(api.post).toHaveBeenCalledTimes(1)
    expect(api.post).toHaveBeenCalledWith('decks/bulk-public/', {
      book_id: 'n2-dung-mori',
      is_public: true,
    })
  })
  expect(await screen.findByRole('button', { name: 'Chuyển sách sang riêng tư' })).toBeInTheDocument()
})

test.each([
  ['books', 'Sổ tay N3', 'Flashcard N3'],
  ['flashcards', 'Flashcard N3', 'Sổ tay N3'],
])('applies the %s quick-action view semantically', async (view, visible, hidden) => {
  window.history.pushState({}, '', `/?view=${view}`)
  mockMixedLibrary()
  render(<Dashboard account={{ email: 'learner@gmail.com' }} />)
  expect(await screen.findByRole('heading', { name: visible })).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: hidden })).not.toBeInTheDocument()
})

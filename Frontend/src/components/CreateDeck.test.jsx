import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import CreateDeck from './CreateDeck'
import api from '../lib/api'

const studyModeStyles = readFileSync('src/components/StudyMode.css', 'utf8')
const appStyles = readFileSync('src/index.css', 'utf8')
const originalMatchMedia = window.matchMedia

vi.mock('../lib/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() },
}))

vi.mock('./ui/carousel', () => ({
  Carousel: ({ children }) => <div>{children}</div>,
  CarouselContent: ({ children }) => <div>{children}</div>,
  CarouselItem: ({ children }) => <div>{children}</div>,
  CarouselNext: () => null,
  CarouselPrevious: () => null,
}))

beforeEach(() => {
  vi.restoreAllMocks()
  localStorage.clear()
  sessionStorage.clear()
  api.get.mockReset()
  api.post.mockReset()
  api.delete.mockReset()
})

afterEach(() => {
  cleanup()
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: originalMatchMedia,
  })
})

function renderStudy(deck) {
  return render(
    <MemoryRouter initialEntries={[{ pathname: '/study', state: { deck } }]}>
      <Routes>
        <Route path="/study" element={<CreateDeck />} />
      </Routes>
    </MemoryRouter>,
  )
}

test('uses VNI as the upload generation source', () => {
  render(
    <MemoryRouter initialEntries={['/create']}>
      <Routes><Route path="/create" element={<CreateDeck />} /></Routes>
    </MemoryRouter>,
  )

  expect(screen.getByRole('heading', { name: 'Nguồn tạo thẻ: VNI' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Tạo bằng VNI' })).toBeInTheDocument()
  expect(screen.queryByRole('radiogroup', { name: 'Nguồn tạo thẻ' })).not.toBeInTheDocument()
})

test('opens bulk import from the manual tab without replacing manual rows', () => {
  render(
    <MemoryRouter initialEntries={['/create']}>
      <Routes><Route path="/create" element={<CreateDeck />} /></Routes>
    </MemoryRouter>,
  )
  fireEvent.click(screen.getByRole('button', { name: /Thủ công/i }))
  expect(screen.getAllByPlaceholderText('Thuật ngữ')).toHaveLength(3)
  fireEvent.click(screen.getByRole('button', { name: 'Nhập hàng loạt' }))
  expect(screen.getByRole('dialog', { name: 'Nhập dữ liệu hàng loạt' })).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Hủy' }))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(screen.getAllByPlaceholderText('Thuật ngữ')).toHaveLength(3)
})

test('appends bulk cards and saves through the existing manual endpoint', async () => {
  api.post.mockImplementation((url) => {
    if (url === 'decks/bulk-import/preview/') return Promise.resolve({ data: {
      schema: { type: 'japanese', column_count: 3 },
      cards: [{ record_number: 1, front_content: '食べる', front_reading: 'たべる', back_content: 'ăn', status: 'valid', warnings: [], errors: [] }],
      summary: { total: 1, valid: 1, warning: 0, invalid: 0, duplicate: 0, importable: 1 },
      messages: [], preview_limit: 100, preview_truncated: false,
    } })
    return Promise.resolve({ data: { id: 99, title: 'Deck Nhật', cards: [] } })
  })
  render(<MemoryRouter initialEntries={['/create']}><Routes><Route path="/create" element={<CreateDeck />} /></Routes></MemoryRouter>)
  const level = screen.getByRole('combobox', { name: /JLPT/i })
  fireEvent.change(level, { target: { value: 'n3' } })
  fireEvent.click(screen.getByRole('button', { name: /Thủ công/i }))
  fireEvent.change(screen.getByPlaceholderText('VD: Từ vựng N3...'), { target: { value: 'Deck Nhật' } })
  fireEvent.click(screen.getByRole('button', { name: 'Nhập hàng loạt' }))
  fireEvent.change(screen.getByRole('textbox', { name: 'Dữ liệu cần nhập' }), { target: { value: '食べる\tたべる\tăn' } })
  fireEvent.click(screen.getByRole('button', { name: 'Phân tích lại' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Thêm 1 thẻ' }))
  expect(screen.getByRole('status')).toHaveTextContent('Đã thêm 1 thẻ')
  expect(screen.getByDisplayValue('たべる')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /Lưu bộ thẻ/i }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('decks/create-manual/', expect.objectContaining({
    front_lang: 'Japanese', level: 'n3', cards: [expect.objectContaining({ front: '食べる', reading: 'たべる', back: 'ăn' })],
  })))
})

test('only shows the JLPT level selector while the deck uses Japanese', () => {
  render(
    <MemoryRouter initialEntries={['/create']}>
      <Routes><Route path="/create" element={<CreateDeck />} /></Routes>
    </MemoryRouter>,
  )

  expect(screen.getByRole('combobox', { name: /JLPT/i })).toBeInTheDocument()

  fireEvent.click(document.getElementById('ai-front-language'))
  fireEvent.click(screen.getAllByRole('option')[0])

  expect(screen.queryByRole('combobox', { name: /JLPT/i })).not.toBeInTheDocument()

  fireEvent.click(document.getElementById('ai-back-language'))
  fireEvent.click(screen.getAllByRole('option')[2])

  expect(screen.getByRole('combobox', { name: /JLPT/i })).toBeInTheDocument()
})

test('sends the selected JLPT level with an AI deck request', async () => {
  api.post.mockResolvedValue({ data: { id: 101, title: 'Japanese deck', cards: [] }, status: 201 })
  render(
    <MemoryRouter initialEntries={['/create']}>
      <Routes><Route path="/create" element={<CreateDeck />} /></Routes>
    </MemoryRouter>,
  )

  fireEvent.change(screen.getByRole('combobox', { name: /JLPT/i }), { target: { value: 'n2' } })
  fireEvent.change(document.getElementById('deck-title'), { target: { value: 'Japanese deck' } })
  fireEvent.change(document.querySelector('input[type="file"]'), {
    target: { files: [new File(['term'], 'vocabulary.txt', { type: 'text/plain' })] },
  })
  fireEvent.click(screen.getByRole('button', { name: /VNI/i }))

  await waitFor(() => expect(api.post).toHaveBeenCalledWith('decks/create-ai/', expect.any(FormData)))
  expect(api.post.mock.calls[0][1].get('level')).toBe('n2')
  expect(api.post.mock.calls[0][1].get('ai_provider')).toBe('queued')
})

test('shows the existing study modes and the list study entry', () => {
  const deck = {
    id: 41,
    title: 'Mode deck',
    front_lang: 'Japanese',
    back_lang: 'Vietnamese',
    cards: [{ id: 1, front_content: 'One', back_content: 'Một' }],
  }

  renderStudy(deck)

  expect(screen.getByRole('button', { name: 'Thẻ ghi nhớ' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Học' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Học dạng danh sách' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Kiểm tra' })).toBeInTheDocument()
  expect(screen.queryByText('Khối hộp')).not.toBeInTheDocument()
  expect(screen.queryByText('Blast')).not.toBeInTheDocument()
  expect(screen.queryByText('Ghép thẻ')).not.toBeInTheDocument()
})

test('marks flashcard mode as current and keeps the mobile header free of overflow menus', () => {
  renderStudy({
    id: 141,
    title: 'Từ Vựng N2 まとめ luyện tập tổng hợp rất dài',
    front_lang: 'Japanese',
    back_lang: 'Vietnamese',
    cards: [{ id: 1, front_content: '改正', front_reading: 'かいせい', back_content: 'Sửa đổi' }],
  })

  expect(screen.getByRole('button', { name: 'Thẻ ghi nhớ' })).toHaveAttribute('aria-current', 'page')
  expect(screen.getByRole('button', { name: 'Quay lại Thư viện' })).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: /Từ Vựng N2/ })).toHaveAttribute(
    'title',
    'Từ Vựng N2 まとめ luyện tập tổng hợp rất dài',
  )
  expect(screen.queryByText('⋮')).not.toBeInTheDocument()
})

test('keeps the existing study-mode routes when switching modes', () => {
  const deck = {
    id: 142,
    title: 'Navigation deck',
    front_lang: 'Japanese',
    back_lang: 'Vietnamese',
    cards: [{ id: 1, front_content: '改正', back_content: 'Sửa đổi' }],
  }

  render(
    <MemoryRouter initialEntries={[{ pathname: '/study', state: { deck } }]}>
      <Routes>
        <Route path="/study" element={<CreateDeck />} />
        <Route path="/decks/:deckId/learn" element={<p>Đã mở chế độ học</p>} />
      </Routes>
    </MemoryRouter>,
  )

  fireEvent.click(screen.getByRole('button', { name: 'Học' }))
  expect(screen.getByText('Đã mở chế độ học')).toBeInTheDocument()
})

test('does not offer Japanese list study for a non-Japanese deck', () => {
  renderStudy({
    id: 42,
    title: 'English deck',
    front_lang: 'English',
    back_lang: 'Vietnamese',
    cards: [{ id: 2, front_content: 'Hello', back_content: 'Xin chào' }],
  })

  expect(screen.getByRole('button', { name: 'Thẻ ghi nhớ' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Học' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Kiểm tra' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Học dạng danh sách' })).not.toBeInTheDocument()
})

test('shows and hides a separately stored Hiragana reading on the card front', () => {
  const deck = {
    id: 51,
    title: 'Japanese reading',
    cards: [{ id: 1, front_content: '潰す', front_reading: 'つぶす', back_content: 'nghiền nát' }],
  }
  renderStudy(deck)

  const toggle = screen.getByRole('button', { name: 'Hiện Hiragana' })
  expect(screen.queryByText('つぶす')).not.toBeInTheDocument()
  fireEvent.click(toggle)
  expect(screen.getByText('つぶす')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Ẩn Hiragana' })).toBeInTheDocument()
})

test('hides editing controls for a community deck', () => {
  const deck = {
    id: 7,
    title: 'Community deck',
    front_lang: 'English',
    back_lang: 'Vietnamese',
    cards: [{ id: 1, front_content: 'Hello', back_content: 'Xin chào' }],
  }

  render(
    <MemoryRouter
      initialEntries={[{ pathname: '/study', state: { deck, readOnly: true } }]}
    >
      <Routes>
        <Route path="/study" element={<CreateDeck />} />
      </Routes>
    </MemoryRouter>,
  )

  expect(screen.queryByRole('button', { name: /Chỉnh sửa/i })).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: /Xáo trộn/i })).toBeInTheDocument()
})

test('keeps the public toggle out of the study screen', () => {
  const deck = {
    id: 17,
    title: 'Owner deck',
    is_public: false,
    cards: [{ id: 1, front_content: 'Hello', back_content: 'Xin chÃ o' }],
  }

  renderStudy(deck)

  expect(screen.queryByRole('button', { name: /Công khai bộ flashcard|Ẩn bộ flashcard khỏi cộng đồng/i })).not.toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalledWith('deck/17/toggle-public/')
})

test('saves learner-owned progress while studying a read-only community deck', async () => {
  localStorage.setItem('token', 'access-token')
  api.get.mockResolvedValue({ data: { cards: {} } })
  api.post.mockResolvedValue({
    data: { card_id: 1, status: 'known', known_count: 1, unknown_count: 0 },
  })
  const deck = {
    id: 8,
    title: 'Community deck',
    cards: [{ id: 1, front_content: 'Hello', back_content: 'Xin chào' }],
  }

  render(
    <MemoryRouter initialEntries={[{ pathname: '/study', state: { deck, readOnly: true } }]}>
      <Routes>
        <Route path="/study" element={<CreateDeck />} />
      </Routes>
    </MemoryRouter>,
  )

  expect(screen.queryByRole('button', { name: /Chỉnh sửa/i })).not.toBeInTheDocument()
  await waitFor(() => expect(api.get).toHaveBeenCalledWith('decks/8/progress/'))
  fireEvent.click(screen.getByRole('button', { name: 'Đánh dấu thẻ thuộc' }))
  await waitFor(() =>
    expect(api.post).toHaveBeenCalledWith('cards/1/progress/', { status: 'known' }),
  )
})

test('loads private progress and saves known status for an authenticated learner', async () => {
  localStorage.setItem('token', 'access-token')
  api.get.mockResolvedValue({
    data: { cards: { 1: 'unknown' }, known_cards: 0, unknown_cards: 1 },
  })
  api.post.mockResolvedValue({
    data: {
      card_id: 1,
      status: 'known',
      known_count: 1,
      unknown_count: 1,
      last_reviewed_at: '2026-07-12T11:00:00Z',
    },
  })
  const deck = {
    id: 7,
    title: 'Review deck',
    front_lang: 'English',
    back_lang: 'Vietnamese',
    cards: [{ id: 1, front_content: 'Hello', back_content: 'Xin chào' }],
  }

  render(
    <MemoryRouter initialEntries={[{ pathname: '/study', state: { deck, reviewMode: true } }]}>
      <Routes>
        <Route path="/study" element={<CreateDeck />} />
      </Routes>
    </MemoryRouter>,
  )

  expect(screen.getByRole('button', { name: 'Đánh dấu thẻ chưa thuộc' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Đánh dấu thẻ thuộc' })).toBeInTheDocument()
  expect(screen.getByText('Chưa thuộc')).toBeInTheDocument()
  expect(screen.getByText('Thuộc')).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Quên' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Khó' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Tốt' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Dễ' })).not.toBeInTheDocument()
  await waitFor(() =>
    expect(api.get).toHaveBeenCalledWith('decks/7/progress/'),
  )
  expect(screen.getByText(/Đã đánh dấu:/i)).toHaveTextContent('Chưa thuộc')

  fireEvent.click(screen.getByRole('button', { name: 'Đánh dấu thẻ thuộc' }))
  await waitFor(() =>
    expect(api.post).toHaveBeenCalledWith('cards/1/progress/', { status: 'known' }),
  )
})

test('uses keyboard 1 for unknown and blocks duplicate saves while pending', async () => {
  localStorage.setItem('token', 'access-token')
  api.get.mockResolvedValue({ data: { cards: {} } })
  let resolveProgress
  api.post.mockReturnValue(new Promise((resolve) => { resolveProgress = resolve }))
  const deck = {
    id: 9,
    title: 'Keyboard deck',
    cards: [{ id: 2, front_content: 'One', back_content: 'Một' }],
  }

  renderStudy(deck)
  await waitFor(() => expect(api.get).toHaveBeenCalledWith('decks/9/progress/'))
  fireEvent.keyDown(window, { key: '1' })
  fireEvent.click(screen.getByRole('button', { name: 'Đánh dấu thẻ chưa thuộc' }))

  expect(api.post).toHaveBeenCalledTimes(1)
  expect(api.post).toHaveBeenCalledWith('cards/2/progress/', { status: 'unknown' })
  expect(screen.getByRole('button', { name: 'Đánh dấu thẻ thuộc' })).toBeDisabled()

  resolveProgress({
    data: { card_id: 2, status: 'unknown', known_count: 0, unknown_count: 1 },
  })
  expect(await screen.findByText(/Hoàn thành phiên học/i)).toBeInTheDocument()
})

test('keeps the session open after a failed save', async () => {
  localStorage.setItem('token', 'access-token')
  api.get.mockResolvedValue({ data: { cards: {} } })
  api.post.mockRejectedValue(new Error('network'))
  vi.spyOn(window, 'alert').mockImplementation(() => {})
  const deck = {
    id: 10,
    title: 'Retry deck',
    cards: [{ id: 3, front_content: 'Retry', back_content: 'Lại' }],
  }

  renderStudy(deck)
  await waitFor(() => expect(api.get).toHaveBeenCalledWith('decks/10/progress/'))
  fireEvent.click(screen.getByRole('button', { name: 'Đánh dấu thẻ thuộc' }))

  await waitFor(() => expect(window.alert).toHaveBeenCalled())
  expect(screen.getByRole('button', { name: 'Đánh dấu thẻ thuộc' })).toBeEnabled()
  expect(screen.queryByText(/Hoàn thành phiên học/i)).not.toBeInTheDocument()
})

test('retries unknown cards and resets only after confirmation', async () => {
  localStorage.setItem('token', 'access-token')
  api.get.mockResolvedValue({ data: { cards: {} } })
  api.post.mockResolvedValue({
    data: { card_id: 4, status: 'unknown', known_count: 0, unknown_count: 1 },
  })
  api.delete.mockResolvedValue({})
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  const deck = {
    id: 11,
    title: 'Replay deck',
    cards: [{ id: 4, front_content: 'Again', back_content: 'Lại' }],
  }

  renderStudy(deck)
  await waitFor(() => expect(api.get).toHaveBeenCalledWith('decks/11/progress/'))
  fireEvent.click(screen.getByRole('button', { name: 'Đánh dấu thẻ chưa thuộc' }))
  expect(await screen.findByText(/Hoàn thành phiên học/i)).toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: 'Học lại thẻ chưa thuộc' }))
  expect(await screen.findByRole('button', { name: 'Đánh dấu thẻ chưa thuộc' })).toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: 'Đánh dấu thẻ chưa thuộc' }))
  expect(await screen.findByText(/Hoàn thành phiên học/i)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Đặt lại tiến độ' }))
  await waitFor(() => expect(api.delete).toHaveBeenCalledWith('decks/11/progress/'))
  expect(await screen.findByRole('button', { name: 'Đánh dấu thẻ thuộc' })).toBeInTheDocument()
})

test('lets learners switch between all, known, and unknown card groups', async () => {
  localStorage.setItem('token', 'access-token')
  api.get.mockResolvedValue({ data: { cards: { 5: 'known', 6: 'unknown' } } })
  const deck = {
    id: 12,
    title: 'Filter deck',
    cards: [
      { id: 5, front_content: 'Known card', back_content: 'Thuộc' },
      { id: 6, front_content: 'Unknown card', back_content: 'Chưa thuộc' },
    ],
  }

  renderStudy(deck)
  const selector = await screen.findByRole('combobox', { name: 'Chọn phần thẻ để học' })
  expect(screen.getByRole('option', { name: /Học lại tất cả/ })).toBeInTheDocument()
  expect(screen.getByRole('option', { name: /Chỉ thẻ đã thuộc/ })).toBeInTheDocument()
  expect(screen.getByRole('option', { name: /Chỉ thẻ chưa thuộc/ })).toBeInTheDocument()

  fireEvent.change(selector, { target: { value: 'unknown' } })
  expect(await screen.findByText('Unknown card')).toBeInTheDocument()
  expect(screen.queryByText('Known card')).not.toBeInTheDocument()
})

test('keeps the empty study state available in the redesigned mobile surface', () => {
  renderStudy({
    id: 143,
    title: 'Empty deck',
    front_lang: 'Japanese',
    back_lang: 'Vietnamese',
    cards: [],
  })

  expect(
    screen.getByRole('heading', { name: 'Không có thẻ trong phần học này' }),
  ).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Học lại tất cả' })).toBeInTheDocument()
})

test('mobile study CSS covers safe areas, fixed navigation spacing, and narrow screens', () => {
  expect(studyModeStyles).toContain('@media (max-width: 767px)')
  expect(studyModeStyles).toContain('@media (max-width: 375px)')
  expect(studyModeStyles).toContain('env(safe-area-inset-top)')
  expect(studyModeStyles).toContain('env(safe-area-inset-bottom)')
  expect(studyModeStyles).toMatch(/padding:[\s\S]*?calc\(7\.5rem \+ env\(safe-area-inset-bottom\)\)/)
  expect(studyModeStyles).toMatch(/overflow-x:\s*clip/)
  expect(studyModeStyles).not.toContain('overflow-x: scroll')
  expect(appStyles).toMatch(/\.mobile-bottom-nav\s*\{[\s\S]*?position:\s*fixed/)
  expect(appStyles).toMatch(/\.mobile-bottom-nav\s*\{[\s\S]*?bottom:\s*0/)
})

test('shows study context and progress counters for the active session', async () => {
  localStorage.setItem('token', 'access-token')
  api.get.mockResolvedValue({ data: { cards: { 13: 'known', 14: 'unknown' } } })
  const deck = {
    id: 13,
    title: 'Balanced study deck',
    cards: [
      { id: 13, front_content: 'Known', back_content: 'Thuộc' },
      { id: 14, front_content: 'Unknown', back_content: 'Chưa thuộc' },
      { id: 15, front_content: 'Pending', back_content: 'Chưa đánh giá' },
    ],
  }

  renderStudy(deck)
  await screen.findByRole('combobox', { name: 'Chọn phần thẻ để học' })
  expect(screen.getByRole('heading', { name: 'Balanced study deck' })).toBeInTheDocument()
  expect(screen.getByText('1 / 3 thẻ')).toBeInTheDocument()
  expect(screen.getByText('Thuộc: 1')).toBeInTheDocument()
  expect(screen.getByText('Chưa thuộc: 1')).toBeInTheDocument()
  expect(screen.getByText('Chưa đánh giá: 1')).toBeInTheDocument()
})

test('opens mobile flashcard instructions in a dialog instead of the page flow', async () => {
  localStorage.setItem('token', 'access-token')
  api.get.mockResolvedValue({ data: { cards: {} } })
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: vi.fn().mockImplementation((query) => ({
      matches: query === '(max-width: 767px)',
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  })

  renderStudy({
    id: 144,
    title: 'Mobile guide deck',
    front_lang: 'Japanese',
    back_lang: 'Vietnamese',
    cards: [
      {
        id: 21,
        front_content: '改正',
        front_reading: 'かいせい',
        back_content: 'Sửa đổi',
      },
    ],
  })

  expect(
    await screen.findByRole('dialog', { name: 'Cách sử dụng thẻ ghi nhớ' }),
  ).toBeInTheDocument()
  expect(screen.getByText('Vuốt ngang bình thường')).toBeInTheDocument()
  expect(
    screen.getByText(/Không cần nhấn giữ — vuốt sang trái hoặc phải để chuyển thẻ/),
  ).toBeInTheDocument()
  expect(screen.getByText('Nhấn giữ, rồi vuốt lên trái')).toBeInTheDocument()
  expect(screen.getByText('Nhấn giữ, rồi vuốt lên phải')).toBeInTheDocument()
  expect(screen.queryByLabelText('Hướng dẫn thao tác thẻ')).not.toBeInTheDocument()
  expect(document.body).toHaveStyle({ overflow: 'hidden' })

  fireEvent.click(screen.getByRole('button', { name: 'Bắt đầu học' }))

  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  expect(document.body).not.toHaveStyle({ overflow: 'hidden' })
})

test('shows mobile flashcard instructions only once per website session', async () => {
  localStorage.setItem('token', 'access-token')
  api.get.mockResolvedValue({ data: { cards: {} } })
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: vi.fn(() => ({
      matches: true,
      media: '(max-width: 767px)',
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  })

  const firstVisit = renderStudy({
    id: 146,
    title: 'First mobile visit',
    cards: [{ id: 23, front_content: '一', back_content: 'Một' }],
  })

  expect(await screen.findByRole('dialog')).toBeInTheDocument()
  expect(
    sessionStorage.getItem('webhocngonngu:flashcard-guide-shown'),
  ).toBe('1')
  fireEvent.click(screen.getByRole('button', { name: 'Bắt đầu học' }))
  firstVisit.unmount()

  renderStudy({
    id: 147,
    title: 'Second mobile visit',
    cards: [{ id: 24, front_content: '二', back_content: 'Hai' }],
  })

  await waitFor(() =>
    expect(api.get).toHaveBeenCalledWith('decks/147/progress/'),
  )
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})

test('closes the mobile flashcard instructions with Escape', async () => {
  localStorage.setItem('token', 'access-token')
  api.get.mockResolvedValue({ data: { cards: {} } })
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    writable: true,
    value: vi.fn(() => ({
      matches: true,
      media: '(max-width: 767px)',
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  })

  renderStudy({
    id: 145,
    title: 'Escape guide deck',
    cards: [{ id: 22, front_content: '門', back_content: 'Cổng' }],
  })

  expect(await screen.findByRole('dialog')).toBeInTheDocument()
  fireEvent.keyDown(window, { key: 'Escape' })
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
})

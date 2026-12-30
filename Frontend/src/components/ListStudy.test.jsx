import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest'

import api from '../lib/api'
import {
  DEFAULT_COLUMN_VISIBILITY,
  LEGACY_LIST_STUDY_COLUMNS_KEY,
  LIST_STUDY_COLUMNS_KEY,
  canHideColumn,
  sanitizeColumnVisibility,
} from '../lib/listStudyColumns'
import ListStudy from './ListStudy'

const listStudyStyles = readFileSync('src/components/ListStudy.css', 'utf8')

vi.mock('../lib/api', () => ({
  default: { get: vi.fn() },
}))

const deck = {
  id: 72,
  title: 'Từ vựng N3',
  front_lang: 'Japanese',
  back_lang: 'Vietnamese',
  cards: [
    {
      id: 1,
      front_content: '食べる',
      front_reading: 'たべる',
      back_content: 'ăn; dùng bữa',
    },
    {
      id: 2,
      front_content: '勉強',
      front_reading: 'べんきょう',
      back_content: 'học tập',
    },
  ],
}

function renderListStudy({
  routeDeck = deck,
  routeDeckId = String(deck.id),
  readOnly = false,
} = {}) {
  const state = routeDeck ? { deck: routeDeck, readOnly } : undefined
  return render(
    <MemoryRouter initialEntries={[{ pathname: `/decks/${routeDeckId}/list`, state }]}>
      <Routes>
        <Route path="/decks/:deckId/list" element={<ListStudy />} />
        <Route path="/study" element={<p>Trang chi tiết</p>} />
        <Route path="/decks/:deckId/learn" element={<p>Trang học</p>} />
        <Route path="/decks/:deckId/test" element={<p>Trang kiểm tra</p>} />
      </Routes>
    </MemoryRouter>,
  )
}

function installSpeechSynthesis({
  voices = [
    { lang: 'en-US', name: 'English' },
    { lang: 'ja', name: 'Japanese generic' },
    { lang: 'ja-JP', name: 'Japanese Japan' },
  ],
} = {}) {
  const listeners = new Map()
  const speech = {
    cancel: vi.fn(),
    resume: vi.fn(),
    speak: vi.fn((utterance) => utterance.onstart?.()),
    getVoices: vi.fn(() => voices),
    addEventListener: vi.fn((name, callback) => listeners.set(name, callback)),
    removeEventListener: vi.fn((name) => listeners.delete(name)),
    emit: (name) => listeners.get(name)?.(),
  }
  class MockUtterance {
    constructor(text) {
      this.text = text
    }
  }
  Object.defineProperty(window, 'speechSynthesis', {
    configurable: true,
    value: speech,
  })
  Object.defineProperty(window, 'SpeechSynthesisUtterance', {
    configurable: true,
    value: MockUtterance,
  })
  return speech
}

function installMatchMedia(matches = false) {
  Object.defineProperty(window, 'matchMedia', {
    configurable: true,
    value: vi.fn(() => ({
      matches,
      media: '(max-width: 767px)',
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
    })),
  })
}

beforeEach(() => {
  localStorage.clear()
  api.get.mockReset()
  api.get.mockResolvedValue({ data: deck })
  installMatchMedia(false)
  installSpeechSynthesis()
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('chuẩn hóa cấu hình cột', () => {
  test('merge field bị thiếu và bỏ qua field không phải boolean', () => {
    expect(sanitizeColumnVisibility({ kanji: false, hiragana: 'yes' })).toEqual({
      kanji: false,
      hiragana: true,
      meaning: true,
    })
  })

  test('khôi phục mặc định nếu dữ liệu không phải object hoặc ẩn cả ba cột', () => {
    expect(sanitizeColumnVisibility(null)).toEqual(DEFAULT_COLUMN_VISIBILITY)
    expect(sanitizeColumnVisibility({
      kanji: false,
      hiragana: false,
      meaning: false,
    })).toEqual(DEFAULT_COLUMN_VISIBILITY)
  })

  test('helper canHideColumn chỉ cho ẩn khi còn cột khác đang hiển thị', () => {
    expect(canHideColumn('kanji', DEFAULT_COLUMN_VISIBILITY)).toBe(true)
    expect(canHideColumn('kanji', {
      kanji: true,
      hiragana: false,
      meaning: false,
    })).toBe(false)
  })
})

describe('hiển thị và accessibility của cột', () => {
  test('mặc định dùng table semantic và hiển thị đủ ba cột theo đúng thứ tự card', () => {
    renderListStudy()

    const table = screen.getByRole('table', { name: 'Danh sách từ vựng' })
    expect(table.tagName).toBe('TABLE')
    expect(table.querySelector('thead')).toBeInTheDocument()
    expect(table.querySelector('tbody')).toBeInTheDocument()
    expect(within(table).getByRole('columnheader', { name: 'Kanji' })).toHaveAttribute('scope', 'col')
    expect(within(table).getByRole('columnheader', { name: 'Hiragana' })).toHaveAttribute('scope', 'col')
    expect(within(table).getByRole('columnheader', { name: 'Nghĩa' })).toHaveAttribute('scope', 'col')
    expect(table.querySelector('thead')).toHaveClass('list-study-table-header')

    const rows = within(table).getAllByRole('row')
    expect(rows).toHaveLength(3)
    expect(rows[1]).toHaveTextContent('1')
    expect(rows[1]).toHaveTextContent('食べる')
    expect(rows[2]).toHaveTextContent('勉強')
  })

  test.each([
    ['Kanji', 'kanji'],
    ['Hiragana', 'hiragana'],
    ['Nghĩa', 'meaning'],
  ])('có thể ẩn riêng cột %s bằng switch semantic', (label) => {
    renderListStudy()

    const control = screen.getByRole('switch', { name: `Hiển thị cột ${label}` })
    expect(control.tagName).toBe('BUTTON')
    expect(control).toHaveAttribute('aria-checked', 'true')
    fireEvent.click(control)

    expect(control).toHaveAttribute('aria-checked', 'false')
    expect(screen.queryByRole('columnheader', { name: label })).not.toBeInTheDocument()
  })

  test('không thể ẩn cột cuối cùng và hiển thị snackbar thay cho cảnh báo cố định', () => {
    renderListStudy()

    fireEvent.click(screen.getByRole('switch', { name: 'Hiển thị cột Hiragana' }))
    fireEvent.click(screen.getByRole('switch', { name: 'Hiển thị cột Nghĩa' }))

    const lastColumn = screen.getByRole('switch', { name: 'Hiển thị cột Kanji' })
    expect(lastColumn).toHaveAttribute('data-last-visible', 'true')
    expect(screen.queryByText('Cần hiển thị ít nhất một cột.')).not.toBeInTheDocument()
    fireEvent.click(lastColumn)
    expect(screen.getByRole('status')).toHaveTextContent('Cần hiển thị ít nhất một cột.')
    expect(screen.getByRole('columnheader', { name: 'Kanji' })).toBeInTheDocument()
  })

  test('lưu cấu hình mới vào localStorage sau khi thay đổi', async () => {
    renderListStudy()
    fireEvent.click(screen.getByRole('switch', { name: 'Hiển thị cột Kanji' }))

    await waitFor(() => expect(
      JSON.parse(localStorage.getItem(LIST_STUDY_COLUMNS_KEY)),
    ).toEqual({ kanji: false, hiragana: true, meaning: true }))
  })

  test('khôi phục cấu hình hợp lệ từ localStorage', () => {
    localStorage.setItem(
      LIST_STUDY_COLUMNS_KEY,
      JSON.stringify({ kanji: false, hiragana: true, meaning: false }),
    )
    renderListStudy()

    expect(screen.queryByRole('columnheader', { name: 'Kanji' })).not.toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: 'Hiragana' })).toBeInTheDocument()
    expect(screen.queryByRole('columnheader', { name: 'Nghĩa' })).not.toBeInTheDocument()
  })

  test('JSON lỗi quay về mặc định mà không làm crash', () => {
    localStorage.setItem(LIST_STUDY_COLUMNS_KEY, '{invalid json')
    renderListStudy()

    expect(screen.getAllByRole('columnheader')).toHaveLength(4)
  })

  test('cấu hình thiếu field được merge với mặc định', () => {
    localStorage.setItem(
      LIST_STUDY_COLUMNS_KEY,
      JSON.stringify({ kanji: false }),
    )
    renderListStudy()

    expect(screen.queryByRole('columnheader', { name: 'Kanji' })).not.toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: 'Hiragana' })).toBeInTheDocument()
    expect(screen.getByRole('columnheader', { name: 'Nghĩa' })).toBeInTheDocument()
  })

  test('cấu hình ẩn cả ba cột được sửa về mặc định hợp lệ', () => {
    localStorage.setItem(
      LIST_STUDY_COLUMNS_KEY,
      JSON.stringify({ kanji: false, hiragana: false, meaning: false }),
    )
    renderListStudy()

    expect(screen.getAllByRole('columnheader')).toHaveLength(4)
    expect(screen.getByRole('switch', { name: 'Hiển thị cột Kanji' })).not.toBeDisabled()
  })

  test('đọc key cũ và migrate sang key namespaced mới', async () => {
    localStorage.setItem(
      LEGACY_LIST_STUDY_COLUMNS_KEY,
      JSON.stringify({ kanji: true, hiragana: false, meaning: false }),
    )
    renderListStudy()

    expect(screen.getByRole('columnheader', { name: 'Kanji' })).toBeInTheDocument()
    expect(screen.queryByRole('columnheader', { name: 'Hiragana' })).not.toBeInTheDocument()
    await waitFor(() => expect(
      JSON.parse(localStorage.getItem(LIST_STUDY_COLUMNS_KEY)),
    ).toEqual({ kanji: true, hiragana: false, meaning: false }))
  })
})

describe('dữ liệu deck và trạng thái tải', () => {
  test('tải đúng deck theo route khi mở trực tiếp hoặc reload', async () => {
    api.get.mockResolvedValueOnce({ data: deck })
    renderListStudy({ routeDeck: null })

    expect(screen.getByRole('status')).toHaveTextContent('Đang tải danh sách từ vựng')
    await waitFor(() => expect(api.get).toHaveBeenCalledWith('decks/72/'))
    expect(await screen.findByRole('heading', { name: 'Từ vựng N3' })).toBeInTheDocument()
    expect(screen.getByText('たべる')).toBeInTheDocument()
  })

  test('hiển thị lỗi tải dễ hiểu và cho phép thử lại', async () => {
    api.get.mockRejectedValueOnce(new Error('network'))
    renderListStudy({ routeDeck: null })

    expect(await screen.findByRole('alert')).toHaveTextContent('Không thể tải danh sách từ.')
    expect(screen.queryByText('network')).not.toBeInTheDocument()
    api.get.mockResolvedValueOnce({ data: deck })
    fireEvent.click(screen.getByRole('button', { name: 'Thử lại' }))
    expect(await screen.findByText('べんきょう')).toBeInTheDocument()
    expect(api.get).toHaveBeenCalledTimes(2)
  })

  test('empty state không hiển thị table và có hướng dẫn thêm dữ liệu', () => {
    renderListStudy({
      routeDeck: { ...deck, id: 74, title: 'Deck trống', cards: [] },
      routeDeckId: '74',
    })

    expect(screen.getByText('Bộ thẻ chưa có từ vựng.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Thêm từ vựng' })).toBeInTheDocument()
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })

  test('null, undefined và khoảng trắng hiển thị placeholder mà không crash', () => {
    renderListStudy({
      routeDeck: {
        ...deck,
        id: 73,
        title: 'Thiếu dữ liệu',
        cards: [
          { id: 3, front_content: null, front_reading: ' かな ', back_content: undefined },
          { id: 4, front_content: '   ', front_reading: null, back_content: 'trống' },
        ],
      },
      routeDeckId: '73',
    })

    expect(screen.getAllByText('—').length).toBeGreaterThanOrEqual(3)
    expect(screen.getByText('かな')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Phát âm từ かな' })).toBeEnabled()
    expect(screen.getByRole('button', { name: 'Không có nội dung tiếng Nhật để phát âm' })).toBeDisabled()
  })

  test('không ép bộ thẻ ngôn ngữ khác vào bảng Kanji/Hiragana/Nghĩa', () => {
    renderListStudy({
      routeDeck: {
        ...deck,
        id: 77,
        title: 'English vocabulary',
        front_lang: 'English',
      },
      routeDeckId: '77',
    })

    expect(screen.getByRole('status')).toHaveTextContent('Chế độ này dành cho bộ thẻ tiếng Nhật')
    expect(screen.queryByRole('table')).not.toBeInTheDocument()
  })
})

describe('phát âm tiếng Nhật', () => {
  test('ưu tiên Hiragana, ja-JP chính xác và rate 0.9', () => {
    const speech = window.speechSynthesis
    renderListStudy()

    fireEvent.click(screen.getByRole('button', { name: 'Phát âm từ 食べる' }))

    expect(speech.speak).toHaveBeenCalledTimes(1)
    const utterance = speech.speak.mock.calls[0][0]
    expect(utterance.text).toBe('たべる')
    expect(utterance.lang).toBe('ja-JP')
    expect(utterance.rate).toBe(0.9)
    expect(utterance.voice).toEqual(expect.objectContaining({ lang: 'ja-JP' }))
    expect(speech.resume).toHaveBeenCalledOnce()
    expect(screen.getByRole('button', { name: 'Dừng phát âm từ 食べる' })).toBeInTheDocument()
  })

  test('dùng Kanji đã trim khi thiếu Hiragana', () => {
    const speech = window.speechSynthesis
    renderListStudy({
      routeDeck: {
        ...deck,
        id: 75,
        title: 'Kanji fallback',
        cards: [{ id: 5, front_content: ' 日本 ', front_reading: ' ', back_content: 'Nhật Bản' }],
      },
      routeDeckId: '75',
    })

    fireEvent.click(screen.getByRole('button', { name: 'Phát âm từ 日本' }))
    expect(speech.speak.mock.calls[0][0].text).toBe('日本')
  })

  test('phát từ mới cancel âm cũ và chỉ đánh dấu một hàng đang phát', () => {
    const speech = window.speechSynthesis
    renderListStudy()

    fireEvent.click(screen.getByRole('button', { name: 'Phát âm từ 食べる' }))
    const firstRow = screen.getByRole('button', { name: 'Dừng phát âm từ 食べる' }).closest('tr')
    expect(firstRow).toHaveAttribute('data-speaking', 'true')

    fireEvent.click(screen.getByRole('button', { name: 'Phát âm từ 勉強' }))
    expect(speech.cancel).toHaveBeenCalledTimes(2)
    expect(speech.speak).toHaveBeenCalledTimes(2)
    expect(firstRow).toHaveAttribute('data-speaking', 'false')
    expect(screen.getByRole('button', { name: 'Dừng phát âm từ 勉強' }).closest('tr')).toHaveAttribute('data-speaking', 'true')
  })

  test('nhấn lại từ đang đọc sẽ dừng và unmount cleanup âm thanh', () => {
    const speech = window.speechSynthesis
    const view = renderListStudy()

    fireEvent.click(screen.getByRole('button', { name: 'Phát âm từ 食べる' }))
    fireEvent.click(screen.getByRole('button', { name: 'Dừng phát âm từ 食べる' }))
    expect(speech.speak).toHaveBeenCalledTimes(1)
    expect(speech.cancel).toHaveBeenCalledTimes(2)

    view.unmount()
    expect(speech.cancel).toHaveBeenCalledTimes(3)
    expect(speech.removeEventListener).toHaveBeenCalledWith('voiceschanged', expect.any(Function))
  })

  test('onerror reset trạng thái phát mà không làm lỗi component', () => {
    const speech = window.speechSynthesis
    renderListStudy()
    fireEvent.click(screen.getByRole('button', { name: 'Phát âm từ 食べる' }))

    const utterance = speech.speak.mock.calls[0][0]
    act(() => utterance.onerror?.({ error: 'synthesis-failed' }))

    expect(screen.getByRole('button', { name: 'Phát âm từ 食べる' })).toBeInTheDocument()
    expect(screen.getByRole('status')).toHaveTextContent('Không thể phát âm thanh. Vui lòng thử lại.')
    expect(screen.getByText('食べる')).toBeInTheDocument()
  })

  test('không có nội dung sẽ disable và không gọi speak', () => {
    const speech = window.speechSynthesis
    renderListStudy({
      routeDeck: {
        ...deck,
        id: 76,
        cards: [{ id: 6, front_content: ' ', front_reading: null, back_content: 'trống' }],
      },
      routeDeckId: '76',
    })

    const button = screen.getByRole('button', { name: 'Không có nội dung tiếng Nhật để phát âm' })
    expect(button).toBeDisabled()
    expect(button).toHaveAttribute('aria-disabled', 'true')
    fireEvent.click(button)
    expect(speech.speak).not.toHaveBeenCalled()
  })

  test('trình duyệt không hỗ trợ vẫn hiển thị dữ liệu và disable nút có giải thích', () => {
    Object.defineProperty(window, 'speechSynthesis', {
      configurable: true,
      value: undefined,
    })
    Object.defineProperty(window, 'SpeechSynthesisUtterance', {
      configurable: true,
      value: undefined,
    })
    renderListStudy()

    expect(screen.getByText('食べる')).toBeInTheDocument()
    const button = screen.getByRole('button', { name: 'Phát âm từ 食べる' })
    expect(button).toBeDisabled()
    expect(button).toHaveAttribute('aria-disabled', 'true')
    expect(button).toHaveAttribute('title', 'Thiết bị này không hỗ trợ phát âm.')
    expect(screen.getByText('Thiết bị này không hỗ trợ phát âm.')).toBeInTheDocument()
  })
})

describe('giao diện danh sách trên điện thoại', () => {
  test('chuyển đúng sang từng chế độ học hiện có', () => {
    renderListStudy()
    fireEvent.click(screen.getByRole('button', { name: 'Học' }))
    expect(screen.getByText('Trang học')).toBeInTheDocument()

    cleanup()
    renderListStudy()
    fireEvent.click(screen.getByRole('button', { name: 'Kiểm tra' }))
    expect(screen.getByText('Trang kiểm tra')).toBeInTheDocument()

    cleanup()
    renderListStudy()
    fireEvent.click(screen.getByRole('button', { name: 'Thẻ ghi nhớ' }))
    expect(screen.getByText('Trang chi tiết')).toBeInTheDocument()
  })

  test('dùng card thay cho bảng, không có nút ba chấm và giữ nguyên nội dung dài', () => {
    installMatchMedia(true)
    const longMeaning = 'Một nghĩa tiếng Việt rất dài cần tự động xuống nhiều dòng mà không bị cắt mất nội dung.'
    renderListStudy({
      routeDeck: {
        ...deck,
        title: 'Tên bộ thẻ rất dài để xác nhận tiêu đề không làm vỡ bố cục trên màn hình nhỏ',
        cards: [{ ...deck.cards[0], back_content: longMeaning }],
      },
    })

    expect(screen.queryByRole('table')).not.toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Danh sách từ vựng' })).toBeInTheDocument()
    expect(screen.getByTestId('vocabulary-card')).toHaveTextContent(longMeaning)
    expect(screen.queryByRole('button', { name: /tuỳ chọn|thêm lựa chọn/i })).not.toBeInTheDocument()
    expect(screen.getByRole('heading', { name: /Tên bộ thẻ rất dài/ })).toBeInTheDocument()
  })

  test('ẩn hiện cột và phát âm chỉ đổi trạng thái đúng card trên mobile', () => {
    installMatchMedia(true)
    renderListStudy()

    fireEvent.click(screen.getByRole('switch', { name: 'Hiển thị cột Hiragana' }))
    expect(screen.queryByText('たべる')).not.toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: 'Phát âm từ 食べる' }))
    const cards = screen.getAllByTestId('vocabulary-card')
    expect(cards[0]).toHaveAttribute('data-speaking', 'true')
    expect(cards[1]).toHaveAttribute('data-speaking', 'false')
  })

  test('CSS bao phủ breakpoint bắt buộc, safe area và khoảng đệm tránh navbar che item cuối', () => {
    expect(listStudyStyles).toContain('@media (max-width: 767px)')
    expect(listStudyStyles).toContain('@media (max-width: 375px)')
    expect(listStudyStyles).toContain('env(safe-area-inset-bottom)')
    expect(listStudyStyles).toMatch(/padding-bottom:\s*calc\(7rem \+ env\(safe-area-inset-bottom\)\)/)
    expect(listStudyStyles).not.toContain('overflow-x: scroll')
  })
})

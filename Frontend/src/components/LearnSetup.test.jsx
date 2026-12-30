import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import LearnSetup from './LearnSetup'
import api from '../lib/api'

vi.mock('../lib/api', () => ({
  default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() },
}))

const deck = {
  id: 42,
  title: 'Từ vựng N3',
  front_lang: 'Japanese',
  back_lang: 'Vietnamese',
  cards: [
    { id: 1, front_content: '猫', back_content: 'mèo' },
    { id: 2, front_content: '犬', back_content: 'chó' },
    { id: 3, front_content: '鳥', back_content: 'chim' },
  ],
}

function renderSetup(state = { deck }) {
  return render(
    <MemoryRouter initialEntries={[{ pathname: '/decks/42/learn', state }]}>
      <Routes>
        <Route path="/decks/:deckId/learn" element={<LearnSetup />} />
        <Route path="/decks/:deckId/learn/session/:sessionId" element={<div>Phiên học đã sẵn sàng</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  localStorage.setItem('token', 'access-token')
  api.get.mockReset()
  api.post.mockReset()
  api.delete.mockReset()
  api.get.mockImplementation((url) => {
    if (url === 'decks/42/progress/') return Promise.resolve({ data: { cards: { 1: 'known', 2: 'unknown' } } })
    if (url === 'decks/42/learn-sessions/') return Promise.resolve({ data: null, status: 204 })
    if (url === 'learn-sessions/88/question/') return Promise.resolve({ data: { id: 501, question_type: 'written', choices: [] } })
    if (url === 'decks/42/') return Promise.resolve({ data: deck })
    return Promise.reject(new Error(`Unexpected URL ${url}`))
  })
})

afterEach(() => cleanup())

test('shows session scope, direction, question type, and quantity settings', async () => {
  renderSetup()

  expect(await screen.findByRole('heading', { name: 'Thiết lập phiên Học' })).toBeInTheDocument()
  expect(screen.getByRole('radio', { name: /Chưa thuộc/i })).toBeChecked()
  expect(screen.getByRole('radio', { name: /Mặt trước → Mặt sau/i })).toBeChecked()
  expect(screen.getByRole('radio', { name: /Trắc nghiệm, nghĩa và Hiragana/i })).toBeChecked()
  expect(screen.getByRole('radio', { name: /Kanji → Hiragana \(nhập\)/i })).toBeInTheDocument()
  expect(screen.getByRole('radio', { name: /Kanji → Hiragana \(trắc nghiệm\)/i })).toBeInTheDocument()
  expect(screen.getByRole('radio', { name: /10 thẻ/i })).toBeInTheDocument()
  expect(screen.getByRole('radio', { name: /20 thẻ/i })).toBeInTheDocument()
  expect(screen.getByRole('radio', { name: /Toàn bộ/i })).toBeInTheDocument()
  expect(api.get).not.toHaveBeenCalledWith('account/ai-credentials/')
  expect(screen.queryByText(/API key/i)).not.toBeInTheDocument()
})

test('hides Kanji-reading modes and omits them from mixed Katakana-only lessons', async () => {
  const katakanaDeck = {
    ...deck,
    cards: [
      { id: 1, front_content: '\u30a2\u30af\u30bb\u30f3\u30c8', front_reading: '\u3042\u304f\u305b\u3093\u3068', back_content: 'd\u1ea5u nh\u1ea5n' },
      { id: 2, front_content: '\u30c6\u30b9\u30c8', front_reading: '\u3066\u3059\u3068', back_content: 'b\u00e0i ki\u1ec3m tra' },
    ],
  }
  api.post.mockResolvedValue({ data: { id: 88, status: 'active' } })
  renderSetup({ deck: katakanaDeck })

  await screen.findByRole('heading', { name: 'Thi\u1ebft l\u1eadp phi\u00ean H\u1ecdc' })
  expect(screen.queryByRole('radio', { name: /Kanji \u2192 Hiragana/ })).not.toBeInTheDocument()
  expect(screen.queryByRole('radio', { name: /Hiragana \u2192 Kanji/ })).not.toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: 'B\u1eaft \u0111\u1ea7u h\u1ecdc' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('decks/42/learn-sessions/', {
    scope: 'not_known',
    direction: 'front_to_back',
    question_types: ['multiple_choice', 'written'],
    limit: 20,
  }))
})

test('creates the lesson silently without exposing AI or API-key details', async () => {
  api.post.mockReturnValue(new Promise(() => {}))
  renderSetup()

  await screen.findByRole('heading', { name: 'Thiết lập phiên Học' })
  fireEvent.click(screen.getByRole('button', { name: 'Bắt đầu học' }))

  expect(await screen.findByRole('status')).toHaveTextContent('Đang tạo bài học…')
  expect(screen.getByRole('status')).not.toHaveTextContent(/AI|API key/i)
  expect(api.get).not.toHaveBeenCalledWith('account/ai-credentials/')
})

test('creates a session using selected settings and navigates forward', async () => {
  api.post.mockResolvedValue({ data: { id: 88, status: 'active' } })
  renderSetup()
  await screen.findByRole('heading', { name: 'Thiết lập phiên Học' })

  fireEvent.click(screen.getByRole('radio', { name: /^Tất cả/i }))
  fireEvent.click(screen.getByRole('radio', { name: /Mặt sau → Mặt trước/i }))
  fireEvent.click(screen.getByRole('radio', { name: /^Chỉ nhập nghĩa$/i }))
  fireEvent.click(screen.getByRole('radio', { name: /Toàn bộ/i }))
  fireEvent.click(screen.getByRole('button', { name: 'Bắt đầu học' }))

  await waitFor(() => expect(api.post).toHaveBeenCalledWith('decks/42/learn-sessions/', {
    scope: 'all',
    direction: 'back_to_front',
    question_types: ['written'],
    limit: 'all',
  }))
  expect(await screen.findByText('Phiên học đã sẵn sàng')).toBeInTheDocument()
})

test('shows an empty state for a scope without cards and allows changing it', async () => {
  api.get.mockImplementation((url) => {
    if (url === 'decks/42/progress/') return Promise.resolve({ data: { cards: {} } })
    if (url === 'decks/42/learn-sessions/') return Promise.resolve({ data: null, status: 204 })
    return Promise.resolve({ data: deck })
  })
  renderSetup()
  await screen.findByRole('heading', { name: 'Thiết lập phiên Học' })
  fireEvent.click(screen.getByRole('radio', { name: /Đã thuộc/i }))
  expect(screen.getByText(/Không có thẻ phù hợp/i)).toBeInTheDocument()
})

test('offers continue or confirmed restart when an active session exists', async () => {
  api.get.mockImplementation((url) => {
    if (url === 'decks/42/progress/') return Promise.resolve({ data: { cards: {} } })
    if (url === 'decks/42/learn-sessions/') return Promise.resolve({ data: { id: 77, status: 'active' }, status: 200 })
    return Promise.resolve({ data: deck })
  })
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  api.delete.mockResolvedValue({})
  renderSetup()

  fireEvent.click(await screen.findByRole('button', { name: 'Bắt đầu lại' }))
  await waitFor(() => expect(api.delete).toHaveBeenCalledWith('learn-sessions/77/'))
  expect(screen.getByRole('heading', { name: 'Thiết lập phiên Học' })).toBeInTheDocument()
})

test('shows API errors without losing the selected settings', async () => {
  api.post.mockRejectedValue({ response: { data: { detail: 'Không thể tạo phiên.' } } })
  renderSetup()
  await screen.findByRole('heading', { name: 'Thiết lập phiên Học' })
  fireEvent.click(screen.getByRole('button', { name: 'Bắt đầu học' }))

  expect(await screen.findByRole('alert')).toHaveTextContent('Không thể tạo phiên.')
  expect(screen.getByRole('radio', { name: /Chưa thuộc/i })).toBeChecked()
})

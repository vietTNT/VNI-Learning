import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import TestSetup from './TestSetup'
import api from '../lib/api'

vi.mock('../lib/api', () => ({ default: { get: vi.fn(), post: vi.fn(), delete: vi.fn() } }))

const deck = { id: 42, title: 'N2', cards: Array.from({ length: 12 }, (_, index) => ({ id: index + 1 })) }

function renderPage() {
  return render(
    <MemoryRouter initialEntries={[{ pathname: '/decks/42/test', state: { deck } }]}>
      <Routes>
        <Route path="/decks/:deckId/test" element={<TestSetup />} />
        <Route path="/decks/:deckId/test/session/:sessionId" element={<div>Bài kiểm tra đã sẵn sàng</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  api.get.mockReset()
  api.post.mockReset()
  api.delete.mockReset()
  api.get.mockImplementation((url) => {
    if (url === 'decks/42/progress/') return Promise.resolve({ data: { cards: { 1: 'known', 2: 'unknown' } } })
    if (url === 'decks/42/test-sessions/') return Promise.resolve({ data: { draft: null, latest_submitted_id: 9 } })
    return Promise.resolve({ data: deck })
  })
})

afterEach(() => cleanup())

test('shows all test settings with safe defaults', async () => {
  renderPage()
  expect(await screen.findByRole('heading', { name: 'Thiết lập bài Kiểm tra' })).toBeInTheDocument()
  expect(screen.getByRole('checkbox', { name: 'Trắc nghiệm' })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Đúng / Sai' })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Nhập đáp án' })).toBeChecked()
  expect(screen.getByRole('radio', { name: '6 lựa chọn' })).toBeChecked()
  expect(screen.getByRole('radio', { name: 'Khó' })).toBeChecked()
  expect(screen.getByRole('checkbox', { name: 'Xáo trộn câu hỏi' })).toBeChecked()
})

test('creates a test with selected multi-type settings', async () => {
  api.post.mockResolvedValue({ data: { id: 88, actual_question_count: 5, questions: [] } })
  renderPage()
  await screen.findByRole('heading', { name: 'Thiết lập bài Kiểm tra' })
  fireEvent.click(screen.getByRole('checkbox', { name: 'Đúng / Sai' }))
  fireEvent.click(screen.getByRole('radio', { name: '5 câu' }))
  fireEvent.click(screen.getByRole('radio', { name: 'Mặt sau → Mặt trước' }))
  fireEvent.click(screen.getByRole('radio', { name: '4 lựa chọn' }))
  fireEvent.click(screen.getByRole('button', { name: 'Bắt đầu kiểm tra' }))

  await waitFor(() => expect(api.post).toHaveBeenCalledWith('decks/42/test-sessions/', {
    scope: 'all', question_count: 5,
    question_types: ['multiple_choice', 'written'],
    direction: 'back_to_front', option_count: 4,
    distractor_difficulty: 'hard', shuffle_questions: true, shuffle_choices: true,
  }))
  expect(await screen.findByText('Bài kiểm tra đã sẵn sàng')).toBeInTheDocument()
})

test('offers resuming or confirmed replacement for an existing draft', async () => {
  api.get.mockImplementation((url) => {
    if (url === 'decks/42/progress/') return Promise.resolve({ data: { cards: {} } })
    if (url === 'decks/42/test-sessions/') return Promise.resolve({ data: { draft: { id: 77 }, latest_submitted_id: null } })
    return Promise.resolve({ data: deck })
  })
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  api.delete.mockResolvedValue({})
  renderPage()
  fireEvent.click(await screen.findByRole('button', { name: 'Tạo bài mới' }))
  expect(api.delete).toHaveBeenCalledWith('test-sessions/77/')
  expect(await screen.findByRole('button', { name: 'Bắt đầu kiểm tra' })).toBeInTheDocument()
})

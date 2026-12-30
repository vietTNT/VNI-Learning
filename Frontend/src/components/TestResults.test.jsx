import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import TestResults from './TestResults'
import api from '../lib/api'

vi.mock('../lib/api', () => ({ default: { get: vi.fn(), post: vi.fn() } }))

const result = {
  id: 8, deck_id: 42, deck_title: 'N2', status: 'submitted', score: 50,
  actual_question_count: 2, correct_count: 1, incorrect_count: 1, unanswered_count: 0,
  by_type: { written: { total: 2, correct: 1, incorrect: 1, unanswered: 0 } },
  questions: [
    { id: 1, position: 0, question_type: 'written', prompt_snapshot: '猫', correct_answer_snapshot: 'mèo', response: { submitted_text: 'mèo', is_correct: true } },
    { id: 2, position: 1, question_type: 'written', prompt_snapshot: '犬', correct_answer_snapshot: 'chó', response: { submitted_text: 'mèo', is_correct: false } },
  ],
}

function renderPage() {
  api.get.mockResolvedValue({ data: result })
  return render(
    <MemoryRouter initialEntries={['/decks/42/test/session/8/results']}>
      <Routes>
        <Route path="/decks/:deckId/test/session/:sessionId/results" element={<TestResults />} />
        <Route path="/decks/:deckId/test/session/:sessionId" element={<div>Đã mở phiên làm lại câu sai</div>} />
        <Route path="/decks/:deckId/learn/session/:sessionId" element={<div>Học câu sai</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => { api.get.mockReset(); api.post.mockReset() })
afterEach(() => cleanup())

test('shows score, statistics, user answers, and correct answers', async () => {
  renderPage()
  expect(await screen.findByRole('heading', { name: 'Kết quả kiểm tra' })).toBeInTheDocument()
  expect(screen.getByText('50%')).toBeInTheDocument()
  expect(screen.getByText('1/2 câu đúng')).toBeInTheDocument()
  expect(screen.getByText('Đáp án đúng: chó')).toBeInTheDocument()
})

test('filters incorrect answers and retries them', async () => {
  api.post.mockResolvedValue({ data: { id: 10, status: 'draft' } })
  renderPage()
  await screen.findByRole('heading', { name: 'Kết quả kiểm tra' })
  fireEvent.click(screen.getByRole('button', { name: 'Sai' }))
  expect(screen.queryByText('猫')).not.toBeInTheDocument()
  expect(screen.getByText('犬')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Làm lại câu sai' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('test-sessions/8/retry-incorrect/', {}))
  expect(await screen.findByText('Đã mở phiên làm lại câu sai')).toBeInTheDocument()
})

test('sends incorrect cards into a dedicated Learn session', async () => {
  api.post.mockResolvedValue({ data: { id: 11, status: 'active' } })
  renderPage()
  await screen.findByRole('heading', { name: 'Kết quả kiểm tra' })
  fireEvent.click(screen.getByRole('button', { name: 'Học lại câu sai' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('test-sessions/8/learn-incorrect/', {}))
  expect(await screen.findByText('Học câu sai')).toBeInTheDocument()
})

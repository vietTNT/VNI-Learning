import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import TestSessionPage from './TestSessionPage'
import api from '../lib/api'

vi.mock('../lib/api', () => ({ default: { get: vi.fn(), put: vi.fn(), post: vi.fn() } }))

const draft = {
  id: 8, deck_id: 42, deck_title: 'N2', status: 'draft', actual_question_count: 3, answered_count: 0,
  questions: [
    { id: 1, position: 0, question_type: 'multiple_choice', prompt_snapshot: '猫', presented_answer_snapshot: '', choices: [{ id: 'a', text: 'mèo' }, { id: 'b', text: 'chó' }], response: null },
    { id: 2, position: 1, question_type: 'true_false', prompt_snapshot: '犬', presented_answer_snapshot: 'mèo', choices: [], response: null },
    { id: 3, position: 2, question_type: 'written', prompt_snapshot: '鳥', presented_answer_snapshot: '', choices: [], response: null },
  ],
}

function renderPage() {
  api.get.mockResolvedValue({ data: draft })
  return render(
    <MemoryRouter initialEntries={['/decks/42/test/session/8']}>
      <Routes>
        <Route path="/decks/:deckId/test/session/:sessionId" element={<TestSessionPage />} />
        <Route path="/decks/:deckId/test/session/:sessionId/results" element={<div>Kết quả đã mở</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  api.get.mockReset(); api.put.mockReset(); api.post.mockReset()
})
afterEach(() => cleanup())

test('renders one question, navigator, and does not leak grading', async () => {
  renderPage()
  expect(await screen.findByRole('heading', { name: '猫' })).toBeInTheDocument()
  expect(screen.getByText('Đã trả lời 0/3')).toBeInTheDocument()
  expect(screen.getByRole('navigation', { name: 'Điều hướng câu hỏi' })).toBeInTheDocument()
  expect(screen.queryByText(/đáp án đúng/i)).not.toBeInTheDocument()
})

test('autosaves choices without receiving correctness and supports keyboard navigation', async () => {
  api.put.mockResolvedValue({ data: { question_id: 1, selected_choice_id: 'a' } })
  renderPage()
  await screen.findByRole('heading', { name: '猫' })
  fireEvent.keyDown(window, { key: '1' })
  await waitFor(() => expect(api.put).toHaveBeenCalledWith('test-sessions/8/questions/1/response/', { selected_choice_id: 'a' }))
  expect(await screen.findByText('Đã lưu')).toBeInTheDocument()
  expect(screen.queryByText(/chính xác|chưa chính xác/i)).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Câu tiếp theo' }))
  expect(screen.getByRole('heading', { name: '犬' })).toBeInTheDocument()
})

test('warns about unanswered questions before submit', async () => {
  vi.spyOn(window, 'confirm').mockReturnValue(false)
  renderPage()
  fireEvent.click(await screen.findByRole('button', { name: 'Nộp bài' }))
  expect(window.confirm).toHaveBeenCalledWith(expect.stringMatching(/3 câu chưa trả lời/))
  expect(api.post).not.toHaveBeenCalled()
})

test('submits once and opens results after confirmation', async () => {
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  api.post.mockResolvedValue({ data: { id: 8, status: 'submitted' } })
  renderPage()
  fireEvent.click(await screen.findByRole('button', { name: 'Nộp bài' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('test-sessions/8/submit/', {}))
  expect(await screen.findByText('Kết quả đã mở')).toBeInTheDocument()
})

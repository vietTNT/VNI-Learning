import { fireEvent, render, screen, within } from '@testing-library/react'
import { expect, test, vi } from 'vitest'

import { AnswerFeedback, AnswerGrid, QuizHeader } from './QuizShell'
import { getAnswerLayout } from './quizLayout'

const shortChoices = [
  { id: 'a', text: '字' },
  { id: 'b', text: '何' },
  { id: 'c', text: '椅子' },
  { id: 'd', text: '眼鏡' },
]

test('uses a two-column grid for short Japanese answers', () => {
  expect(getAnswerLayout(shortChoices, 'reading_to_kanji')).toBe('grid')
  const { container } = render(
    <AnswerGrid choices={shortChoices} questionType="reading_to_kanji" onChoose={() => {}} />,
  )
  expect(container.querySelector('.quiz-answers')).toHaveAttribute('data-layout', 'grid')
})

test('uses one column when an answer is long or multiline', () => {
  const longChoices = [
    ...shortChoices.slice(0, 3),
    { id: 'd', text: 'Một câu trả lời dài cần được hiển thị trên toàn bộ chiều rộng' },
  ]
  expect(getAnswerLayout(longChoices, 'multiple_choice')).toBe('stack')
})

test('shows selected, incorrect, and revealed correct states with text alternatives', () => {
  const onChoose = vi.fn()
  const { rerender } = render(
    <AnswerGrid
      choices={shortChoices}
      questionType="reading_to_kanji"
      selectedId="b"
      onChoose={onChoose}
    />,
  )
  expect(screen.getByRole('button', { name: '2. 何' })).toHaveClass('is-selected')
  fireEvent.click(screen.getByRole('button', { name: '1. 字' }))
  expect(onChoose).toHaveBeenCalledWith('a')

  rerender(
    <AnswerGrid
      choices={shortChoices}
      questionType="reading_to_kanji"
      selectedId="b"
      correctText="字"
      feedback={{ is_correct: false }}
      onChoose={onChoose}
    />,
  )
  expect(screen.getByRole('button', { name: '2. 何' })).toHaveClass('is-incorrect')
  expect(screen.getByRole('button', { name: '1. 字' })).toHaveClass('is-correct')
  expect(screen.getByLabelText('Đáp án đã chọn sai')).toBeInTheDocument()
  expect(screen.getByLabelText('Đáp án đúng')).toBeInTheDocument()
})

test('shows feedback labels exactly once', () => {
  const { container } = render(
    <AnswerFeedback
      feedback={{ is_correct: true, correct_answer: '吐く' }}
      reading="はく"
      meaning="Thở ra, nôn ra"
    />,
  )
  const feedback = within(container.querySelector('.quiz-feedback'))

  expect(feedback.getByText('Đáp án', { selector: 'dt' })).toBeInTheDocument()
  expect(feedback.getByText('吐く', { selector: 'dd' })).toBeInTheDocument()
  expect(feedback.getByText('Cách đọc', { selector: 'dt' })).toBeInTheDocument()
  expect(feedback.getByText('はく', { selector: 'dd' })).toBeInTheDocument()
  expect(feedback.getByText('Nghĩa', { selector: 'dt' })).toBeInTheDocument()
  expect(feedback.getByText('Thở ra, nôn ra', { selector: 'dd' })).toBeInTheDocument()
  expect(feedback.queryByText('Đáp án: 吐く')).not.toBeInTheDocument()
  expect(feedback.queryByText('Cách đọc: はく')).not.toBeInTheDocument()
  expect(feedback.queryByText('Nghĩa: Thở ra, nôn ra')).not.toBeInTheDocument()
})

test('grows and brightens the flame as the correct streak increases', () => {
  const { container, rerender } = render(
    <QuizHeader score={1} streak={1} current={2} total={10} progress={0.1} onClose={() => {}} />,
  )
  expect(container.querySelector('.quiz-streak > span')).toHaveClass('streak-warm')

  rerender(
    <QuizHeader score={6} streak={6} current={7} total={10} progress={0.6} onClose={() => {}} />,
  )
  expect(container.querySelector('.quiz-streak > span')).toHaveClass('streak-inferno')
  expect(container.querySelector('.quiz-score strong')).toHaveTextContent('6')
})

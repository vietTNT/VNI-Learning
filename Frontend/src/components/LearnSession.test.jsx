import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import LearnSession from './LearnSession'
import api from '../lib/api'

vi.mock('../lib/api', () => ({
  default: { get: vi.fn(), post: vi.fn() },
}))

const session = { id: 9, deck_id: 42, status: 'active', total_cards: 4, mastered_cards: 0 }
const deck = { id: 42, title: 'Tiếng Nhật', cards: [] }
const multipleChoice = {
  id: 101,
  question_type: 'multiple_choice',
  direction: 'front_to_back',
  prompt_snapshot: '猫',
  example_snapshot: '____はかわいいです。',
  choices: [
    { card_id: 1, text: 'mèo' },
    { card_id: 2, text: 'chó' },
    { card_id: 3, text: 'chim' },
  ],
  status: 'pending',
}
const written = {
  id: 102,
  question_type: 'written',
  direction: 'front_to_back',
  prompt_snapshot: 'おはようございます。とても長い日本語の文章でも画面からあふれません。',
  choices: [],
  status: 'pending',
}
const reading = {
  id: 103,
  question_type: 'reading',
  direction: 'front_to_back',
  prompt_snapshot: '\u6f70\u3059',
  choices: [],
  status: 'pending',
}
const readingMultipleChoice = {
  id: 104,
  question_type: 'reading_multiple_choice',
  direction: 'front_to_back',
  prompt_snapshot: '潰す',
  choices: [
    { card_id: 1, text: 'つぶす' },
    { card_id: 2, text: 'つれる' },
    { card_id: 3, text: 'つける' },
    { card_id: 4, text: 'つぶる' },
  ],
  status: 'pending',
}
const disambiguatedReadingMultipleChoice = {
  ...readingMultipleChoice,
  prompt_snapshot: '注ぐ',
  hint_snapshot: 'Rót',
  hint_available: true,
  hint_required: true,
  ambiguity_mode: 'meaning_disambiguated',
}
const disambiguatedReading = {
  ...reading,
  prompt_snapshot: '注ぐ',
  hint_snapshot: 'Rót',
  hint_available: true,
  hint_required: true,
  ambiguity_mode: 'meaning_disambiguated',
}
const ambiguousReadingFallback = {
  id: 106,
  question_type: 'written',
  direction: 'front_to_back',
  prompt_snapshot: '治療',
  hint_snapshot: '',
  hint_available: false,
  hint_required: false,
  ambiguity_mode: 'fallback_written_reading',
  choices: [],
  status: 'pending',
}
const safeWrittenTsugu = {
  ...ambiguousReadingFallback,
  id: 107,
  prompt_snapshot: '未知語',
}
const safeWrittenSosogu = {
  ...ambiguousReadingFallback,
  id: 108,
  prompt_snapshot: '不明語',
}
const cardAuthoritativeTsugu = {
  ...reading,
  id: 109,
  prompt_snapshot: '注ぐ',
  ambiguity_mode: 'pronunciation_variant_ambiguous',
}
const cardAuthoritativeSosogu = {
  ...reading,
  id: 110,
  prompt_snapshot: '注ぐ',
  ambiguity_mode: 'pronunciation_variant_ambiguous',
}
const readingToKanji = {
  id: 105,
  question_type: 'reading_to_kanji',
  direction: 'back_to_front',
  prompt_snapshot: 'いす',
  hint_snapshot: 'cái ghế',
  hint_available: true,
  hint_required: false,
  ambiguity_mode: 'reading_unique',
  choices: [
    { choice_id: 'opaque-a', text: '椅子', source_type: 'flashcard' },
    { choice_id: 'opaque-b', text: '眼鏡', source_type: 'lexicon' },
    { choice_id: 'opaque-c', text: '学校', source_type: 'flashcard' },
    { choice_id: 'opaque-d', text: '時計', source_type: 'lexicon' },
  ],
  status: 'pending',
}

function renderSession(question = multipleChoice, state = { session, deck }) {
  const renderedSession = state?.session || session
  api.get.mockImplementation((url) => {
    if (url === 'learn-sessions/9/') return Promise.resolve({ data: renderedSession })
    if (url === 'learn-sessions/9/question/') return Promise.resolve({ data: question })
    if (url === 'decks/42/') return Promise.resolve({ data: deck })
    return Promise.reject(new Error(`Unexpected URL ${url}`))
  })
  return render(
    <MemoryRouter initialEntries={[{ pathname: '/decks/42/learn/session/9', state }]}>
      <Routes><Route path="/decks/:deckId/learn/session/:sessionId" element={<LearnSession />} /></Routes>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  api.get.mockReset()
  api.post.mockReset()
})

afterEach(() => cleanup())

test('renders a multiple-choice question without a leaked correct answer', async () => {
  renderSession()

  expect(await screen.findByRole('heading', { name: '猫' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /1\. mèo/i })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /2\. chó/i })).toBeInTheDocument()
  expect(screen.getByText('Câu ví dụ')).toBeInTheDocument()
  expect(screen.getByText(multipleChoice.example_snapshot)).toBeInTheDocument()
  expect(screen.queryByText(/correct_answer/i)).not.toBeInTheDocument()
  expect(multipleChoice).not.toHaveProperty('correct_answer')
})

test('submits a choice with click or number shortcut and blocks duplicate requests', async () => {
  let resolveAnswer
  api.post.mockReturnValue(new Promise((resolve) => { resolveAnswer = resolve }))
  renderSession()
  await screen.findByRole('heading', { name: '猫' })

  fireEvent.keyDown(window, { key: '2' })
  fireEvent.click(screen.getByRole('button', { name: /2\. chó/i }))
  expect(api.post).toHaveBeenCalledTimes(1)
  expect(api.post).toHaveBeenCalledWith('learn-sessions/9/answer/', { question_id: 101, selected_card_id: 2 })

  resolveAnswer({ data: { question_id: 101, is_correct: false, submitted_answer: 'chó', correct_answer: 'mèo' } })
  const incorrectFeedback = (await screen.findByText('Chưa chính xác')).closest('.quiz-feedback')
  expect(screen.getByText('chó')).toBeInTheDocument()
  expect(within(incorrectFeedback).getByText('mèo')).toBeInTheDocument()
})

test('submits written answers with Enter and shows correct feedback', async () => {
  api.post.mockResolvedValue({
    data: {
      question_id: 102,
      is_correct: true,
      submitted_answer: 'Chào buổi sáng',
      correct_answer: 'Chào buổi sáng',
      session: {
        ...session,
        correct_answers: 1,
        current_streak: 1,
        learning_cards: 1,
        remaining_cards: 3,
      },
    },
  })
  renderSession(written)
  const input = await screen.findByRole('textbox', { name: 'Nhập đáp án' })
  fireEvent.change(input, { target: { value: 'Chào buổi sáng' } })
  fireEvent.keyDown(input, { key: 'Enter', code: 'Enter' })

  await waitFor(() => expect(api.post).toHaveBeenCalledWith('learn-sessions/9/answer/', { question_id: 102, answer: 'Chào buổi sáng' }))
  expect(await screen.findByText('Chính xác')).toBeInTheDocument()
  expect(document.querySelector('.quiz-score strong')).toHaveTextContent('1')
  expect(screen.getByLabelText('Chuỗi đúng 1')).toBeInTheDocument()
})

test('renders and submits a Kanji to Hiragana question', async () => {
  api.post.mockResolvedValue({
    data: { question_id: 103, is_correct: true, submitted_answer: '\u3064\u3076\u3059', correct_answer: '\u3064\u3076\u3059' },
  })
  renderSession(reading)

  expect(await screen.findByRole('heading', { name: '\u6f70\u3059' })).toBeInTheDocument()
  const input = screen.getByRole('textbox', { name: 'Nhập Hiragana' })
  fireEvent.change(input, { target: { value: '\u3064\u3076\u3059' } })
  fireEvent.keyDown(input, { key: 'Enter', code: 'Enter' })

  await waitFor(() => expect(api.post).toHaveBeenCalledWith(
    'learn-sessions/9/answer/',
    { question_id: 103, answer: '\u3064\u3076\u3059' },
  ))
  expect(screen.queryByText('Câu hỏi nghĩa')).not.toBeInTheDocument()
})

test('renders and submits a Kanji to Hiragana multiple-choice question', async () => {
  api.post.mockResolvedValue({
    data: { question_id: 104, is_correct: true, submitted_answer: 'つぶす', correct_answer: 'つぶす' },
  })
  renderSession(readingMultipleChoice)

  expect(await screen.findByText('Chọn Hiragana đúng')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /1\. つぶす/i }))

  await waitFor(() => expect(api.post).toHaveBeenCalledWith(
    'learn-sessions/9/answer/',
    { question_id: 104, selected_card_id: 1 },
  ))
  expect(screen.queryByText('Câu hỏi nghĩa')).not.toBeInTheDocument()
})

test('renders the required meaning hint for multi-reading K-to-H MCQ', async () => {
  renderSession(disambiguatedReadingMultipleChoice)

  expect(await screen.findByRole('heading', { name: '注ぐ' })).toBeInTheDocument()
  expect(screen.getByText('Gợi ý')).toBeInTheDocument()
  expect(screen.getByText('Rót')).toBeInTheDocument()
  expect(screen.getAllByRole('button', { name: /^\d\./ })).toHaveLength(4)
  expect(screen.queryByText(/valid_readings|alternate_readings|correct_reading/i)).not.toBeInTheDocument()
})

test('renders the required meaning hint for multi-reading K-to-H typing fallback', async () => {
  renderSession(disambiguatedReading)

  expect(await screen.findByRole('heading', { name: '注ぐ' })).toBeInTheDocument()
  expect(screen.getByText('Gợi ý')).toBeInTheDocument()
  expect(screen.getByText('Rót')).toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: 'Nhập Hiragana' })).toBeInTheDocument()
})

test('renders ambiguous K-to-H fallback as meaning input, never Hiragana typing', async () => {
  renderSession(ambiguousReadingFallback)

  expect(await screen.findByRole('heading', { name: '治療' })).toBeInTheDocument()
  expect(screen.getByText('Câu hỏi nghĩa')).toBeInTheDocument()
  expect(screen.getByText('Cách đọc của từ này chưa thể xác minh, hãy nhập nghĩa phù hợp.')).toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: 'Nhập nghĩa' })).toHaveAttribute(
    'placeholder',
    'Nhập nghĩa của từ',
  )
  expect(screen.queryByRole('textbox', { name: 'Nhập Hiragana' })).not.toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /^\d\./ })).not.toBeInTheDocument()
  expect(screen.queryByText('Chọn Hiragana đúng')).not.toBeInTheDocument()
  expect(screen.queryByText('Gợi ý')).not.toBeInTheDocument()
})

test.each([
  ['source-invalid A', safeWrittenTsugu],
  ['source-invalid B', safeWrittenSosogu],
])('%s payload renders safe-written UX without leaking alternate readings', async (_name, payload) => {
  renderSession(payload)

  expect(await screen.findByRole('heading', { name: payload.prompt_snapshot })).toBeInTheDocument()
  expect(screen.getByText('Câu hỏi nghĩa')).toBeInTheDocument()
  expect(screen.getByText('Cách đọc của từ này chưa thể xác minh, hãy nhập nghĩa phù hợp.')).toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: 'Nhập nghĩa' })).toHaveAttribute(
    'placeholder',
    'Nhập nghĩa của từ',
  )
  expect(screen.queryByText('つぐ')).not.toBeInTheDocument()
  expect(screen.queryByText('そそぐ')).not.toBeInTheDocument()
  expect(screen.queryByText(/valid_readings|correct_reading|semantic|jmdict/i)).not.toBeInTheDocument()
})

test.each([
  ['Card 917 / つぐ', cardAuthoritativeTsugu],
  ['Card 918 / そそぐ', cardAuthoritativeSosogu],
])('%s uses pronunciation typing rather than safe-written meaning UX', async (_name, payload) => {
  renderSession(payload)

  expect(await screen.findByRole('heading', { name: '注ぐ' })).toBeInTheDocument()
  expect(screen.getAllByText('Nhập Hiragana')).toHaveLength(2)
  expect(screen.getByRole('textbox', { name: 'Nhập Hiragana' })).toBeInTheDocument()
  expect(screen.queryByText('Câu hỏi nghĩa')).not.toBeInTheDocument()
  expect(screen.queryByText(/chưa thể xác minh/)).not.toBeInTheDocument()
})

test('safe-written submits and skips through the existing answer endpoints', async () => {
  api.post
    .mockResolvedValueOnce({
      data: {
        question_id: safeWrittenTsugu.id,
        is_correct: true,
        submitted_answer: 'rót nước',
        correct_answer: 'rót nước',
      },
    })
    .mockResolvedValueOnce({
      data: {
        question_id: safeWrittenTsugu.id,
        is_correct: false,
        submitted_answer: '',
        correct_answer: 'rót nước',
      },
    })

  const first = renderSession(safeWrittenTsugu)
  const input = await screen.findByRole('textbox', { name: 'Nhập nghĩa' })
  fireEvent.change(input, { target: { value: 'rót nước' } })
  fireEvent.keyDown(input, { key: 'Enter', code: 'Enter' })
  await waitFor(() => expect(api.post).toHaveBeenCalledWith(
    'learn-sessions/9/answer/',
    { question_id: safeWrittenTsugu.id, answer: 'rót nước' },
  ))
  first.unmount()

  renderSession(safeWrittenTsugu)
  fireEvent.click(await screen.findByRole('button', { name: 'Không biết' }))
  expect(api.post).toHaveBeenCalledWith('learn-sessions/9/skip/', {})
})

test('safe-written continues to the next question without changing normal K-to-H rendering', async () => {
  api.post.mockResolvedValue({
    data: {
      question_id: safeWrittenTsugu.id,
      is_correct: true,
      submitted_answer: 'rót nước',
      correct_answer: 'rót nước',
    },
  })
  let questionCalls = 0
  renderSession(safeWrittenTsugu)
  api.get.mockImplementation((url) => {
    if (url === 'learn-sessions/9/') return Promise.resolve({ data: session })
    if (url === 'learn-sessions/9/question/') {
      questionCalls += 1
      return Promise.resolve({ data: questionCalls === 1 ? safeWrittenTsugu : readingMultipleChoice })
    }
    return Promise.resolve({ data: deck })
  })

  const input = await screen.findByRole('textbox', { name: 'Nhập nghĩa' })
  fireEvent.change(input, { target: { value: 'rót nước' } })
  fireEvent.keyDown(input, { key: 'Enter', code: 'Enter' })
  await screen.findByText('Chính xác')
  fireEvent.click(screen.getByRole('button', { name: 'Tiếp tục' }))

  expect(await screen.findByText('Chọn Hiragana đúng')).toBeInTheDocument()
  expect(screen.getAllByRole('button', { name: /^\d\./ })).toHaveLength(4)
})

test('generic written questions keep the generic meaning copy', async () => {
  renderSession(written)

  expect(await screen.findByRole('heading', { name: written.prompt_snapshot })).toBeInTheDocument()
  expect(screen.getByText('Nhập nghĩa phù hợp')).toBeInTheDocument()
  expect(screen.getByRole('textbox', { name: 'Nhập đáp án' })).toHaveAttribute(
    'placeholder',
    'Nhập một nghĩa đúng',
  )
  expect(screen.queryByText('Câu hỏi nghĩa')).not.toBeInTheDocument()
  expect(screen.queryByText(/chưa thể xác minh/)).not.toBeInTheDocument()
})

test('safe-written hides pronunciation audio while normal Japanese questions retain it', async () => {
  vi.stubGlobal('speechSynthesis', {
    getVoices: vi.fn(() => []),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    cancel: vi.fn(),
    resume: vi.fn(),
    speak: vi.fn(),
  })
  vi.stubGlobal('SpeechSynthesisUtterance', vi.fn(function Utterance(text) {
    this.text = text
  }))

  const fallback = renderSession(safeWrittenTsugu)
  await screen.findByRole('heading', { name: safeWrittenTsugu.prompt_snapshot })
  expect(screen.queryByRole('button', { name: 'Phát âm câu hỏi' })).not.toBeInTheDocument()
  fallback.unmount()

  renderSession(readingMultipleChoice)
  await screen.findByRole('heading', { name: readingMultipleChoice.prompt_snapshot })
  expect(screen.getByRole('button', { name: 'Phát âm câu hỏi' })).toBeInTheDocument()

  vi.unstubAllGlobals()
})

test('safe-written copy and controls remain usable at a 320px viewport', async () => {
  const originalWidth = window.innerWidth
  Object.defineProperty(window, 'innerWidth', { configurable: true, value: 320 })
  window.dispatchEvent(new Event('resize'))

  renderSession(safeWrittenTsugu)

  expect(await screen.findByText('Câu hỏi nghĩa')).toBeVisible()
  expect(screen.getByText('Cách đọc của từ này chưa thể xác minh, hãy nhập nghĩa phù hợp.')).toBeVisible()
  expect(screen.getByRole('textbox', { name: 'Nhập nghĩa' })).toBeVisible()
  expect(screen.getByRole('button', { name: 'Trả lời' })).toBeVisible()
  expect(screen.getByRole('button', { name: 'Không biết' })).toBeVisible()

  Object.defineProperty(window, 'innerWidth', { configurable: true, value: originalWidth })
  window.dispatchEvent(new Event('resize'))
})

test('does not render an empty K-to-H hint container', async () => {
  renderSession({
    ...readingMultipleChoice,
    hint_snapshot: '',
    hint_available: false,
    hint_required: false,
  })

  await screen.findByRole('heading', { name: readingMultipleChoice.prompt_snapshot })
  expect(screen.queryByText('Gợi ý')).not.toBeInTheDocument()
  expect(document.querySelector('.quiz-hint-region')).not.toBeInTheDocument()
})

test('renders Hiragana to Kanji in the shared answer grid', async () => {
  api.post.mockResolvedValue({
    data: {
      question_id: 105,
      is_correct: true,
      submitted_answer: '椅子',
      correct_answer: '椅子',
      correct_choice_id: 'opaque-a',
      reading: 'いす',
      meaning: 'cái ghế',
    },
  })
  renderSession(readingToKanji)

  expect(await screen.findByRole('heading', { name: 'いす' })).toBeInTheDocument()
  expect(screen.getByText('Chọn chữ Kanji phù hợp')).toBeInTheDocument()
  const hintToggle = screen.getByRole('button', { name: 'Xem gợi ý' })
  const hintRegion = screen.getByText('cái ghế').closest('.quiz-hint-region')
  expect(hintRegion).toHaveAttribute('aria-hidden', 'true')
  fireEvent.click(hintToggle)
  expect(screen.getByRole('button', { name: 'Ẩn gợi ý' })).toHaveAttribute('aria-expanded', 'true')
  expect(hintRegion).toHaveAttribute('aria-hidden', 'false')
  expect(screen.getByRole('button', { name: /1\. 椅子/i })).toBeInTheDocument()
  expect(document.querySelector('.quiz-answers')).toHaveAttribute('data-layout', 'grid')

  fireEvent.keyDown(window, { key: 'A' })
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('learn-sessions/9/answer/', {
    question_id: 105,
    selected_choice_id: 'opaque-a',
  }))
  const correctFeedback = (await screen.findByText('Chính xác')).closest('.quiz-feedback')
  expect(within(correctFeedback).getByText('いす')).toBeInTheDocument()
  expect(within(correctFeedback).getByText('cái ghế')).toBeInTheDocument()
})

test('toggles the optional hint without losing question state', async () => {
  renderSession(readingToKanji)
  const answer = await screen.findByRole('button', { name: /1\. 椅子/i })
  const hint = screen.getByText('cái ghế')
  const hintRegion = hint.closest('.quiz-hint-region')

  expect(hintRegion).toHaveAttribute('aria-hidden', 'true')
  fireEvent.click(screen.getByRole('button', { name: 'Xem gợi ý' }))
  expect(hintRegion).toHaveAttribute('aria-hidden', 'false')
  expect(answer).toBeEnabled()
  fireEvent.click(screen.getByRole('button', { name: 'Ẩn gợi ý' }))
  expect(hintRegion).toHaveAttribute('aria-hidden', 'true')
  expect(screen.getByRole('heading', { name: 'いす' })).toBeInTheDocument()
  expect(answer).toBeEnabled()
  expect(api.post).not.toHaveBeenCalled()
})

test('does not render a hint button when no valid hint exists', async () => {
  renderSession({
    ...readingToKanji,
    hint_snapshot: '',
    hint_available: false,
  })

  await screen.findByRole('heading', { name: 'いす' })
  expect(screen.queryByRole('button', { name: 'Xem gợi ý' })).not.toBeInTheDocument()
})

test('requires opening the hint before choosing among homophones', async () => {
  api.post.mockResolvedValue({
    data: {
      question_id: 105,
      is_correct: true,
      submitted_answer: '椅子',
      correct_answer: '椅子',
      correct_choice_id: 'opaque-a',
    },
  })
  renderSession({
    ...readingToKanji,
    ambiguity_mode: 'meaning_required',
    hint_required: true,
  })

  const answer = await screen.findByRole('button', { name: /1\. 椅子/i })
  expect(screen.getByText('Mở gợi ý để phân biệt các từ đồng âm')).toBeInTheDocument()
  expect(answer).toBeDisabled()
  fireEvent.keyDown(window, { key: 'A' })
  expect(api.post).not.toHaveBeenCalled()

  fireEvent.click(screen.getByRole('button', { name: 'Xem gợi ý' }))
  expect(answer).toBeEnabled()
  fireEvent.click(answer)
  await waitFor(() => expect(api.post).toHaveBeenCalledWith(
    'learn-sessions/9/answer/',
    { question_id: 105, selected_choice_id: 'opaque-a' },
  ))
})

test('uses the backend correct choice id for opaque-choice feedback', async () => {
  api.post.mockResolvedValue({
    data: {
      question_id: 105,
      is_correct: false,
      submitted_answer: '眼鏡',
      correct_answer: '椅子',
      correct_choice_id: 'opaque-a',
      reading: 'いす',
      meaning: 'cái ghế',
    },
  })
  renderSession(readingToKanji)
  const wrong = await screen.findByRole('button', { name: /2\. 眼鏡/i })
  fireEvent.click(wrong)

  await screen.findByText('Chưa chính xác')
  expect(wrong).toHaveClass('is-incorrect')
  expect(screen.getByRole('button', { name: /1\. 椅子/i })).toHaveClass('is-correct')
  expect(api.post).toHaveBeenCalledWith('learn-sessions/9/answer/', {
    question_id: 105,
    selected_choice_id: 'opaque-b',
  })
})

test('marks unknown with skip and reveals the answer', async () => {
  api.post.mockResolvedValue({ data: { question_id: 102, is_correct: false, submitted_answer: '', correct_answer: 'Chào buổi sáng' } })
  renderSession(written)
  fireEvent.click(await screen.findByRole('button', { name: 'Không biết' }))

  expect(api.post).toHaveBeenCalledWith('learn-sessions/9/skip/', {})
  expect(await screen.findByText('Chào buổi sáng')).toBeInTheDocument()
})

test('continues to the next question with button or Enter', async () => {
  api.post.mockResolvedValue({ data: { question_id: 101, is_correct: true, submitted_answer: 'mèo', correct_answer: 'mèo' } })
  let questionCalls = 0
  renderSession()
  api.get.mockImplementation((url) => {
    if (url === 'learn-sessions/9/') return Promise.resolve({ data: session })
    if (url === 'learn-sessions/9/question/') {
      questionCalls += 1
      return Promise.resolve({ data: questionCalls === 1 ? multipleChoice : written })
    }
    return Promise.resolve({ data: deck })
  })
  fireEvent.click(await screen.findByRole('button', { name: /1\. mèo/i }))
  await screen.findByText('Chính xác')
  fireEvent.keyDown(window, { key: 'Enter' })

  expect(await screen.findByRole('textbox', { name: 'Nhập đáp án' })).toBeInTheDocument()
})

test('shows loading and retries a question API error', async () => {
  api.get.mockImplementation((url) => {
    if (url === 'learn-sessions/9/') return Promise.resolve({ data: session })
    if (url === 'learn-sessions/9/question/') return Promise.reject(new Error('network'))
    return Promise.resolve({ data: deck })
  })
  render(
    <MemoryRouter initialEntries={[{ pathname: '/decks/42/learn/session/9', state: { session, deck } }]}>
      <Routes><Route path="/decks/:deckId/learn/session/:sessionId" element={<LearnSession />} /></Routes>
    </MemoryRouter>,
  )
  expect(screen.getByText('Đang tải câu hỏi…')).toBeInTheDocument()
  expect(await screen.findByRole('alert')).toHaveTextContent('Không thể tải câu hỏi')

  api.get.mockImplementation((url) => Promise.resolve({ data: url.includes('question') ? multipleChoice : session }))
  fireEvent.click(screen.getByRole('button', { name: 'Thử lại' }))
  expect(await screen.findByRole('heading', { name: '猫' })).toBeInTheDocument()
})

test('replaces a stale question from browser route state with the current backend question', async () => {
  const staleQuestion = {
    ...multipleChoice,
    id: 90,
    prompt_snapshot: '古い質問',
  }
  renderSession(written, { session, deck, question: staleQuestion })

  expect(await screen.findByRole('textbox', { name: 'Nhập đáp án' })).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: written.prompt_snapshot })).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: staleQuestion.prompt_snapshot })).not.toBeInTheDocument()
  expect(api.get).toHaveBeenCalledWith('learn-sessions/9/question/')
})

test('automatically loads the current question when answering a stale question returns 409', async () => {
  api.post.mockRejectedValueOnce({
    response: {
      status: 409,
      data: { detail: 'Question was already answered.' },
    },
  })
  renderSession()
  await screen.findByRole('heading', { name: '猫' })
  api.get.mockImplementation((url) => {
    if (url === 'learn-sessions/9/') return Promise.resolve({ data: session })
    if (url === 'learn-sessions/9/question/') return Promise.resolve({ data: written })
    return Promise.resolve({ data: deck })
  })

  fireEvent.click(screen.getByRole('button', { name: /1\. mèo/i }))

  expect(await screen.findByRole('textbox', { name: 'Nhập đáp án' })).toBeInTheDocument()
  expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  expect(api.post).toHaveBeenCalledWith('learn-sessions/9/answer/', {
    question_id: multipleChoice.id,
    selected_card_id: 1,
  })
})

test('shows mastered, learning, remaining progress without a duplicate pause button', async () => {
  const progressSession = { ...session, mastered_cards: 1, learning_cards: 1, remaining_cards: 2 }
  renderSession(multipleChoice, { session: progressSession, deck })

  expect(await screen.findByText('Đã làm chủ: 1')).toBeInTheDocument()
  expect(screen.getByText('Đang học: 1')).toBeInTheDocument()
  expect(screen.getByText('Còn lại: 2')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Thoát' })).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: 'Tạm dừng' })).not.toBeInTheDocument()
})

test('requires confirmation before exit and Escape never exits immediately', async () => {
  renderSession()
  await screen.findByRole('heading', { name: '猫' })

  fireEvent.keyDown(window, { key: 'Escape' })
  expect(screen.getByRole('dialog', { name: 'Thoát phiên học?' })).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Tiếp tục học' }))
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument()

  fireEvent.click(screen.getByRole('button', { name: 'Thoát' }))
  expect(screen.getByRole('dialog', { name: 'Thoát phiên học?' })).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Tạm dừng và thoát' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('learn-sessions/9/pause/', {}))
})

test('renders the completed result and starts all cards again after confirmation', async () => {
  const completed = {
    ...session,
    status: 'completed',
    mastered_cards: 4,
    learning_cards: 0,
    remaining_cards: 0,
    direction: 'front_to_back',
    question_types: ['multiple_choice', 'written'],
  }
  api.get.mockImplementation((url) => {
    if (url === 'learn-sessions/9/') return Promise.resolve({ data: completed })
    if (url === 'learn-sessions/9/question/') return Promise.resolve({ data: { session_complete: true, session: completed } })
    return Promise.resolve({ data: deck })
  })
  vi.spyOn(window, 'confirm').mockReturnValue(true)
  api.post.mockResolvedValue({ data: { ...session, id: 10 } })
  render(
    <MemoryRouter initialEntries={[{ pathname: '/decks/42/learn/session/9', state: { session: completed, deck } }]}>
      <Routes><Route path="/decks/:deckId/learn/session/:sessionId" element={<LearnSession />} /></Routes>
    </MemoryRouter>,
  )

  expect(await screen.findByRole('heading', { name: 'Hoàn thành phiên học' })).toBeInTheDocument()
  expect(screen.getByText('4 thẻ đã làm chủ')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Học lại tất cả' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('decks/42/learn-sessions/', {
    scope: 'all', direction: 'front_to_back', question_types: ['multiple_choice', 'written'], limit: 'all',
  }))
})

test('can relearn only unfinished cards without resetting saved progress', async () => {
  const partial = { ...session, status: 'completed', mastered_cards: 2, learning_cards: 1, remaining_cards: 1 }
  api.get.mockImplementation((url) => Promise.resolve({ data: url.includes('question') ? { session_complete: true, session: partial } : partial }))
  api.post.mockResolvedValue({ data: { ...session, id: 11, total_cards: 2 } })
  render(
    <MemoryRouter initialEntries={[{ pathname: '/decks/42/learn/session/9', state: { session: partial, deck } }]}>
      <Routes><Route path="/decks/:deckId/learn/session/:sessionId" element={<LearnSession />} /></Routes>
    </MemoryRouter>,
  )

  fireEvent.click(await screen.findByRole('button', { name: 'Học phần chưa làm chủ' }))
  expect(api.post).toHaveBeenCalledWith('learn-sessions/9/relearn/', {})
})

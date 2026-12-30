import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import api from '../lib/api'
import useJapaneseSpeech from '../hooks/useJapaneseSpeech'
import {
  AnswerGrid,
  QuestionCard,
  QuizHeader,
  QuizScreen,
} from './quiz/QuizShell'

const isTypingTarget = (target) => target?.tagName === 'INPUT' || target?.tagName === 'TEXTAREA' || target?.isContentEditable
const JAPANESE_TEXT = /[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]/

function testInstruction(type) {
  if (type === 'multiple_choice') return 'Chọn phương án phù hợp'
  if (type === 'true_false') return 'Nhận định này đúng hay sai?'
  return 'Nhập câu trả lời'
}

export default function TestSessionPage() {
  const { deckId, sessionId } = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const deck = location.state?.deck || null
  const returnTo = location.state?.returnTo || null
  const readOnly = location.state?.readOnly === true
  const [session, setSession] = useState(null)
  const [index, setIndex] = useState(0)
  const [answers, setAnswers] = useState({})
  const [saveStatus, setSaveStatus] = useState('')
  const [error, setError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const saveVersions = useRef({})
  const savedValues = useRef({})
  const writtenTimer = useRef(null)
  const {
    isSupported: speechSupported,
    speakingId,
    speak,
  } = useJapaneseSpeech()

  useEffect(() => {
    let active = true
    api.get(`test-sessions/${sessionId}/`).then(({ data }) => {
      if (!active) return
      if (data.status === 'submitted') {
        navigate(`/decks/${deckId}/test/session/${sessionId}/results`, {
          replace: true,
          state: { deck, returnTo, readOnly },
        })
        return
      }
      setSession(data)
      const restored = {}
      data.questions.forEach((question) => {
        if (!question.response) return
        restored[question.id] = question.question_type === 'multiple_choice' ? question.response.selected_choice_id : question.question_type === 'true_false' ? question.response.selected_boolean : question.response.submitted_text
        savedValues.current[question.id] = restored[question.id]
      })
      setAnswers(restored)
    }).catch(() => active && setError('Không thể tải bài kiểm tra.'))
    return () => { active = false; clearTimeout(writtenTimer.current) }
  }, [deck, deckId, navigate, readOnly, returnTo, sessionId])

  const questions = useMemo(() => session?.questions || [], [session])
  const question = questions[index]
  const isAnswered = useCallback((item) => {
    const value = answers[item.id]
    return item.question_type === 'true_false' ? value === true || value === false : Boolean(String(value ?? '').trim())
  }, [answers])
  const answeredCount = useMemo(() => questions.filter(isAnswered).length, [isAnswered, questions])

  const save = useCallback(async (item, value) => {
    const version = (saveVersions.current[item.id] || 0) + 1
    saveVersions.current[item.id] = version
    setSaveStatus('Đang lưu…'); setError('')
    const payload = item.question_type === 'multiple_choice' ? { selected_choice_id: value } : item.question_type === 'true_false' ? { selected_boolean: value } : { submitted_text: value }
    try {
      await api.put(`test-sessions/${sessionId}/questions/${item.id}/response/`, payload)
      savedValues.current[item.id] = value
      if (saveVersions.current[item.id] === version) setSaveStatus('Đã lưu')
    } catch {
      if (saveVersions.current[item.id] === version) {
        setSaveStatus('Lưu lỗi — thử lại')
        setError('Đáp án vẫn được giữ trên màn hình. Hãy chọn hoặc nhập lại để thử lưu.')
      }
    }
  }, [sessionId])

  const updateAnswer = useCallback((item, value) => {
    setAnswers((current) => ({ ...current, [item.id]: value }))
    if (item.question_type === 'written') {
      clearTimeout(writtenTimer.current)
      writtenTimer.current = setTimeout(() => save(item, value), 500)
    } else save(item, value)
  }, [save])

  const submit = async () => {
    const unanswered = questions.length - answeredCount
    if (unanswered && !window.confirm(`Bạn còn ${unanswered} câu chưa trả lời. Vẫn nộp bài?`)) return
    if (!unanswered && !window.confirm('Nộp bài kiểm tra? Sau khi nộp, đáp án không thể thay đổi.')) return
    setSubmitting(true); setError('')
    try {
      clearTimeout(writtenTimer.current)
      await Promise.all(questions.filter((item) => isAnswered(item) && savedValues.current[item.id] !== answers[item.id]).map((item) => save(item, answers[item.id])))
      await api.post(`test-sessions/${sessionId}/submit/`, {})
      navigate(`/decks/${deckId}/test/session/${sessionId}/results`, {
        state: { deck, returnTo, readOnly },
      })
    } catch { setError('Không thể nộp bài. Vui lòng thử lại.'); setSubmitting(false) }
  }

  useEffect(() => {
    const handleKey = (event) => {
      if (isTypingTarget(event.target)) return
      if (event.key === 'Escape') {
        if (window.confirm('Thoát bài kiểm tra? Các đáp án đã lưu vẫn được giữ lại.')) {
          navigate(`/decks/${deckId}/test`, { state: { deck, returnTo, readOnly } })
        }
        return
      }
      if (!question || question.question_type !== 'multiple_choice') return
      const letterIndex = ['a', 'b', 'c', 'd'].indexOf(event.key.toLowerCase())
      const choiceIndex = letterIndex >= 0 ? letterIndex : Number(event.key) - 1
      if (choiceIndex >= 0 && choiceIndex < question.choices.length) updateAnswer(question, question.choices[choiceIndex].id)
    }
    window.addEventListener('keydown', handleKey)
    return () => window.removeEventListener('keydown', handleKey)
  }, [deck, deckId, navigate, question, readOnly, returnTo, updateAnswer])

  if (error && !session) return <main className="mx-auto max-w-3xl p-6"><div role="alert" className="rounded-xl bg-red-50 p-4 text-red-800">{error}</div></main>
  if (!session || !question) return <main className="p-10 text-center text-slate-600">Đang tải bài kiểm tra…</main>

  const closeTest = () => {
    if (window.confirm('Thoát bài kiểm tra? Các đáp án đã lưu vẫn được giữ lại.')) {
      navigate(`/decks/${deckId}/test`, { state: { deck, returnTo, readOnly } })
    }
  }
  const trueFalseChoices = [
    { value: true, text: 'Đúng' },
    { value: false, text: 'Sai' },
  ]

  return <QuizScreen className="test-quiz-page">
      <QuizHeader
        onClose={closeTest}
        score={answeredCount}
        streak={0}
        current={index + 1}
        total={questions.length}
        progress={questions.length ? answeredCount / questions.length : 0}
        status={saveStatus}
      />
      <div className="quiz-test-status">
        <strong>Đã trả lời {answeredCount}/{questions.length}</strong>
        <span>{session.deck_title}</span>
      </div>
      {error && <div role="alert" className="mb-4 rounded-xl bg-red-50 p-4 text-red-800">{error}</div>}
      <QuestionCard
        eyebrow={testInstruction(question.question_type)}
        prompt={question.prompt_snapshot}
        detail={question.question_type === 'true_false' ? question.presented_answer_snapshot : null}
        lang={JAPANESE_TEXT.test(question.prompt_snapshot) ? 'ja' : 'und'}
        canSpeak={speechSupported && JAPANESE_TEXT.test(question.prompt_snapshot)}
        isSpeaking={speakingId === question.id}
        onSpeak={() => speak({ id: question.id, text: question.prompt_snapshot })}
      />
      {question.question_type === 'multiple_choice' && (
        <AnswerGrid
          choices={question.choices}
          questionType={question.question_type}
          selectedId={answers[question.id]}
          disabled={false}
          onChoose={(value) => updateAnswer(question, value)}
        />
      )}
      {question.question_type === 'true_false' && (
        <AnswerGrid
          choices={trueFalseChoices}
          questionType={question.question_type}
          selectedId={answers[question.id]}
          disabled={false}
          onChoose={(value) => updateAnswer(question, value)}
        />
      )}
      {question.question_type === 'written' && (
        <div className="quiz-written">
          <label htmlFor="test-written">Câu trả lời</label>
          <input id="test-written" value={answers[question.id] ?? ''} onChange={(event) => updateAnswer(question, event.target.value)} onBlur={() => save(question, answers[question.id] ?? '')} placeholder="Nhập đáp án" />
        </div>
      )}
      <div className="quiz-test-actions">
        <button type="button" disabled={index === 0} onClick={() => setIndex((value) => value - 1)}>Câu trước</button>
        <button type="button" disabled={index === questions.length - 1} onClick={() => setIndex((value) => value + 1)}>Câu tiếp theo</button>
      </div>
      <nav aria-label="Điều hướng câu hỏi" className="quiz-question-nav"><div>{questions.map((item, itemIndex) => <button type="button" key={item.id} aria-label={`Câu ${itemIndex + 1}${isAnswered(item) ? ', đã trả lời' : ', chưa trả lời'}`} aria-current={itemIndex === index ? 'step' : undefined} onClick={() => setIndex(itemIndex)} className={`${itemIndex === index ? 'is-current' : isAnswered(item) ? 'is-answered' : ''}`}>{itemIndex + 1}</button>)}</div></nav>
      <button type="button" onClick={submit} disabled={submitting} className="quiz-submit">{submitting ? 'Đang nộp…' : 'Nộp bài'}</button>
  </QuizScreen>
}

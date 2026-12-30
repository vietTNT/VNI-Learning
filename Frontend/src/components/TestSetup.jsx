import React, { useEffect, useMemo, useState } from 'react'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import { FaArrowLeft, FaClipboardCheck, FaCheckCircle } from 'react-icons/fa'
import api from '../lib/api'

const optionClass = (selected) => `flex min-h-12 cursor-pointer items-center gap-3 rounded-xl border px-4 py-3 transition focus-within:ring-2 focus-within:ring-blue-500 ${selected ? 'border-blue-500 bg-blue-50 text-blue-950 shadow-sm' : 'border-slate-200 bg-white text-slate-700 hover:border-blue-300'}`

export default function TestSetup() {
  const { deckId } = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const initialDeck = location.state?.deck || null
  const returnTo = location.state?.returnTo || null
  const readOnly = location.state?.readOnly === true
  const [deck, setDeck] = useState(initialDeck)
  const [progress, setProgress] = useState({})
  const [draft, setDraft] = useState(null)
  const [latestSubmittedId, setLatestSubmittedId] = useState(null)
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const [scope, setScope] = useState('all')
  const [questionCount, setQuestionCount] = useState(10)
  const [questionTypes, setQuestionTypes] = useState(['multiple_choice', 'true_false', 'written'])
  const [direction, setDirection] = useState('front_to_back')
  const [optionCount, setOptionCount] = useState(6)
  const [difficulty, setDifficulty] = useState('hard')
  const [shuffleQuestions, setShuffleQuestions] = useState(true)
  const [shuffleChoices, setShuffleChoices] = useState(true)

  useEffect(() => {
    let active = true
    const deckRequest = initialDeck ? Promise.resolve({ data: initialDeck }) : api.get(`decks/${deckId}/`)
    Promise.all([deckRequest, api.get(`decks/${deckId}/progress/`), api.get(`decks/${deckId}/test-sessions/`)])
      .then(([deckResponse, progressResponse, sessionResponse]) => {
        if (!active) return
        setDeck(deckResponse.data)
        setProgress(progressResponse.data?.cards || {})
        setDraft(sessionResponse.data?.draft || null)
        setLatestSubmittedId(sessionResponse.data?.latest_submitted_id || null)
      })
      .catch(() => active && setError('Không thể tải thiết lập bài kiểm tra.'))
      .finally(() => active && setLoading(false))
    return () => { active = false }
  }, [deckId, initialDeck])

  const counts = useMemo(() => {
    const cards = deck?.cards || []
    const known = cards.filter((card) => progress[card.id] === 'known').length
    return { all: cards.length, known, not_known: cards.length - known }
  }, [deck, progress])
  const availableCount = scope === 'incorrect' ? null : counts[scope]
  const hasEligibleCards = scope === 'incorrect' ? Boolean(latestSubmittedId) : Boolean(availableCount)
  const requestedNumber = questionCount === 'all' ? availableCount : questionCount
  const limited = availableCount !== null && requestedNumber > availableCount

  const toggleType = (type) => {
    setQuestionTypes((current) => current.includes(type) ? current.filter((item) => item !== type) : [...current, type])
  }
  const openSession = (session) =>
    navigate(`/decks/${deckId}/test/session/${session.id}`, {
      state: { session, deck, returnTo, readOnly },
    })

  const start = async () => {
    if (!questionTypes.length || !hasEligibleCards || submitting) return
    setSubmitting(true); setError('')
    try {
      const payload = {
        scope, question_count: questionCount, question_types: questionTypes,
        direction, option_count: optionCount, distractor_difficulty: difficulty,
        shuffle_questions: shuffleQuestions, shuffle_choices: shuffleChoices,
      }
      if (scope === 'incorrect') payload.source_session_id = latestSubmittedId
      const response = await api.post(`decks/${deckId}/test-sessions/`, payload)
      openSession(response.data)
    } catch (requestError) {
      setError(requestError.response?.data?.detail || 'Không thể tạo bài kiểm tra. Vui lòng thử lại.')
    } finally { setSubmitting(false) }
  }

  const replaceDraft = async () => {
    if (!window.confirm('Hủy bài đang làm để tạo bài kiểm tra mới?')) return
    try {
      await api.delete(`test-sessions/${draft.id}/`)
      setDraft(null)
    } catch { setError('Không thể hủy bài kiểm tra đang làm.') }
  }

  if (loading) return <main className="mx-auto max-w-5xl px-4 py-16 text-center text-slate-600">Đang tải thiết lập…</main>

  const radioGroup = (legend, name, value, setter, options, columns = 'sm:grid-cols-3') => (
    <fieldset><legend className="mb-3 font-bold text-slate-900">{legend}</legend><div className={`grid gap-3 ${columns}`}>{options.map(([option, label, disabled]) => <label key={option} className={`${optionClass(value === option)} ${disabled ? 'cursor-not-allowed opacity-50' : ''}`}><input type="radio" name={name} value={option} disabled={disabled} checked={value === option} onChange={() => setter(option)} /><span className="font-semibold">{label}</span></label>)}</div></fieldset>
  )

  return <main className="min-h-screen bg-slate-50 px-4 py-6 sm:py-10">
    <div className="mx-auto max-w-5xl">
      <button
        type="button"
        onClick={() => navigate('/study', { state: { deck, returnTo, readOnly } })}
        className="mb-6 flex min-h-11 items-center gap-2 rounded-lg px-2 font-semibold text-slate-600 hover:text-blue-700 focus:ring-2 focus:ring-blue-500"
      >
        <FaArrowLeft /> Quay lại bộ thẻ
      </button>
      <header className="test-setup-hero mb-7 rounded-3xl bg-gradient-to-br from-indigo-700 via-blue-700 to-cyan-700 p-6 text-white shadow-lg sm:p-8">
        <div className="test-setup-hero-content flex items-start gap-4"><span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-white/15"><FaClipboardCheck /></span><div className="test-setup-hero-copy"><p className="test-setup-deck-title text-sm font-semibold text-blue-100">{deck?.title}</p><h1 className="test-setup-title mt-1 text-2xl font-extrabold sm:text-3xl">Thiết lập bài Kiểm tra</h1><p className="test-setup-description mt-2 text-sm text-blue-100">Hoàn thành toàn bộ rồi nộp bài để xem điểm và đáp án.</p></div></div>
      </header>
      {error && <div role="alert" className="mb-5 rounded-xl border border-red-200 bg-red-50 p-4 text-red-800">{error}</div>}
      {draft ? <section className="rounded-2xl border border-blue-200 bg-white p-6 shadow-sm"><div className="flex gap-3"><FaCheckCircle className="mt-1 text-blue-600" /><div><h2 className="text-xl font-bold">Bạn có một bài kiểm tra đang làm</h2><p className="mt-1 text-slate-600">Đáp án đã lưu vẫn được giữ nguyên khi bạn tiếp tục.</p></div></div><div className="mt-6 flex flex-col gap-3 sm:flex-row"><button type="button" onClick={() => openSession(draft)} className="min-h-12 rounded-xl bg-blue-600 px-5 font-bold text-white">Tiếp tục bài cũ</button><button type="button" onClick={replaceDraft} className="min-h-12 rounded-xl border border-slate-300 px-5 font-bold">Tạo bài mới</button></div></section> :
        <section className="space-y-7 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-7">
          {radioGroup('Phạm vi thẻ', 'test-scope', scope, setScope, [['all', `Tất cả · ${counts.all}`], ['not_known', `Chưa thuộc · ${counts.not_known}`], ['known', `Đã thuộc · ${counts.known}`], ['incorrect', 'Câu sai bài trước', !latestSubmittedId]], 'sm:grid-cols-2 lg:grid-cols-4')}
          {radioGroup('Số câu', 'question-count', questionCount, setQuestionCount, [[5, '5 câu'], [10, '10 câu'], [20, '20 câu'], ['all', 'Toàn bộ']], 'grid-cols-2 sm:grid-cols-4')}
          {limited && <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-amber-900">Chỉ có {availableCount} thẻ phù hợp. Bài kiểm tra sẽ được giới hạn còn {availableCount} câu.</div>}
          <fieldset><legend className="mb-3 font-bold text-slate-900">Loại câu hỏi</legend><div className="grid gap-3 sm:grid-cols-3">{[['multiple_choice', 'Trắc nghiệm'], ['true_false', 'Đúng / Sai'], ['written', 'Nhập đáp án']].map(([type, label]) => <label key={type} className={optionClass(questionTypes.includes(type))}><input type="checkbox" aria-label={label} checked={questionTypes.includes(type)} onChange={() => toggleType(type)} /><span className="font-semibold">{label}</span></label>)}</div>{!questionTypes.length && <p role="alert" className="mt-2 text-sm font-semibold text-red-700">Hãy chọn ít nhất một loại câu hỏi.</p>}</fieldset>
          {radioGroup('Hướng kiểm tra', 'test-direction', direction, setDirection, [['front_to_back', 'Mặt trước → Mặt sau'], ['back_to_front', 'Mặt sau → Mặt trước'], ['mixed', 'Trộn hai hướng']])}
          {questionTypes.includes('multiple_choice') && radioGroup('Số lựa chọn trắc nghiệm', 'option-count', optionCount, setOptionCount, [[4, '4 lựa chọn'], [6, '6 lựa chọn'], [8, '8 lựa chọn']])}
          {radioGroup('Độ khó đáp án nhiễu', 'difficulty', difficulty, setDifficulty, [['standard', 'Tiêu chuẩn'], ['hard', 'Khó'], ['very_hard', 'Rất khó']])}
          <fieldset><legend className="mb-3 font-bold text-slate-900">Xáo trộn</legend><div className="grid gap-3 sm:grid-cols-2">{[[shuffleQuestions, setShuffleQuestions, 'Xáo trộn câu hỏi'], [shuffleChoices, setShuffleChoices, 'Xáo trộn đáp án']].map(([checked, setter, label]) => <label key={label} className={optionClass(checked)}><input type="checkbox" aria-label={label} checked={checked} onChange={(event) => setter(event.target.checked)} /><span className="font-semibold">{label}</span></label>)}</div></fieldset>
          <button type="button" onClick={start} disabled={!questionTypes.length || !hasEligibleCards || submitting} className="min-h-12 w-full rounded-xl bg-blue-600 px-5 font-bold text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50">{submitting ? 'Đang tạo bài…' : 'Bắt đầu kiểm tra'}</button>
        </section>}
    </div>
  </main>
}

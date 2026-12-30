import React, { useEffect, useMemo, useState } from 'react'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import { FaArrowLeft, FaBookOpen, FaCheckCircle } from 'react-icons/fa'
import api from '../lib/api'
import { mobileConfirm } from '../lib/mobileDialogs'

const optionClass = (selected) => `flex min-h-12 cursor-pointer items-center gap-3 rounded-xl border px-4 py-3 transition focus-within:ring-2 focus-within:ring-blue-500 focus-within:ring-offset-2 ${selected ? 'border-blue-500 bg-blue-50 text-blue-900 shadow-sm' : 'border-slate-200 bg-white text-slate-700 hover:border-blue-300'}`
const KANJI_QUESTION_TYPES = new Set(['reading', 'reading_multiple_choice', 'reading_to_kanji'])
const KANJI_CHARACTER = /[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF\u{20000}-\u{323AF}]/u

// React Strict Mode can mount this screen twice in development. Share an
// in-flight GET so the API is still contacted only once.
const pendingGetRequests = new Map()
const getDeduped = (url) => {
  const pending = pendingGetRequests.get(url)
  if (pending) return pending
  const request = api.getDeduped ? api.getDeduped(url) : api.get(url)
  pendingGetRequests.set(url, request)
  const clearPending = () => {
    if (pendingGetRequests.get(url) === request) pendingGetRequests.delete(url)
  }
  request.then(clearPending, clearPending)
  return request
}

const hasKanji = (value) => KANJI_CHARACTER.test(String(value || '').normalize('NFKC'))

export default function LearnSetup() {
  const { deckId } = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const initialDeck = location.state?.deck || null
  const returnTo = location.state?.returnTo || null
  const readOnly = location.state?.readOnly === true
  const [deck, setDeck] = useState(initialDeck)
  const [progress, setProgress] = useState({})
  const [activeSession, setActiveSession] = useState(null)
  const [loading, setLoading] = useState(true)
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const [scope, setScope] = useState('not_known')
  const [direction, setDirection] = useState('front_to_back')
  const [questionMode, setQuestionMode] = useState('mixed')
  const [limit, setLimit] = useState(20)

  useEffect(() => {
    let active = true
    const deckRequest = initialDeck ? Promise.resolve({ data: initialDeck }) : getDeduped(`decks/${deckId}/`)
    Promise.all([deckRequest, getDeduped(`decks/${deckId}/progress/`), getDeduped(`decks/${deckId}/learn-sessions/`)])
      .then(([deckResponse, progressResponse, sessionResponse]) => {
        if (!active) return
        setDeck(deckResponse.data)
        setProgress(progressResponse.data?.cards || {})
        setActiveSession(sessionResponse.data?.id ? sessionResponse.data : null)
      })
      .catch(() => active && setError('Không thể tải thiết lập phiên học.'))
      .finally(() => active && setLoading(false))
    return () => { active = false }
  }, [deckId, initialDeck])

  const counts = useMemo(() => {
    const cards = deck?.cards || []
    const known = cards.filter((card) => progress[card.id] === 'known').length
    return { all: cards.length, known, not_known: cards.length - known }
  }, [deck, progress])
  const selectedCount = counts[scope] || 0
  const hasKanjiInSelectedScope = useMemo(() => {
    const cards = deck?.cards || []
    return cards.some((card) => {
      const status = progress[card.id]
      const included = scope === 'all'
        || (scope === 'known' && status === 'known')
        || (scope === 'not_known' && status !== 'known')
      return included && hasKanji(card.front_content)
    })
  }, [deck, progress, scope])

  useEffect(() => {
    if (!hasKanjiInSelectedScope && KANJI_QUESTION_TYPES.has(questionMode)) {
      setQuestionMode('mixed')
    }
  }, [hasKanjiInSelectedScope, questionMode])

  const questionTypes = questionMode === 'mixed'
    ? [
        'multiple_choice',
        ...(hasKanjiInSelectedScope
          ? ['reading_multiple_choice', 'reading_to_kanji', 'reading']
          : []),
        'written',
      ]
    : [questionMode]
  const openSession = (session, question = null, questionPrefetched = false) =>
    navigate(`/decks/${deckId}/learn/session/${session.id}`, {
      state: { deck, session, question, questionPrefetched, returnTo, readOnly },
    })

  const startSession = async () => {
    if (!selectedCount || submitting) return
    setSubmitting(true)
    setError('')
    try {
      const response = await api.post(`decks/${deckId}/learn-sessions/`, { scope, direction, question_types: questionTypes, limit })
      // Build the first question before opening the study screen so the learner
      // sees one clear loading state while all prepared data is loaded.
      const questionResponse = await api.get(`learn-sessions/${response.data.id}/question/`)
      openSession(response.data, questionResponse.data?.session_complete ? null : questionResponse.data, true)
    } catch (requestError) {
      setError(requestError.response?.data?.detail || requestError.response?.data?.error || 'Không thể tạo phiên học. Vui lòng thử lại.')
    } finally {
      setSubmitting(false)
    }
  }

  const restart = async () => {
    if (!(await mobileConfirm('Bắt đầu lại và xóa phiên học đang dở?'))) return
    setError('')
    try {
      await api.delete(`learn-sessions/${activeSession.id}/`)
      setActiveSession(null)
    } catch {
      setError('Không thể bắt đầu lại phiên học.')
    }
  }

  if (loading) return <div className="mx-auto max-w-4xl px-4 py-16 text-center text-slate-600">Đang tải thiết lập…</div>

  const groups = [
    { legend: 'Phần thẻ', name: 'scope', value: scope, set: setScope, options: [['not_known', `Chưa thuộc · ${counts.not_known}`], ['known', `Đã thuộc · ${counts.known}`], ['all', `Tất cả · ${counts.all}`]] },
    { legend: 'Hướng câu hỏi', name: 'direction', value: direction, set: setDirection, options: [['front_to_back', 'Mặt trước → Mặt sau'], ['back_to_front', 'Mặt sau → Mặt trước'], ['mixed', 'Trộn hai hướng']] },
    { legend: 'Loại câu hỏi', name: 'question-mode', value: questionMode, set: setQuestionMode, options: [['mixed', hasKanjiInSelectedScope ? 'Trắc nghiệm, nghĩa và Hiragana' : 'Trắc nghiệm và nghĩa'], ['multiple_choice', 'Chỉ trắc nghiệm'], ['written', 'Chỉ nhập nghĩa'], ...(hasKanjiInSelectedScope ? [['reading', 'Kanji → Hiragana (nhập)'], ['reading_multiple_choice', 'Kanji → Hiragana (trắc nghiệm)'], ['reading_to_kanji', 'Hiragana → Kanji (trắc nghiệm)']] : [])] },
  ]

  return (
    <main className="min-h-screen bg-slate-50 px-4 py-6 sm:py-10">
      <div className="mx-auto max-w-4xl">
        <button
          type="button"
          onClick={() => navigate('/study', { state: { deck, returnTo, readOnly } })}
          className="mb-6 flex min-h-11 items-center gap-2 rounded-lg px-2 font-semibold text-slate-600 hover:text-blue-700 focus:outline-none focus:ring-2 focus:ring-blue-500"
        >
          <FaArrowLeft aria-hidden="true" /> Quay lại bộ thẻ
        </button>
        <header className="learn-setup-hero mb-7 rounded-2xl bg-gradient-to-br from-blue-700 to-indigo-700 p-6 text-white shadow-lg sm:p-8">
          <div className="learn-setup-hero-content flex items-start gap-4"><span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-white/15"><FaBookOpen aria-hidden="true" /></span><div className="learn-setup-hero-copy min-w-0"><p className="learn-setup-deck-title text-sm font-semibold text-blue-100">{deck?.title}</p><h1 className="learn-setup-title mt-1 text-2xl font-extrabold sm:text-3xl">Thiết lập phiên Học</h1><p className="learn-setup-description mt-2 text-sm text-blue-100">Chọn cách luyện tập phù hợp với mục tiêu hôm nay.</p></div></div>
        </header>
        {error && <div role="alert" className="mb-5 rounded-xl border border-red-200 bg-red-50 p-4 text-red-800">{error}</div>}
        {activeSession ? (
          <section className="rounded-2xl border border-blue-200 bg-white p-6 shadow-sm">
            <div className="flex gap-3"><FaCheckCircle className="mt-1 text-xl text-blue-600" aria-hidden="true" /><div><h2 className="text-xl font-bold text-slate-900">Bạn có một phiên đang học</h2><p className="mt-1 text-slate-600">Tiếp tục đúng vị trí đã dừng hoặc bắt đầu lại với thiết lập mới.</p></div></div>
            <div className="mt-6 flex flex-col gap-3 sm:flex-row"><button type="button" onClick={() => openSession(activeSession)} className="min-h-12 rounded-xl bg-blue-600 px-5 font-bold text-white hover:bg-blue-700">Tiếp tục phiên cũ</button><button type="button" onClick={restart} className="min-h-12 rounded-xl border border-slate-300 px-5 font-bold text-slate-700 hover:bg-slate-50">Bắt đầu lại</button></div>
          </section>
        ) : (
          <section className="space-y-6 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm sm:p-7">
            <div className="border-b border-slate-100 pb-5"><h2 className="font-bold text-slate-900">Tùy chỉnh phiên</h2><p className="text-sm text-slate-500">{selectedCount} thẻ phù hợp</p></div>
            {groups.map((group) => <fieldset key={group.name}><legend className="mb-3 font-bold text-slate-900">{group.legend}</legend><div className="grid gap-3 sm:grid-cols-3">{group.options.map(([value, label]) => <label key={value} className={optionClass(group.value === value)}><input type="radio" name={group.name} value={value} checked={group.value === value} onChange={(event) => group.set(event.target.value)} /><span className="font-semibold">{label}</span></label>)}</div></fieldset>)}
            {selectedCount === 0 && <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-amber-900">Không có thẻ phù hợp. Hãy chọn một phần thẻ khác.</div>}
            <fieldset><legend className="mb-3 font-bold text-slate-900">Số lượng</legend><div className="grid grid-cols-3 gap-3">{[[10, '10 thẻ'], [20, '20 thẻ'], ['all', 'Toàn bộ']].map(([value, label]) => <label key={value} className={optionClass(limit === value)}><input type="radio" name="limit" value={value} checked={limit === value} onChange={() => setLimit(value)} /><span className="font-semibold">{label}</span></label>)}</div></fieldset>
            {submitting && <p className="flex items-center justify-center gap-2 text-center text-sm font-semibold text-blue-700" role="status" aria-live="polite"><span className="h-4 w-4 animate-spin rounded-full border-2 border-blue-200 border-t-blue-700" aria-hidden="true" />Đang tạo bài học…</p>}
            <button type="button" disabled={!selectedCount || submitting} onClick={startSession} className="min-h-12 w-full rounded-xl bg-blue-600 px-5 font-bold text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-50">{submitting ? 'Đang tạo bài học…' : 'Bắt đầu học'}</button>
          </section>
        )}
      </div>
    </main>
  )
}

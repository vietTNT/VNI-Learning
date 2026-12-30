import React, { useEffect, useMemo, useState } from 'react'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import api from '../lib/api'

const typeLabel = { multiple_choice: 'Trắc nghiệm', true_false: 'Đúng / Sai', written: 'Nhập đáp án' }

export default function TestResults() {
  const { deckId, sessionId } = useParams()
  const location = useLocation()
  const navigate = useNavigate()
  const deck = location.state?.deck || null
  const returnTo = location.state?.returnTo || null
  const readOnly = location.state?.readOnly === true
  const [result, setResult] = useState(null)
  const [filter, setFilter] = useState('all')
  const [error, setError] = useState('')
  const [loadingAction, setLoadingAction] = useState(false)

  useEffect(() => {
    api.get(`test-sessions/${sessionId}/results/`).then(({ data }) => setResult(data)).catch(() => setError('Không thể tải kết quả kiểm tra.'))
  }, [sessionId])

  const statusOf = (question) => !question.response || question.response.is_correct === null ? 'unanswered' : question.response.is_correct ? 'correct' : 'incorrect'
  const shown = useMemo(() => result?.questions.filter((question) => filter === 'all' || statusOf(question) === filter) || [], [filter, result])

  const userAnswer = (question) => {
    if (!question.response) return 'Bỏ trống'
    if (question.question_type === 'multiple_choice') return question.choices.find((choice) => choice.id === question.response.selected_choice_id)?.text || 'Bỏ trống'
    if (question.question_type === 'true_false') return question.response.selected_boolean === null ? 'Bỏ trống' : question.response.selected_boolean ? 'Đúng' : 'Sai'
    return question.response.submitted_text || 'Bỏ trống'
  }

  const retryIncorrect = async () => {
    setLoadingAction(true); setError('')
    try {
      const { data } = await api.post(`test-sessions/${sessionId}/retry-incorrect/`, {})
      navigate(`/decks/${deckId}/test/session/${data.id}`, {
        state: { session: data, deck, returnTo, readOnly },
      })
    } catch (requestError) { setError(requestError.response?.data?.detail || 'Không thể tạo bài làm lại.'); setLoadingAction(false) }
  }

  const learnIncorrect = async () => {
    setLoadingAction(true); setError('')
    try {
      const { data } = await api.post(`test-sessions/${sessionId}/learn-incorrect/`, {})
      navigate(`/decks/${deckId}/learn/session/${data.id}`, {
        state: { session: data, deck, returnTo, readOnly },
      })
    } catch (requestError) { setError(requestError.response?.data?.detail || 'Không thể chuyển câu sai sang chế độ Học.'); setLoadingAction(false) }
  }

  if (error && !result) return <main className="mx-auto max-w-4xl p-6"><div role="alert" className="rounded-xl bg-red-50 p-4 text-red-800">{error}</div></main>
  if (!result) return <main className="p-10 text-center text-slate-600">Đang tải kết quả…</main>

  return <main className="min-h-screen bg-slate-50 px-4 py-6 sm:py-10"><div className="mx-auto max-w-5xl">
    <header className="rounded-[28px] border border-white/15 bg-gradient-to-br from-indigo-600 via-blue-600 to-cyan-500 p-4 text-white shadow-[0_14px_28px_rgba(37,99,235,0.28)] sm:rounded-3xl sm:border-0 sm:from-blue-700 sm:via-indigo-700 sm:to-indigo-800 sm:p-8 sm:shadow-lg">
      <div className="flex items-center gap-2 whitespace-nowrap sm:block">
        <p className="min-w-0 truncate text-sm font-semibold tracking-tight text-blue-50 sm:block sm:text-blue-100">{result.deck_title}</p>
        <span className="text-blue-100/80 sm:hidden" aria-hidden="true">·</span>
        <h1 className="ml-auto shrink-0 text-sm font-extrabold tracking-tight sm:ml-0 sm:mt-1 sm:block sm:text-3xl">Kết quả kiểm tra</h1>
      </div>
      <div className="mt-4 flex items-center justify-between gap-3 whitespace-nowrap sm:mt-6 sm:items-end sm:justify-start sm:gap-5">
        <div className="rounded-2xl bg-white/15 px-3 py-2 text-4xl font-black leading-none tracking-tight shadow-inner shadow-white/10 sm:rounded-none sm:bg-transparent sm:p-0 sm:text-6xl sm:shadow-none">{Math.round(result.score)}%</div>
        <div className="min-w-0 truncate text-right text-sm font-bold tracking-tight text-white sm:pb-1 sm:text-left sm:whitespace-normal"><p className="hidden sm:block sm:text-xl">{result.correct_count}/{result.actual_question_count} câu đúng</p><p className="hidden sm:mt-1 sm:block sm:font-normal sm:text-blue-100">Sai: {result.incorrect_count} · Bỏ trống: {result.unanswered_count}</p><span className="sm:hidden">{result.correct_count}/{result.actual_question_count} đúng · {result.incorrect_count} sai · {result.unanswered_count} trống</span></div>
      </div>
    </header>
    {error && <div role="alert" className="mt-5 rounded-xl bg-red-50 p-4 text-red-800">{error}</div>}
    <section className="mt-6 grid gap-3 sm:grid-cols-3">{Object.entries(result.by_type || {}).map(([type, stats]) => <div key={type} className="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm"><p className="font-bold text-slate-900">{typeLabel[type]}</p><p className="mt-2 text-sm text-slate-600">Đúng {stats.correct}/{stats.total} · Sai {stats.incorrect} · Trống {stats.unanswered}</p></div>)}</section>
    <div className="mt-6 flex flex-col gap-3 sm:flex-row">
      {result.incorrect_count > 0 && <button type="button" onClick={retryIncorrect} disabled={loadingAction} className="min-h-12 rounded-xl bg-blue-600 px-5 font-bold text-white">Làm lại câu sai</button>}
      <button type="button" onClick={() => navigate(`/decks/${deckId}/test`, { state: { deck, returnTo, readOnly } })} className="min-h-12 rounded-xl border border-slate-300 bg-white px-5 font-bold">Kiểm tra lại tất cả</button>
      {result.incorrect_count > 0 && <button type="button" onClick={learnIncorrect} disabled={loadingAction} className="min-h-12 rounded-xl border border-slate-300 bg-white px-5 font-bold">Học lại câu sai</button>}
      <button type="button" onClick={() => navigate('/study', { state: { deck, returnTo, readOnly } })} className="min-h-12 rounded-xl border border-slate-300 bg-white px-5 font-bold">Quay lại Deck</button>
    </div>
    <section className="mt-7"><div className="mb-4 flex flex-wrap gap-2" role="group" aria-label="Lọc kết quả">{[['all', 'Tất cả'], ['correct', 'Đúng'], ['incorrect', 'Sai'], ['unanswered', 'Bỏ trống']].map(([value, label]) => <button type="button" key={value} aria-pressed={filter === value} onClick={() => setFilter(value)} className={`min-h-11 rounded-xl px-4 font-bold ${filter === value ? 'bg-slate-900 text-white' : 'border border-slate-300 bg-white text-slate-700'}`}>{label}</button>)}</div>
      <div className="space-y-4">{shown.map((question) => { const status = statusOf(question); return <article key={question.id} className={`rounded-2xl border bg-white p-5 shadow-sm sm:p-6 ${status === 'correct' ? 'border-emerald-200' : status === 'incorrect' ? 'border-red-200' : 'border-amber-200'}`}><div className="flex flex-wrap items-center justify-between gap-2"><p className="text-xs font-bold uppercase tracking-wider text-slate-500">Câu {question.position + 1} · {typeLabel[question.question_type]}</p><span className="font-bold">{status === 'correct' ? '✓ Đúng' : status === 'incorrect' ? '✕ Sai' : '○ Bỏ trống'}</span></div><h2 className="mt-4 break-words text-2xl font-extrabold text-slate-900">{question.prompt_snapshot}</h2>{question.presented_answer_snapshot && <p className="mt-2 break-words text-lg font-semibold text-slate-700">{question.presented_answer_snapshot}</p>}<div className="mt-5 grid gap-3 sm:grid-cols-2"><div className="rounded-xl bg-slate-50 p-4"><p className="text-xs font-bold uppercase text-slate-500">Câu trả lời của bạn</p><p className="mt-1 break-words font-semibold">{userAnswer(question)}</p></div><div className="rounded-xl bg-emerald-50 p-4"><p className="text-xs font-bold uppercase text-emerald-700">Đáp án đúng</p><p className="mt-1 break-words font-semibold text-emerald-950">Đáp án đúng: {question.correct_answer_snapshot}</p></div></div></article> })}</div>
    </section>
  </div></main>
}

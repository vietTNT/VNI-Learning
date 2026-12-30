import React, { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import api from '../lib/api'

const cards = [
  ['total_users', 'Tổng người dùng'], ['active_users', 'Đang hoạt động'],
  ['suspended_users', 'Bị khóa'], ['verified_users', 'Gmail đã xác minh'],
  ['total_decks', 'Tổng Deck'], ['total_cards', 'Tổng Card'],
  ['completed_learn_sessions', 'Phiên học hoàn thành'], ['submitted_test_sessions', 'Bài kiểm tra đã nộp'],
  ['average_test_score', 'Điểm kiểm tra trung bình'],
  ['password_accounts', 'Tài khoản mật khẩu'], ['google_only_accounts', 'Chỉ Google'],
  ['password_google_accounts', 'Mật khẩu + Google'], ['new_users_7_days', 'Người dùng mới 7 ngày'],
  ['new_users_30_days', 'Người dùng mới 30 ngày'],
]

export default function AdminDashboard() {
  const [data, setData] = useState(null); const [error, setError] = useState('')
  const load = useCallback(() => { api.get('admin-console/dashboard/').then((r) => { setData(r.data); setError('') }).catch(() => setError('Không thể tải tổng quan quản trị.')) }, [])
  useEffect(() => { load() }, [load])
  if (error) return <main className="p-4 sm:p-6"><div role="alert" className="rounded-xl bg-red-50 p-5 text-red-800">{error}<button onClick={load} className="ml-3 font-bold underline">Thử lại</button></div></main>
  if (!data) return <main className="p-6" aria-busy="true">Đang tải số liệu...</main>
  return <main className="space-y-8 p-4 sm:p-6"><div><h2 className="text-2xl font-extrabold text-slate-950">Tổng quan hệ thống</h2><p className="mt-1 text-slate-600">Số liệu được tổng hợp trực tiếp từ hệ thống.</p></div>
    <section className="grid grid-cols-2 gap-3 xl:grid-cols-3">{cards.map(([key, label]) => <article key={key} className="rounded-xl border bg-white p-4 shadow-sm"><p className="text-sm text-slate-600">{label}</p><strong className="mt-2 block text-2xl text-slate-950">{key === 'average_test_score' ? `${Number(data[key] || 0).toFixed(1)}%` : (data[key] ?? 0)}</strong></article>)}</section>
    <div className="grid gap-6 xl:grid-cols-2"><section className="rounded-xl border bg-white p-5"><div className="mb-4 flex justify-between"><h3 className="font-bold">Người dùng mới</h3><Link to="/admin-console/users" className="text-blue-700">Xem tất cả</Link></div>{data.recent_users?.length ? <ul className="divide-y">{data.recent_users.map((user) => <li key={user.id} className="py-3"><Link to={`/admin-console/users/${user.id}`} className="font-semibold text-slate-900">{user.display_name || user.email}</Link><p className="text-sm text-slate-600">{user.email}</p></li>)}</ul> : <p className="text-slate-600">Chưa có dữ liệu.</p>}</section>
    <section className="rounded-xl border bg-white p-5"><h3 className="mb-4 font-bold">Hoạt động gần đây</h3>{data.recent_audit?.length ? <ul className="divide-y">{data.recent_audit.map((log) => <li key={log.id} className="py-3 text-sm"><strong>{log.action}</strong><p className="text-slate-600">{log.actor_email}</p></li>)}</ul> : <p className="text-slate-600">Chưa có hoạt động quản trị.</p>}</section></div>
  </main>
}

import React, { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import api from '../lib/api'

const formatDate = (value) => value ? new Date(value).toLocaleString('vi-VN') : 'Chưa có'

const authLabel = (methods = []) => methods.length === 2 ? 'Password + Google' : methods[0] === 'google' ? 'Google' : 'Password'

export default function AdminUsers() {
  const [search, setSearch] = useState(''); const [debounced, setDebounced] = useState('')
  const [filters, setFilters] = useState({ status: '', auth: '', role: '', verified: '', ordering: '-date_joined' })
  const [page, setPage] = useState(1); const [data, setData] = useState(null); const [error, setError] = useState('')
  const [reload, setReload] = useState(0)
  useEffect(() => { const timer = window.setTimeout(() => { setDebounced(search.trim()); setPage(1) }, 350); return () => window.clearTimeout(timer) }, [search])
  useEffect(() => {
    let active = true
    const params = new URLSearchParams({ page: String(page), ordering: filters.ordering })
    if (debounced) params.set('search', debounced)
    for (const key of ['status', 'auth', 'role', 'verified']) if (filters[key]) params.set(key, filters[key])
    api.get(`admin-console/users/?${params}`).then((r) => { if (active) { setData(r.data); setError('') } }).catch(() => { if (active) setError('Không thể tải danh sách người dùng.') })
    return () => { active = false }
  }, [debounced, filters, page, reload])
  const update = (key, value) => { setFilters((current) => ({ ...current, [key]: value })); setPage(1) }
  return <main className="space-y-5 p-4 sm:p-6"><div><h2 className="text-2xl font-extrabold">Người dùng</h2><p className="text-slate-600">Tìm kiếm, lọc và quản lý tài khoản.</p></div>
    <section className="grid gap-3 rounded-xl border bg-white p-4 sm:grid-cols-2 xl:grid-cols-4" aria-label="Bộ lọc người dùng"><label className="xl:col-span-2"><span className="mb-1 block text-sm font-semibold">Tìm người dùng</span><input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Gmail, tên hoặc ID" className="min-h-11 w-full rounded-lg border px-3" /></label>
      <label><span className="mb-1 block text-sm font-semibold">Trạng thái</span><select value={filters.status} onChange={(e) => update('status', e.target.value)} className="min-h-11 w-full rounded-lg border px-2"><option value="">Tất cả</option><option value="active">Active</option><option value="suspended">Suspended</option><option value="deactivated">Deactivated</option></select></label>
      <label><span className="mb-1 block text-sm font-semibold">Đăng nhập</span><select value={filters.auth} onChange={(e) => update('auth', e.target.value)} className="min-h-11 w-full rounded-lg border px-2"><option value="">Tất cả</option><option value="password">Password</option><option value="google_only">Google-only</option></select></label>
      <label><span className="mb-1 block text-sm font-semibold">Vai trò</span><select value={filters.role} onChange={(e) => update('role', e.target.value)} className="min-h-11 w-full rounded-lg border px-2"><option value="">Tất cả</option><option value="staff">Staff</option><option value="superuser">Superuser</option></select></label>
      <label><span className="mb-1 block text-sm font-semibold">Gmail</span><select value={filters.verified} onChange={(e) => update('verified', e.target.value)} className="min-h-11 w-full rounded-lg border px-2"><option value="">Tất cả</option><option value="true">Đã xác minh</option><option value="false">Chưa xác minh</option></select></label>
      <label><span className="mb-1 block text-sm font-semibold">Sắp xếp</span><select value={filters.ordering} onChange={(e) => update('ordering', e.target.value)} className="min-h-11 w-full rounded-lg border px-2"><option value="-date_joined">Mới nhất</option><option value="date_joined">Cũ nhất</option><option value="-last_login">Lần đăng nhập</option><option value="-deck_count">Số Deck</option><option value="-card_count">Số Card</option></select></label></section>
    {error ? <div role="alert" className="rounded-xl bg-red-50 p-5 text-red-800">{error}<button onClick={() => setReload((value) => value + 1)} className="ml-3 font-bold underline">Thử lại</button></div> : !data ? <div className="rounded-xl border bg-white p-8" aria-busy="true">Đang tải danh sách...</div> : !data.results.length ? <div className="rounded-xl border bg-white p-8 text-center text-slate-600">Không có người dùng phù hợp.</div> : <section className="overflow-x-auto rounded-xl border bg-white"><table className="min-w-[1250px] w-full text-left text-sm"><thead className="bg-slate-50 text-slate-700"><tr><th className="p-3">Người dùng</th><th className="p-3">Đăng nhập</th><th className="p-3">Xác minh</th><th className="p-3">Trạng thái</th><th className="p-3">Vai trò</th><th className="p-3">Ngày tham gia</th><th className="p-3">Đăng nhập gần nhất</th><th className="p-3">Deck/Card</th><th className="p-3">Thao tác</th></tr></thead><tbody className="divide-y">{data.results.map((user) => <tr key={user.id}><td className="p-3"><div className="flex items-center gap-3">{user.avatar_url ? <img src={user.avatar_url} alt="" className="h-10 w-10 rounded-full object-cover" /> : <span className="flex h-10 w-10 items-center justify-center rounded-full bg-blue-100 font-bold text-blue-800">{(user.display_name || user.email).slice(0, 1).toUpperCase()}</span>}<div className="min-w-0"><strong>{user.display_name || 'Chưa đặt tên'}</strong><p className="max-w-56 truncate text-slate-600">{user.email} · ID {user.id}</p></div></div></td><td className="p-3">{authLabel(user.auth_methods)}</td><td className="p-3">{user.email_verified ? '✓ Đã xác minh' : 'Chưa xác minh'}</td><td className="p-3"><span className="rounded-full bg-slate-100 px-2 py-1 font-semibold">{user.status}</span></td><td className="p-3">{user.is_superuser ? 'Superuser' : user.is_staff ? 'Staff' : 'User'}</td><td className="p-3">{formatDate(user.date_joined)}</td><td className="p-3">{formatDate(user.last_login)}</td><td className="p-3">{user.deck_count} / {user.card_count}</td><td className="p-3"><Link to={`/admin-console/users/${user.id}`} className="font-bold text-blue-700">Chi tiết</Link></td></tr>)}</tbody></table></section>}
    {data && <nav className="flex items-center justify-between" aria-label="Phân trang"><button disabled={!data.previous} onClick={() => setPage((p) => Math.max(1, p - 1))} className="min-h-11 rounded-lg border bg-white px-4 disabled:opacity-40">Trang trước</button><span>Trang {page} · {data.count} user</span><button disabled={!data.next} onClick={() => setPage((p) => p + 1)} className="min-h-11 rounded-lg border bg-white px-4 disabled:opacity-40">Trang sau</button></nav>}
  </main>
}

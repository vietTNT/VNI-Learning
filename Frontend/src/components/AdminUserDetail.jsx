import React, { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useOutletContext, useParams } from 'react-router-dom'
import api from '../lib/api'

function ActionDialog({ action, busy, onClose, onConfirm }) {
  const [reason, setReason] = useState(''); const [note, setNote] = useState(''); const [otp, setOtp] = useState('')
  const reasonRef = useRef(null)
  useEffect(() => { reasonRef.current?.focus() }, [])
  const keyDown = (event) => {
    if (event.key === 'Escape' && !busy) onClose()
    if (event.key === 'Tab') {
      const nodes = event.currentTarget.querySelectorAll('input,textarea,button:not(:disabled)')
      if (!nodes.length) return
      const first = nodes[0]; const last = nodes[nodes.length - 1]
      if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus() }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
    }
  }
  return <div className="fixed inset-0 z-[100] flex items-center justify-center bg-slate-950/60 p-4"><section role="dialog" aria-modal="true" aria-labelledby="admin-dialog-title" onKeyDown={keyDown} className="max-h-[90vh] w-full max-w-lg overflow-y-auto rounded-2xl bg-white p-6 shadow-xl"><h2 id="admin-dialog-title" className="text-xl font-extrabold">{action.label}</h2><p className="mt-2 text-sm text-slate-600">Thao tác sẽ được ghi vào nhật ký quản trị.</p>
    <label className="mt-5 block"><span className="mb-1 block font-semibold">Lý do</span><input ref={reasonRef} value={reason} onChange={(e) => setReason(e.target.value)} className="min-h-11 w-full rounded-lg border px-3" /></label><label className="mt-4 block"><span className="mb-1 block font-semibold">Ghi chú nội bộ</span><textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3} className="w-full rounded-lg border px-3 py-2" /></label>
    {action.awaitingOtp && <label className="mt-4 block"><span className="mb-1 block font-semibold">Mã OTP quản trị</span><input inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={otp} onChange={(e) => setOtp(e.target.value.replace(/\D/g, ''))} className="min-h-11 w-full rounded-lg border px-3" /></label>}
    <div className="mt-6 flex justify-end gap-3"><button type="button" onClick={onClose} disabled={busy} className="min-h-11 rounded-lg border px-4">Hủy</button><button type="button" onClick={() => onConfirm({ reason_code: reason, note, otp })} disabled={busy || !reason.trim() || (action.awaitingOtp && otp.length !== 6)} className={`min-h-11 rounded-lg px-5 font-bold text-white ${action.danger ? 'bg-red-600' : 'bg-blue-600'}`}>{busy ? 'Đang xử lý...' : action.awaitingOtp ? 'Xác minh OTP' : 'Xác nhận'}</button></div></section></div>
}

const metricLabels = { deck_count: 'Deck', card_count: 'Card', known_card_count: 'Đã thuộc', unknown_card_count: 'Chưa thuộc', completed_learn_sessions: 'Phiên học', submitted_tests: 'Bài kiểm tra', average_test_score: 'Điểm trung bình', public_decks: 'Deck công khai' }
const formatDate = (value) => value ? new Date(value).toLocaleString('vi-VN') : 'Chưa có'

export default function AdminUserDetail({ account: accountProp }) {
  const outlet = useOutletContext() || {}
  const account = accountProp || outlet.account
  const { userId } = useParams(); const [data, setData] = useState(null); const [tab, setTab] = useState('overview')
  const [error, setError] = useState(''); const [action, setAction] = useState(null); const [busy, setBusy] = useState(false); const [message, setMessage] = useState('')
  const load = useCallback(() => api.get(`admin-console/users/${userId}/`).then((r) => { setData(r.data); setError('') }).catch(() => setError('Không thể tải chi tiết người dùng.')), [userId])
  useEffect(() => { load() }, [load])
  const open = (kind, label, endpoint, options = {}) => setAction({ kind, label, endpoint, danger: options.danger, sensitive: options.sensitive, sensitiveAction: options.sensitiveAction, awaitingOtp: false })
  const finish = async (payload) => {
    if (busy) return; setBusy(true); setMessage('')
    try {
      if (action.sensitive && !action.awaitingOtp) {
        const response = await api.post('admin-console/sensitive-action/request-otp/', { action: action.sensitiveAction, target_user_id: Number(userId) })
        setAction({ ...action, awaitingOtp: true, challengeId: response.data.challenge_id, pendingPayload: payload }); return
      }
      let finalPayload = payload
      if (action.awaitingOtp) {
        const verified = await api.post('admin-console/sensitive-action/verify-otp/', { challenge_id: action.challengeId, otp: payload.otp })
        finalPayload = { ...action.pendingPayload, action_token: verified.data.action_token }
      }
      if (action.kind === 'deleteCredential') await api.delete(action.endpoint, { data: finalPayload })
      else await api.post(action.endpoint, finalPayload)
      setAction(null); setMessage('Thao tác đã hoàn tất.'); await load()
    } catch (requestError) { setMessage(requestError?.response?.data?.error || 'Không thể hoàn tất thao tác.') } finally { setBusy(false) }
  }
  if (error) return <main className="p-6"><div role="alert" className="rounded-xl bg-red-50 p-5 text-red-800">{error}</div></main>
  if (!data) return <main className="p-6" aria-busy="true">Đang tải chi tiết...</main>
  const user = data.user; const googleOnly = data.security.has_google_auth && !data.security.has_password_auth
  const tabs = [['overview', 'Tổng quan'], ['learning', 'Học tập'], ['security', 'Bảo mật'], ['activity', 'Hoạt động']]
  return <main className="space-y-5 p-4 sm:p-6"><Link to="/admin-console/users" className="font-semibold text-blue-700">← Danh sách người dùng</Link><header className="rounded-xl border bg-white p-5"><h2 className="text-2xl font-extrabold">{user.display_name || user.email}</h2><p className="mt-1 break-all text-slate-600">{user.email} · ID {user.id}</p><div className="mt-3 flex flex-wrap gap-2"><span className="rounded-full bg-slate-100 px-3 py-1 font-semibold">{user.status}</span>{user.auth_methods.map((method) => <span key={method} className="rounded-full bg-blue-50 px-3 py-1 text-blue-800">{method}</span>)}</div></header>
    <nav className="flex gap-2 overflow-x-auto rounded-xl border bg-white p-2" aria-label="Chi tiết người dùng">{tabs.map(([key, label]) => <button key={key} onClick={() => setTab(key)} className={`min-h-11 whitespace-nowrap rounded-lg px-4 font-semibold ${tab === key ? 'bg-slate-900 text-white' : 'text-slate-700'}`}>{label}</button>)}</nav>
    {tab === 'overview' && <section className="grid gap-4 rounded-xl border bg-white p-5 sm:grid-cols-2"><p><strong>Gmail:</strong> {user.email}</p><p><strong>Trạng thái:</strong> {user.status}</p><p><strong>Xác minh:</strong> {user.email_verified ? 'Đã xác minh' : 'Chưa xác minh'}</p><p><strong>Vai trò:</strong> {user.is_superuser ? 'Superuser' : user.is_staff ? 'Staff' : 'User'}</p><p><strong>Ngày tham gia:</strong> {formatDate(user.date_joined)}</p><p><strong>Đăng nhập gần nhất:</strong> {formatDate(user.last_login)}</p></section>}
    {tab === 'learning' && <section className="grid grid-cols-2 gap-3 lg:grid-cols-4">{Object.entries(metricLabels).map(([key, label]) => <article key={key} className="rounded-xl border bg-white p-4"><p className="text-sm text-slate-600">{label}</p><strong className="mt-1 block text-xl">{key === 'average_test_score' ? `${Number(data.learning[key] || 0).toFixed(1)}%` : data.learning[key]}</strong></article>)}</section>}
    {tab === 'security' && <section className="space-y-4 rounded-xl border bg-white p-5"><div className="grid gap-3 sm:grid-cols-2"><p><strong>Password auth:</strong> {data.security.has_password_auth ? 'Có' : 'Không'}</p><p><strong>Google linked:</strong> {data.security.has_google_auth ? 'Có' : 'Không'}</p><p><strong>Phiên/token:</strong> {data.security.outstanding_sessions}</p><p><strong>Đổi mật khẩu:</strong> {data.security.password_changed_at ? new Date(data.security.password_changed_at).toLocaleString('vi-VN') : 'Chưa có'}</p></div>{googleOnly && <p className="rounded-lg bg-blue-50 p-4 text-blue-900">Tài khoản này chỉ sử dụng Google.</p>}</section>}
    {tab === 'activity' && <section className="rounded-xl border bg-white p-5">{data.audit_logs.length ? <ul className="divide-y">{data.audit_logs.map((log) => <li key={log.id} className="py-3"><strong>{log.action}</strong><p className="text-sm text-slate-600">{log.actor_email} · {log.reason_code}</p></li>)}</ul> : <p className="text-slate-600">Chưa có hoạt động quản trị.</p>}</section>}
    <section className="rounded-xl border border-amber-200 bg-amber-50 p-5"><h3 className="font-bold">Thao tác quản trị</h3><div className="mt-4 flex flex-wrap gap-2">{user.status === 'active' ? <button onClick={() => open('suspend', 'Khóa tài khoản', `admin-console/users/${userId}/suspend/`, { danger: true, sensitive: user.is_staff, sensitiveAction: 'suspend_staff' })} className="min-h-11 rounded-lg bg-red-600 px-4 font-bold text-white">Khóa tài khoản</button> : <button onClick={() => open('reactivate', 'Mở khóa tài khoản', `admin-console/users/${userId}/reactivate/`)} className="min-h-11 rounded-lg bg-emerald-600 px-4 font-bold text-white">Mở khóa</button>}<button onClick={() => open('revoke', 'Đăng xuất khỏi tất cả thiết bị', `admin-console/users/${userId}/revoke-sessions/`, { danger: true, sensitive: user.is_staff, sensitiveAction: 'revoke_staff_sessions' })} className="min-h-11 rounded-lg border px-4">Thu hồi phiên</button><button disabled={googleOnly} onClick={() => open('reset', 'Gửi hướng dẫn đặt lại mật khẩu', `admin-console/users/${userId}/trigger-password-reset/`)} className="min-h-11 rounded-lg border px-4 disabled:opacity-40">Gửi reset mật khẩu</button>{!user.email_verified && <button onClick={() => open('verifyEmail', 'Gửi lại email xác minh', `admin-console/users/${userId}/resend-verification/`)} className="min-h-11 rounded-lg border px-4">Gửi email xác minh</button>}{account?.is_superuser && !user.is_superuser && <button onClick={() => open(user.is_staff ? 'revokeStaff' : 'grantStaff', user.is_staff ? 'Thu hồi quyền staff' : 'Cấp quyền staff', `admin-console/users/${userId}/${user.is_staff ? 'revoke-staff' : 'grant-staff'}/`, { sensitive: true, sensitiveAction: user.is_staff ? 'revoke_staff' : 'grant_staff' })} className="min-h-11 rounded-lg border px-4">{user.is_staff ? 'Thu hồi staff' : 'Cấp staff'}</button>}</div></section>
    {message && <p role="status" className="rounded-lg bg-white p-4">{message}</p>}{action && <ActionDialog action={action} busy={busy} onClose={() => setAction(null)} onConfirm={finish} />}
  </main>
}

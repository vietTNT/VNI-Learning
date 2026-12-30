import React, { useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import api from '../lib/api'
import PasswordChangeFlow from './PasswordChangeFlow'

const emptyStats = {
  current_streak_days: 0,
}

function getError(error) {
  const data = error?.response?.data
  if (typeof data?.error === 'string') return data.error
  if (typeof data?.detail === 'string') return data.detail
  if (data && typeof data === 'object') {
    const first = Object.values(data).flat().find((value) => typeof value === 'string')
    if (first) return first
  }
  return 'Có lỗi xảy ra. Vui lòng thử lại.'
}

export default function Account({ onAccountUpdated, onLogout }) {
  const [account, setAccount] = useState(null)
  const [stats, setStats] = useState(emptyStats)
  const [loading, setLoading] = useState(true)
  const [pageError, setPageError] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [bio, setBio] = useState('')
  const [profileStatus, setProfileStatus] = useState('')
  const [profileBusy, setProfileBusy] = useState(false)
  const securityRef = useRef(null)

  useEffect(() => {
    let active = true
    Promise.all([api.get('account/'), api.get('account/stats/')])
      .then(([accountResponse, statsResponse]) => {
        if (!active) return
        setAccount(accountResponse.data)
        setDisplayName(accountResponse.data.display_name || '')
        setBio(accountResponse.data.bio || '')
        setStats({ ...emptyStats, ...(statsResponse.data || {}) })
      })
      .catch((error) => active && setPageError(getError(error)))
      .finally(() => active && setLoading(false))
    return () => { active = false }
  }, [])

  useEffect(() => {
    if (!loading && window.location.hash === '#security') securityRef.current?.focus()
  }, [loading])

  const joinedDate = useMemo(() => {
    if (!account?.joined_at) return 'Chưa có dữ liệu'
    return new Intl.DateTimeFormat('vi-VN', { dateStyle: 'long' }).format(new Date(account.joined_at))
  }, [account?.joined_at])

  const saveProfile = async (event) => {
    event.preventDefault()
    if (profileBusy) return
    setProfileBusy(true)
    setProfileStatus('')
    try {
      const response = await api.patch('account/profile/', { display_name: displayName, bio })
      setAccount(response.data)
      onAccountUpdated?.(response.data)
      setProfileStatus('Đã lưu thông tin.')
    } catch (error) {
      setProfileStatus(getError(error))
    } finally {
      setProfileBusy(false)
    }
  }

  const uploadAvatar = async (event) => {
    const file = event.target.files?.[0]
    if (!file) return
    setProfileStatus('Đang tải avatar...')
    const form = new FormData()
    form.append('avatar', file)
    try {
      const response = await api.post('account/avatar/', form)
      setAccount(response.data)
      onAccountUpdated?.(response.data)
      setProfileStatus('Đã cập nhật avatar.')
    } catch (error) {
      setProfileStatus(getError(error))
    } finally {
      event.target.value = ''
    }
  }

  if (loading) return <main className="mx-auto max-w-6xl px-4 py-10" aria-busy="true"><p className="text-slate-700">Đang tải tài khoản...</p></main>
  if (pageError || !account) return <main className="mx-auto max-w-6xl px-4 py-10"><div role="alert" className="rounded-xl bg-red-50 p-5 font-medium text-red-800">{pageError || 'Không thể tải tài khoản.'}</div></main>

  const name = account.display_name || account.email?.split('@')[0] || 'Tài khoản'
  const initial = name.charAt(0).toUpperCase()
  const streakDays = Math.max(0, Number(stats.current_streak_days) || 0)

  return (
    <main className="account-page mx-auto max-w-6xl space-y-6 px-4 py-5 sm:space-y-8 sm:py-10">
      <header className="account-profile-header flex flex-col gap-4 rounded-2xl border border-blue-100 bg-blue-50 p-4 sm:flex-row sm:items-center sm:p-6">
        {account.avatar_url ? <img src={account.avatar_url} alt={`Avatar của ${name}`} className="h-20 w-20 rounded-full border-4 border-white object-cover shadow-sm sm:h-24 sm:w-24" /> : <div aria-hidden="true" className="flex h-20 w-20 shrink-0 items-center justify-center rounded-full border-4 border-white bg-blue-600 text-3xl font-bold text-white sm:h-24 sm:w-24 sm:text-4xl">{initial}</div>}
        <div className="min-w-0">
          <h1 className="truncate text-2xl font-extrabold text-slate-950 sm:text-3xl">{name}</h1>
          <p className="mt-1 break-all text-sm text-slate-700 sm:text-base">{account.email}</p>
          <div className="mt-3 flex flex-wrap gap-1.5 text-xs sm:gap-2 sm:text-sm">
            <span className={`rounded-full px-2.5 py-1 font-semibold ${account.email_verified ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-900'}`}>{account.email_verified ? '✓ Gmail đã xác minh' : 'Gmail chưa xác minh'}</span>
            {account.google_linked && <span className="rounded-full bg-white px-2.5 py-1 font-semibold text-slate-700">Google đã liên kết</span>}
            <span className="rounded-full bg-white px-2.5 py-1 text-slate-700">Tham gia {joinedDate}</span>
          </div>
        </div>
      </header>

      <section aria-labelledby="stats-title">
        <h2 id="stats-title" className="mb-3 text-lg font-bold text-slate-900 sm:mb-4 sm:text-xl">Thống kê học tập</h2>
        <div className="flex items-center gap-4 rounded-2xl border border-orange-200 bg-gradient-to-r from-orange-50 to-amber-50 p-4 sm:p-5">
          <span aria-hidden="true" className="flex h-12 w-12 shrink-0 items-center justify-center rounded-full bg-orange-100 text-2xl sm:h-14 sm:w-14 sm:text-3xl">🔥</span>
          <div>
            <p className="text-sm font-semibold text-orange-900">Chuỗi học tập</p>
            <p className="mt-1 text-2xl font-extrabold text-slate-950 sm:text-3xl">{streakDays} ngày liên tiếp</p>
            <p className="mt-1 text-xs text-slate-600 sm:text-sm">{streakDays > 0 ? 'Tiếp tục học hôm nay để duy trì chuỗi.' : 'Học một bài hôm nay để bắt đầu chuỗi.'}</p>
          </div>
        </div>
      </section>

      <div className="grid gap-6 lg:grid-cols-2">
        <section className="rounded-2xl border border-slate-200 bg-white p-5 sm:p-6" aria-labelledby="profile-title">
          <h2 id="profile-title" className="text-xl font-bold text-slate-900">Thông tin cá nhân</h2>
          <form onSubmit={saveProfile} className="mt-5 space-y-4">
            <div><label htmlFor="display-name" className="mb-2 block text-sm font-semibold">Tên hiển thị</label><input id="display-name" value={displayName} maxLength={100} onChange={(event) => setDisplayName(event.target.value)} className="min-h-11 w-full rounded-lg border border-slate-300 px-3 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-200" /></div>
            <div><label htmlFor="account-email" className="mb-2 block text-sm font-semibold">Gmail</label><input id="account-email" value={account.email} readOnly className="min-h-11 w-full rounded-lg border border-slate-200 bg-slate-100 px-3 text-slate-700" /></div>
            <div><label htmlFor="account-bio" className="mb-2 block text-sm font-semibold">Giới thiệu ngắn</label><textarea id="account-bio" value={bio} maxLength={300} rows={3} onChange={(event) => setBio(event.target.value)} className="w-full rounded-lg border border-slate-300 px-3 py-2 focus:border-blue-600 focus:outline-none focus:ring-2 focus:ring-blue-200" /></div>
            <div><label htmlFor="avatar-upload" className="mb-2 block text-sm font-semibold">Cập nhật avatar</label><input id="avatar-upload" type="file" accept="image/jpeg,image/png,image/webp" onChange={uploadAvatar} className="block min-h-11 w-full rounded-lg border border-slate-300 text-sm file:mr-3 file:min-h-11 file:border-0 file:bg-blue-50 file:px-4 file:font-semibold file:text-blue-700" /><p className="mt-1 text-xs text-slate-600">JPEG, PNG hoặc WEBP; tối đa 2MB.</p></div>
            {profileStatus && <p role="status" className="text-sm font-medium text-slate-700">{profileStatus}</p>}
            <button type="submit" disabled={profileBusy} className="min-h-11 rounded-lg bg-blue-600 px-5 font-semibold text-white hover:bg-blue-700 disabled:opacity-60">{profileBusy ? 'Đang lưu...' : 'Lưu thông tin'}</button>
          </form>
        </section>

        <section id="security" ref={securityRef} tabIndex="-1" className="rounded-2xl border border-slate-200 bg-white p-5 outline-none focus:ring-2 focus:ring-blue-500 sm:p-6" aria-labelledby="security-title">
          <h2 id="security-title" className="text-xl font-bold text-slate-900">Bảo mật</h2>
          <p className="mt-2 text-sm text-slate-600">Phương thức đăng nhập: {account.has_password_auth ? 'Gmail và mật khẩu' : 'Google'}</p>
          {account.has_google_auth && <span className="mt-3 inline-block rounded-full bg-blue-50 px-3 py-1 text-sm font-semibold text-blue-800">Google đã liên kết</span>}
          {account.has_password_auth ? <PasswordChangeFlow /> : <p className="mt-5 rounded-lg bg-slate-50 p-4 text-sm text-slate-700">Tài khoản này đăng nhập bằng Google và không sử dụng mật khẩu riêng trên VNI-LEARNING.</p>}
          {onLogout && <button type="button" onClick={onLogout} className="mt-5 min-h-11 rounded-lg border border-red-300 px-5 font-semibold text-red-700 hover:bg-red-50">Đăng xuất</button>}
        </section>
      </div>
      <section className="rounded-2xl border border-slate-200 bg-white p-5 sm:p-6" aria-labelledby="sources-title">
        <h2 id="sources-title" className="text-xl font-bold text-slate-900">Nguồn dữ liệu</h2>
        <p className="mt-2 text-sm leading-6 text-slate-600">Xem phiên bản, checksum và giấy phép của từ điển dùng để xác minh cách đọc tiếng Nhật.</p>
        <Link to="/sources" className="mt-4 inline-flex min-h-11 items-center rounded-lg border border-blue-300 px-4 font-semibold text-blue-700 hover:bg-blue-50">About / Sources</Link>
      </section>
    </main>
  )
}

import React, { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import api from '../lib/api'
import { clearTokens } from '../lib/authSession'

const messageFrom = (error) => error?.response?.data?.error || 'Không thể hoàn tất yêu cầu.'

export default function PasswordChangeFlow() {
  const [step, setStep] = useState('idle')
  const [otp, setOtp] = useState('')
  const [actionToken, setActionToken] = useState('')
  const [passwords, setPasswords] = useState({ new_password: '', confirm_password: '' })
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [countdown, setCountdown] = useState(0)
  const navigate = useNavigate()

  useEffect(() => {
    if (!countdown) return undefined
    const timer = window.setInterval(() => setCountdown((value) => Math.max(value - 1, 0)), 1000)
    return () => window.clearInterval(timer)
  }, [countdown])

  const requestOtp = async () => {
    if (busy || countdown) return
    setBusy(true); setMessage('')
    try {
      await api.post('account/password/change/request-otp/', {})
      setStep('otp'); setCountdown(60)
      setMessage('Mã OTP đã được gửi đến Gmail của bạn.')
    } catch (error) { setMessage(messageFrom(error)) } finally { setBusy(false) }
  }

  const verify = async (event) => {
    event.preventDefault(); if (busy) return
    setBusy(true); setMessage('')
    try {
      const response = await api.post('account/password/change/verify-otp/', { otp })
      setActionToken(response.data.action_token); setOtp(''); setStep('password')
    } catch (error) { setMessage(messageFrom(error)) } finally { setBusy(false) }
  }

  const confirm = async (event) => {
    event.preventDefault(); if (busy) return
    if (passwords.new_password !== passwords.confirm_password) { setMessage('Xác nhận mật khẩu mới không khớp.'); return }
    setBusy(true); setMessage('')
    try {
      await api.post('account/password/change/confirm/', { action_token: actionToken, ...passwords })
      setActionToken(''); setPasswords({ new_password: '', confirm_password: '' }); clearTokens(); navigate('/login')
    } catch (error) { setMessage(messageFrom(error)) } finally { setBusy(false) }
  }

  if (step === 'idle') return <button type="button" onClick={requestOtp} disabled={busy} className="mt-5 min-h-11 rounded-lg bg-slate-900 px-5 font-semibold text-white">{busy ? 'Đang gửi...' : 'Đổi mật khẩu'}</button>
  return (
    <div className="mt-5">
      <ol className="mb-4 flex gap-2 text-xs font-semibold text-slate-600" aria-label="Tiến trình đổi mật khẩu"><li>1. Gửi mã</li><li>›</li><li>2. Xác minh</li><li>›</li><li>3. Mật khẩu mới</li></ol>
      {step === 'otp' && <form onSubmit={verify} className="space-y-4"><div><label htmlFor="change-otp" className="mb-2 block text-sm font-semibold">Mã OTP</label><input id="change-otp" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={otp} onChange={(event) => setOtp(event.target.value.replace(/\D/g, ''))} className="min-h-11 w-full rounded-lg border border-slate-300 px-3" /></div><div className="flex flex-wrap gap-3"><button disabled={busy || otp.length !== 6} className="min-h-11 rounded-lg bg-blue-600 px-5 font-semibold text-white">{busy ? 'Đang xác minh...' : 'Xác minh OTP'}</button><button type="button" onClick={requestOtp} disabled={busy || countdown > 0} className="min-h-11 rounded-lg border px-4">{countdown ? `Gửi lại sau ${countdown}s` : 'Gửi lại OTP'}</button></div></form>}
      {step === 'password' && <form onSubmit={confirm} className="space-y-4"><div><label htmlFor="change-new-password" className="mb-2 block text-sm font-semibold">Mật khẩu mới</label><input id="change-new-password" type="password" autoComplete="new-password" value={passwords.new_password} onChange={(event) => setPasswords({ ...passwords, new_password: event.target.value })} className="min-h-11 w-full rounded-lg border border-slate-300 px-3" /></div><div><label htmlFor="change-confirm-password" className="mb-2 block text-sm font-semibold">Xác nhận mật khẩu mới</label><input id="change-confirm-password" type="password" autoComplete="new-password" value={passwords.confirm_password} onChange={(event) => setPasswords({ ...passwords, confirm_password: event.target.value })} className="min-h-11 w-full rounded-lg border border-slate-300 px-3" /></div><button disabled={busy} className="min-h-11 rounded-lg bg-slate-900 px-5 font-semibold text-white">{busy ? 'Đang đổi...' : 'Hoàn tất đổi mật khẩu'}</button></form>}
      {message && <p role="status" className="mt-3 text-sm font-medium text-slate-700">{message}</p>}
    </div>
  )
}

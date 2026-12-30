import React, { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import api from '../lib/api'

export default function ForgotPassword() {
  const [step, setStep] = useState('email')
  const [email, setEmail] = useState('')
  const [otp, setOtp] = useState('')
  const [actionToken, setActionToken] = useState('')
  const [passwords, setPasswords] = useState({ new_password: '', confirm_password: '' })
  const [message, setMessage] = useState('')
  const [busy, setBusy] = useState(false)
  const [countdown, setCountdown] = useState(0)
  const navigate = useNavigate()
  const fail = (error) => setMessage(error?.response?.data?.error || 'Không thể hoàn tất yêu cầu.')

  useEffect(() => {
    if (!countdown) return undefined
    const timer = window.setInterval(() => setCountdown((value) => Math.max(value - 1, 0)), 1000)
    return () => window.clearInterval(timer)
  }, [countdown])

  const request = async (event) => {
    event?.preventDefault()
    if (busy || countdown) return
    setBusy(true)
    try {
      const response = await api.post('auth/password/forgot/request-otp/', { email: email.trim().toLowerCase() })
      setMessage(response.data.message)
      setOtp('')
      setStep('otp')
      setCountdown(60)
    } catch (error) { fail(error) } finally { setBusy(false) }
  }
  const verify = async (event) => { event.preventDefault(); if (busy) return; setBusy(true); try { const response = await api.post('auth/password/forgot/verify-otp/', { email: email.trim().toLowerCase(), otp }); setActionToken(response.data.action_token); setOtp(''); setStep('password') } catch (error) { fail(error) } finally { setBusy(false) } }
  const reset = async (event) => { event.preventDefault(); if (busy) return; if (passwords.new_password !== passwords.confirm_password) { setMessage('Xác nhận mật khẩu mới không khớp.'); return } setBusy(true); try { await api.post('auth/password/forgot/reset/', { action_token: actionToken, ...passwords }); setActionToken(''); setPasswords({ new_password: '', confirm_password: '' }); navigate('/login') } catch (error) { fail(error) } finally { setBusy(false) } }

  return <main className="flex min-h-[calc(100vh-72px)] items-center justify-center px-4 py-10"><section className="w-full max-w-md rounded-2xl border bg-white p-6 shadow-sm sm:p-8"><h1 className="text-2xl font-bold text-slate-900">Quên mật khẩu</h1><p className="mt-2 text-sm text-slate-600">Chỉ áp dụng cho tài khoản đăng nhập bằng Gmail và mật khẩu.</p>
    {step === 'email' && <form onSubmit={request} className="mt-6 space-y-4"><label htmlFor="forgot-email" className="block text-sm font-semibold">Gmail</label><input id="forgot-email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} className="min-h-11 w-full rounded-lg border px-3" /><button disabled={busy} className="min-h-11 w-full rounded-lg bg-blue-600 font-semibold text-white">{busy ? 'Đang gửi...' : 'Gửi mã OTP'}</button></form>}
    {step === 'otp' && <form onSubmit={verify} className="mt-6 space-y-4"><label htmlFor="forgot-otp" className="block text-sm font-semibold">Mã OTP</label><input id="forgot-otp" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={otp} onChange={(e) => setOtp(e.target.value.replace(/\D/g, ''))} className="min-h-11 w-full rounded-lg border px-3" /><button disabled={busy || otp.length !== 6} className="min-h-11 w-full rounded-lg bg-blue-600 font-semibold text-white">Xác minh OTP</button><button type="button" onClick={request} disabled={busy || countdown > 0} className="min-h-11 w-full rounded-lg border px-4">{countdown ? `Gửi lại sau ${countdown}s` : 'Gửi lại OTP'}</button></form>}
    {step === 'password' && <form onSubmit={reset} className="mt-6 space-y-4"><label htmlFor="reset-password" className="block text-sm font-semibold">Mật khẩu mới</label><input id="reset-password" type="password" value={passwords.new_password} onChange={(e) => setPasswords({ ...passwords, new_password: e.target.value })} className="min-h-11 w-full rounded-lg border px-3" /><label htmlFor="reset-confirm" className="block text-sm font-semibold">Xác nhận mật khẩu mới</label><input id="reset-confirm" type="password" value={passwords.confirm_password} onChange={(e) => setPasswords({ ...passwords, confirm_password: e.target.value })} className="min-h-11 w-full rounded-lg border px-3" /><button disabled={busy} className="min-h-11 w-full rounded-lg bg-slate-900 font-semibold text-white">Đặt lại mật khẩu</button></form>}
    {message && <p role="status" className="mt-4 text-sm text-slate-700">{message}</p>}<Link to="/login" className="mt-5 inline-block font-semibold text-blue-700">Quay lại đăng nhập</Link></section></main>
}

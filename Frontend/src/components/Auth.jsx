import React, { useId, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { GoogleLogin } from '@react-oauth/google'
import api from '../lib/api'
import { setTokens } from '../lib/authSession'

const gmailPattern = /^[^\s@]+@gmail\.com$/i

function errorMessage(error) {
  const data = error?.response?.data
  if (typeof data?.error === 'string') return data.error
  if (typeof data?.detail === 'string') return data.detail
  if (data && typeof data === 'object') {
    const first = Object.values(data).flat().find((value) => typeof value === 'string')
    if (first) return first
  }
  return 'Không thể hoàn tất yêu cầu. Vui lòng thử lại.'
}

export default function Auth({ setIsLoggedIn, initialMode = 'login' }) {
  const [isLogin, setIsLogin] = useState(initialMode !== 'register')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [showPassword, setShowPassword] = useState(false)
  const [fieldError, setFieldError] = useState('')
  const [formError, setFormError] = useState('')
  const [loading, setLoading] = useState(false)
  const [verificationPending, setVerificationPending] = useState(false)
  const [resendMessage, setResendMessage] = useState('')
  const emailErrorId = useId()
  const passwordHelpId = useId()
  const navigate = useNavigate()
  const location = useLocation()

  const continueAfterLogin = () => {
    const requested = location.state?.from
    const pathname = requested?.pathname
    if (typeof pathname === 'string' && pathname.startsWith('/') && !pathname.startsWith('//')) {
      navigate(`${pathname}${requested.search || ''}${requested.hash || ''}`, {
        replace: true,
        state: requested.state,
      })
      return
    }
    navigate('/', { replace: true })
  }

  const switchMode = () => {
    setIsLogin((value) => !value)
    setFieldError('')
    setFormError('')
  }

  const validateEmail = () => {
    const normalized = email.trim().toLowerCase()
    if (!gmailPattern.test(normalized)) {
      setFieldError(normalized.includes('@') ? 'Ứng dụng hiện chỉ hỗ trợ địa chỉ @gmail.com.' : 'Gmail không hợp lệ.')
      return null
    }
    setFieldError('')
    return normalized
  }

  const handleSubmit = async (event) => {
    event.preventDefault()
    if (loading) return
    const normalizedEmail = validateEmail()
    if (!normalizedEmail) return
    setLoading(true)
    setFormError('')
    try {
      if (isLogin) {
        const response = await api.post('auth/login/', { email: normalizedEmail, password })
        setTokens(response.data)
        setIsLoggedIn(true)
        continueAfterLogin()
      } else {
        const response = await api.post('auth/register/', { email: normalizedEmail, password })
        if (response.data.verification_required) setVerificationPending(true)
        else {
          setIsLogin(true)
          setFormError('Tài khoản đã được tạo. Bạn có thể đăng nhập.')
        }
      }
    } catch (error) {
      setFormError(errorMessage(error))
    } finally {
      setLoading(false)
    }
  }

  const resendVerification = async () => {
    if (loading) return
    setLoading(true)
    setResendMessage('')
    try {
      const response = await api.post('auth/resend-verification/', { email: email.trim().toLowerCase() })
      setResendMessage(response.data.message)
    } catch (error) {
      setResendMessage(errorMessage(error))
    } finally {
      setLoading(false)
    }
  }

  const handleGoogleSuccess = async ({ credential }) => {
    if (!credential || loading) return
    setLoading(true)
    setFormError('')
    try {
      const response = await api.post('google-login/', { token: credential })
      setTokens(response.data)
      setIsLoggedIn(true)
      continueAfterLogin()
    } catch (error) {
      setFormError(errorMessage(error))
    } finally {
      setLoading(false)
    }
  }

  if (verificationPending) {
    return (
      <main className="flex min-h-[calc(100vh-72px)] items-center justify-center bg-slate-50 px-4 py-10">
        <section className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 text-center shadow-md sm:p-8" aria-live="polite">
          <div className="mx-auto mb-4 flex h-12 w-12 items-center justify-center rounded-full bg-blue-50 text-2xl" aria-hidden="true">✉</div>
          <h1 className="text-2xl font-bold text-slate-900">Hãy kiểm tra Gmail</h1>
          <p className="mt-3 text-slate-700">Chúng tôi đã gửi liên kết xác minh tài khoản đến Gmail của bạn.</p>
          <button type="button" disabled={loading} onClick={resendVerification} className="mt-6 min-h-11 w-full rounded-lg bg-blue-600 px-4 font-semibold text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-60">
            {loading ? 'Đang gửi...' : 'Gửi lại email xác minh'}
          </button>
          {resendMessage && <p className="mt-3 text-sm text-slate-700">{resendMessage}</p>}
        </section>
      </main>
    )
  }

  return (
    <main className="flex min-h-[calc(100vh-72px)] items-center justify-center bg-slate-50 px-4 py-10">
      <section className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-6 shadow-md sm:p-8">
        <h1 className="text-center text-2xl font-bold text-blue-600">{isLogin ? 'Đăng Nhập' : 'Đăng Ký'}</h1>
        <form onSubmit={handleSubmit} className="mt-6 space-y-4" noValidate>
          <div>
            <label htmlFor="auth-email" className="mb-2 block text-sm font-semibold text-slate-800">Gmail</label>
            <input id="auth-email" name="email" type="email" autoComplete="email" className="w-full rounded-lg border p-3" value={email} onChange={(event) => setEmail(event.target.value)} aria-invalid={Boolean(fieldError)} aria-describedby={fieldError ? emailErrorId : undefined} />
            {fieldError && <p id={emailErrorId} role="alert" className="mt-2 text-sm font-medium text-red-700">{fieldError}</p>}
          </div>
          <div>
            <label htmlFor="auth-password" className="mb-2 block text-sm font-semibold text-slate-800">Mật khẩu</label>
            <div className="relative">
              <input id="auth-password" name="password" type={showPassword ? 'text' : 'password'} autoComplete={isLogin ? 'current-password' : 'new-password'} className="w-full rounded-lg border p-3 pr-20" value={password} onChange={(event) => setPassword(event.target.value)} aria-describedby={!isLogin ? passwordHelpId : undefined} />
              <button type="button" onClick={() => setShowPassword((value) => !value)} aria-label={showPassword ? 'Ẩn mật khẩu' : 'Hiện mật khẩu'} className="absolute right-2 top-2 rounded px-2 py-1 text-sm font-semibold text-blue-700">{showPassword ? 'Ẩn' : 'Hiện'}</button>
            </div>
            {!isLogin && <p id={passwordHelpId} className="mt-2 text-xs text-slate-600">Tối thiểu 8 ký tự, không quá phổ biến và không chỉ gồm chữ số.</p>}
          </div>
          {isLogin && <div className="text-right"><a href="/forgot-password" className="text-sm font-semibold text-blue-700">Quên mật khẩu?</a></div>}
          {formError && <p role="alert" className="rounded-lg bg-red-50 p-3 text-sm font-medium text-red-800">{formError}</p>}
          <button type="submit" disabled={loading} aria-busy={loading} className="w-full rounded-lg bg-blue-600 py-3 font-bold text-white hover:bg-blue-700 disabled:opacity-60">
            {loading ? (isLogin ? 'Đang đăng nhập...' : 'Đang tạo...') : (isLogin ? 'Vào học ngay' : 'Tạo tài khoản')}
          </button>
        </form>
        <div className="mt-4 flex flex-col items-center gap-2 border-t pt-4">
          <span className="text-sm text-gray-500">Hoặc tiếp tục với</span>
          <GoogleLogin onSuccess={handleGoogleSuccess} onError={() => setFormError('Không thể đăng nhập bằng Google.')} />
        </div>
        <button type="button" onClick={switchMode} className="mt-4 w-full text-center text-sm text-gray-500 hover:text-blue-500">
          {isLogin ? 'Chưa có tài khoản? Đăng ký ngay' : 'Đã có tài khoản? Đăng nhập'}
        </button>
      </section>
    </main>
  )
}

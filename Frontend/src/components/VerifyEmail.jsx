import React, { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import api from '../lib/api'

export default function VerifyEmail() {
  const [params] = useSearchParams()
  const token = params.get('token')
  const [status, setStatus] = useState(token ? 'loading' : 'error')
  const [message, setMessage] = useState(token ? 'Đang xác minh Gmail...' : 'Liên kết xác minh không hợp lệ.')

  useEffect(() => {
    if (!token) return
    api.post('auth/verify-email/', { token })
      .then((response) => {
        setStatus('success')
        setMessage(response.data.message || 'Gmail đã được xác minh.')
      })
      .catch((error) => {
        setStatus('error')
        setMessage(error.response?.data?.error || 'Liên kết xác minh không hợp lệ hoặc đã hết hạn.')
      })
  }, [token])

  return (
    <main className="flex min-h-[calc(100vh-72px)] items-center justify-center px-4 py-10">
      <section className="w-full max-w-md rounded-2xl border border-slate-200 bg-white p-8 text-center shadow-sm" aria-live="polite" aria-busy={status === 'loading'}>
        <h1 className="text-2xl font-bold text-slate-900">Xác minh Gmail</h1>
        <p className={`mt-4 ${status === 'error' ? 'text-red-700' : 'text-slate-700'}`}>{message}</p>
        {status !== 'loading' && <Link to="/login" className="mt-6 inline-flex min-h-11 items-center rounded-lg bg-blue-600 px-5 font-semibold text-white focus:outline-none focus:ring-2 focus:ring-blue-500">Đến trang đăng nhập</Link>}
      </section>
    </main>
  )
}

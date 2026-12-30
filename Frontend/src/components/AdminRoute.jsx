import React, { useEffect, useState } from 'react'
import { Navigate } from 'react-router-dom'
import api from '../lib/api'

export default function AdminRoute({ children }) {
  const [state, setState] = useState({ loading: true, account: null })
  useEffect(() => {
    let active = true
    api.get('account/').then((response) => {
      if (active) setState({ loading: false, account: response.data })
    }).catch(() => { if (active) setState({ loading: false, account: null }) })
    return () => { active = false }
  }, [])
  if (state.loading) return <main className="p-8" aria-busy="true">Đang kiểm tra quyền quản trị...</main>
  if (!state.account?.is_staff) return <Navigate to="/" replace />
  return React.cloneElement(children, { account: state.account })
}

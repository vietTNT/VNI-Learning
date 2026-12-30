import React, { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'

export default function AccountMenu({ account, onLogout }) {
  const [open, setOpen] = useState(false)
  const containerRef = useRef(null)
  const name = account?.display_name || account?.email?.split('@')[0] || 'Tài khoản'

  useEffect(() => {
    const closeOutside = (event) => {
      if (!containerRef.current?.contains(event.target)) setOpen(false)
    }
    const closeEscape = (event) => {
      if (event.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', closeOutside)
    document.addEventListener('keydown', closeEscape)
    return () => {
      document.removeEventListener('mousedown', closeOutside)
      document.removeEventListener('keydown', closeEscape)
    }
  }, [])

  return (
    <div ref={containerRef} className="relative">
      <button type="button" aria-label="Mở menu tài khoản" aria-expanded={open} aria-haspopup="menu" onClick={() => setOpen((value) => !value)} className="flex min-h-11 items-center gap-2 rounded-lg px-2 text-slate-700 hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500">
        <span className="max-w-36 truncate font-semibold">{name}</span>
      </button>
      {open && (
        <nav aria-label="Menu tài khoản" className="absolute right-0 z-50 mt-2 w-64 max-w-[calc(100vw-2rem)] overflow-hidden rounded-xl border border-slate-200 bg-white p-2 shadow-lg">
          <div className="border-b border-slate-100 px-3 py-2">
            <p className="truncate font-semibold text-slate-900">{name}</p>
            <p className="truncate text-xs text-slate-600">{account?.email}</p>
          </div>
          <Link onClick={() => setOpen(false)} to="/account" className="mt-1 block rounded-lg px-3 py-2 text-sm hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500">Tài khoản của tôi</Link>
          <Link onClick={() => setOpen(false)} to="/" className="block rounded-lg px-3 py-2 text-sm hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500">Thư viện</Link>
          <Link onClick={() => setOpen(false)} to="/account#security" className="block rounded-lg px-3 py-2 text-sm hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500">Cài đặt bảo mật</Link>
          <Link onClick={() => setOpen(false)} to="/sources" className="block rounded-lg px-3 py-2 text-sm hover:bg-slate-100 focus:outline-none focus:ring-2 focus:ring-blue-500">Nguồn dữ liệu</Link>
          {account?.is_staff && <Link onClick={() => setOpen(false)} to="/admin-console" className="block rounded-lg px-3 py-2 text-sm font-semibold text-blue-700 hover:bg-blue-50 focus:outline-none focus:ring-2 focus:ring-blue-500">Admin Console</Link>}
          <button type="button" onClick={onLogout} className="min-h-10 w-full rounded-lg px-3 py-2 text-left text-sm font-semibold text-red-700 hover:bg-red-50 focus:outline-none focus:ring-2 focus:ring-red-500">Đăng xuất</button>
        </nav>
      )}
    </div>
  )
}

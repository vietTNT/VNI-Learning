import React from 'react'
import { Link, NavLink, Outlet } from 'react-router-dom'

export default function AdminLayout({ account, onLogout }) {
  const navClass = ({ isActive }) => `block rounded-lg px-4 py-3 font-semibold ${isActive ? 'bg-blue-600 text-white' : 'text-slate-700 hover:bg-slate-100'}`
  return <div className="min-h-[calc(100vh-72px)] bg-slate-100 lg:flex">
    <aside className="border-b bg-white p-4 lg:w-64 lg:border-b-0 lg:border-r lg:p-6" aria-label="Điều hướng quản trị">
      <div className="mb-5 flex items-center justify-between lg:block"><h1 className="text-xl font-extrabold text-slate-950">Admin Console</h1><Link to="/" className="text-sm font-semibold text-blue-700 lg:hidden">Ứng dụng</Link></div>
      <nav className="grid grid-cols-3 gap-2 lg:block lg:space-y-2">
        <NavLink end to="/admin-console" className={navClass}>Tổng quan</NavLink>
        <NavLink to="/admin-console/users" className={navClass}>Người dùng</NavLink>
        <NavLink to="/admin-console/audit-logs" className={navClass}>Nhật ký</NavLink>
      </nav>
      <Link to="/" className="mt-6 hidden rounded-lg border px-4 py-3 font-semibold text-slate-700 lg:block">← Quay lại ứng dụng</Link>
    </aside>
    <div className="min-w-0 flex-1">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b bg-white px-4 py-4 sm:px-6">
        <div><p className="font-bold text-slate-950">{account?.display_name || account?.email}</p><p className="text-sm text-slate-600">{account?.is_superuser ? 'Superuser' : 'Staff'}</p></div>
        {onLogout && <button type="button" onClick={onLogout} className="min-h-11 rounded-lg border border-red-300 px-4 font-semibold text-red-700">Đăng xuất</button>}
      </header>
      <Outlet context={{ account }} />
    </div>
  </div>
}

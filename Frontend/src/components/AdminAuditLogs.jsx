import React, { useEffect, useState } from 'react'
import api from '../lib/api'

export default function AdminAuditLogs() {
  const [data, setData] = useState(null); const [error, setError] = useState('')
  useEffect(() => { api.get('admin-console/audit-logs/').then((r) => setData(r.data)).catch(() => setError('Không thể tải nhật ký quản trị.')) }, [])
  return <main className="space-y-5 p-4 sm:p-6"><div><h2 className="text-2xl font-extrabold">Nhật ký quản trị</h2><p className="text-slate-600">Nhật ký chỉ đọc và không chứa dữ liệu bí mật.</p></div>{error ? <div role="alert" className="rounded-xl bg-red-50 p-5 text-red-800">{error}</div> : !data ? <p aria-busy="true">Đang tải nhật ký...</p> : !data.results.length ? <div className="rounded-xl border bg-white p-8 text-center">Chưa có hoạt động.</div> : <section className="overflow-x-auto rounded-xl border bg-white"><table className="min-w-[760px] w-full text-left text-sm"><thead className="bg-slate-50"><tr><th className="p-3">Thời gian</th><th className="p-3">Admin</th><th className="p-3">Hành động</th><th className="p-3">Target</th><th className="p-3">Lý do</th></tr></thead><tbody className="divide-y">{data.results.map((log) => <tr key={log.id}><td className="p-3">{new Date(log.created_at).toLocaleString('vi-VN')}</td><td className="break-all p-3">{log.actor_email}</td><td className="p-3 font-semibold">{log.action}</td><td className="break-all p-3">{log.target_email || '—'}</td><td className="p-3">{log.reason_code || '—'}</td></tr>)}</tbody></table></section>}</main>
}

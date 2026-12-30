import React, { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import api from '../lib/api'

const fallback = {
  name: 'JMdict',
  publisher: 'Electronic Dictionary Research and Development Group (EDRDG)',
  project_url: 'https://www.edrdg.org/wiki/index.php/JMdict-EDICT_Dictionary_Project',
  license_name: 'Creative Commons Attribution-ShareAlike 4.0',
  license_url: 'https://www.edrdg.org/edrdg/licence.html',
}

export default function Sources() {
  const [source, setSource] = useState(fallback)

  useEffect(() => {
    let active = true
    api.get('sources/')
      .then((response) => {
        if (active && response.data?.dictionaries?.[0]) {
          setSource({ ...fallback, ...response.data.dictionaries[0] })
        }
      })
      .catch(() => {})
    return () => { active = false }
  }, [])

  return (
    <main className="mx-auto max-w-3xl px-4 py-6 sm:py-10">
      <Link to="/account" className="text-sm font-semibold text-blue-700 hover:underline">← Quay lại tài khoản</Link>
      <section className="mt-4 rounded-2xl border border-blue-100 bg-white p-5 shadow-sm sm:p-7">
        <p className="text-xs font-bold uppercase tracking-wider text-blue-700">About / Sources</p>
        <h1 className="mt-2 text-2xl font-extrabold text-slate-950">Nguồn dữ liệu từ điển</h1>
        <p className="mt-3 leading-7 text-slate-700">
          VNI-LEARNING sử dụng dữ liệu {source.name} do {source.publisher} duy trì để
          xác minh cách đọc và đáp án nhiễu Kanji → Hiragana.
        </p>
        <dl className="mt-5 grid gap-3 rounded-xl bg-slate-50 p-4 text-sm sm:grid-cols-[10rem_1fr]">
          <dt className="font-semibold text-slate-700">Phiên bản</dt>
          <dd className="break-words text-slate-900">{source.source_version || 'Chưa nhập snapshot'}</dd>
          <dt className="font-semibold text-slate-700">Ngày tạo dữ liệu</dt>
          <dd className="text-slate-900">{source.generated_on || 'Chưa có dữ liệu'}</dd>
          <dt className="font-semibold text-slate-700">SHA-256</dt>
          <dd className="break-all font-mono text-xs text-slate-800">{source.checksum_sha256 || 'Chưa có dữ liệu'}</dd>
          <dt className="font-semibold text-slate-700">Giấy phép</dt>
          <dd>
            <a href={source.license_url} target="_blank" rel="noreferrer" className="font-semibold text-blue-700 hover:underline">
              {source.license_name}
            </a>
          </dd>
        </dl>
        <a href={source.project_url} target="_blank" rel="noreferrer" className="mt-5 inline-flex min-h-11 items-center rounded-lg border border-blue-300 px-4 font-semibold text-blue-700 hover:bg-blue-50">
          Xem dự án JMdict / EDRDG
        </a>
        <p className="mt-5 text-sm leading-6 text-slate-600">
          JMdict được cung cấp không kèm bảo đảm về độ chính xác hoặc mức độ phù hợp.
          Dữ liệu snapshot lớn không được lưu trong Git; hệ thống ghi phiên bản và
          checksum để có thể kiểm tra và cập nhật định kỳ.
        </p>
      </section>
    </main>
  )
}

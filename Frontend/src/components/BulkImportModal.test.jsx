import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import BulkImportModal from './BulkImportModal'
import api from '../lib/api'

vi.mock('../lib/api', () => ({ default: { post: vi.fn() } }))

const preview = {
  schema: { type: 'japanese', column_count: 3 },
  cards: [{ record_number: 1, front_content: '食べる', front_reading: 'たべる', back_content: 'ăn', status: 'valid', warnings: [], errors: [] }],
  summary: { total: 1, valid: 1, warning: 0, invalid: 0, duplicate: 0, importable: 1 },
  messages: [], preview_limit: 100, preview_truncated: false,
}

beforeEach(() => { api.post.mockReset(); vi.restoreAllMocks() })

test('renders schema-aware sample and closes without importing', () => {
  const close = vi.fn(); const onImport = vi.fn()
  render(<BulkImportModal open onClose={close} onImport={onImport} existingCards={[]} frontLang="Japanese" />)
  expect(screen.getByRole('dialog')).toBeInTheDocument()
  expect(screen.getByText(/Kanji \[Tab\] Hiragana \[Tab\] Nghĩa/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Hủy' }))
  expect(close).toHaveBeenCalledOnce(); expect(onImport).not.toHaveBeenCalled()
})

test('switches to English sample and confirms before replacing text', () => {
  vi.spyOn(window, 'confirm').mockReturnValue(false)
  render(<BulkImportModal open onClose={vi.fn()} onImport={vi.fn()} existingCards={[]} frontLang="Japanese" />)
  fireEvent.click(screen.getByRole('radio', { name: 'Tiếng Anh — 2 cột' }))
  const textarea = screen.getByRole('textbox', { name: 'Dữ liệu cần nhập' })
  fireEvent.change(textarea, { target: { value: 'keep me' } })
  fireEvent.click(screen.getByRole('button', { name: 'Chèn dữ liệu mẫu' }))
  expect(textarea).toHaveValue('keep me')
  expect(window.confirm).toHaveBeenCalledOnce()
})

test('previews Japanese cards and returns mapped import data', async () => {
  api.post.mockResolvedValue({ data: preview })
  const onImport = vi.fn()
  render(<BulkImportModal open onClose={vi.fn()} onImport={onImport} existingCards={[]} frontLang="Japanese" />)
  fireEvent.change(screen.getByRole('textbox', { name: 'Dữ liệu cần nhập' }), { target: { value: '食べる\tたべる\tăn' } })
  fireEvent.click(screen.getByRole('button', { name: 'Phân tích lại' }))
  expect(await screen.findByText('Xem trước 1 thẻ')).toBeInTheDocument()
  expect(screen.getAllByDisplayValue('たべる').length).toBeGreaterThan(0)
  fireEvent.click(screen.getByRole('button', { name: 'Thêm 1 thẻ' }))
  expect(onImport).toHaveBeenCalledWith([expect.objectContaining({ front_reading: 'たべる' })], 'japanese')
})

test('detects duplicates against current manual form and skips by default', async () => {
  api.post.mockResolvedValue({ data: preview })
  render(<BulkImportModal open onClose={vi.fn()} onImport={vi.fn()} existingCards={[{ front: '食べる', reading: 'たべる', back: 'ăn' }]} frontLang="Japanese" />)
  fireEvent.change(screen.getByRole('textbox', { name: 'Dữ liệu cần nhập' }), { target: { value: '食べる\tたべる\tăn' } })
  fireEvent.click(screen.getByRole('button', { name: 'Phân tích lại' }))
  await waitFor(() => expect(screen.getByRole('button', { name: 'Thêm 0 thẻ' })).toBeDisabled())
  expect(screen.getAllByText('Trùng với thẻ đang có trong form.').length).toBeGreaterThan(0)
  fireEvent.click(screen.getByRole('radio', { name: 'Giữ lại' }))
  expect(screen.getByRole('button', { name: 'Thêm 1 thẻ' })).toBeEnabled()
})

test('revalidates an edited preview row before importing it', async () => {
  api.post.mockResolvedValue({ data: { ...preview, cards: [{ ...preview.cards[0], front_reading: '', status: 'invalid', errors: ['Thiếu Hiragana.'] }], summary: { ...preview.summary, valid: 0, invalid: 1, importable: 0 } } })
  render(<BulkImportModal open onClose={vi.fn()} onImport={vi.fn()} existingCards={[]} frontLang="Japanese" />)
  fireEvent.change(screen.getByRole('textbox', { name: 'Dữ liệu cần nhập' }), { target: { value: '食べる\t\tăn' } })
  fireEvent.click(screen.getByRole('button', { name: 'Phân tích lại' }))
  await screen.findByText('Xem trước 1 thẻ')
  expect(screen.getByRole('button', { name: 'Thêm 0 thẻ' })).toBeDisabled()
  fireEvent.change(screen.getAllByDisplayValue('')[0], { target: { value: 'たべる' } })
  expect(screen.getByRole('button', { name: 'Thêm 1 thẻ' })).toBeEnabled()
})

test('shows backend validation errors and never renders pasted HTML', async () => {
  api.post.mockRejectedValue({ response: { data: { error: 'Dấu phân cách không hợp lệ.' } } })
  render(<BulkImportModal open onClose={vi.fn()} onImport={vi.fn()} existingCards={[]} frontLang="English" />)
  fireEvent.change(screen.getByRole('textbox', { name: 'Dữ liệu cần nhập' }), { target: { value: '<script>alert(1)</script>\tmeaning' } })
  fireEvent.click(screen.getByRole('button', { name: 'Phân tích lại' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Dấu phân cách không hợp lệ.')
  expect(document.querySelector('script')).toBeNull()
})

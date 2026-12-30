import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import Account from './Account'
import api from '../lib/api'

vi.mock('../lib/api', () => ({ default: { get: vi.fn(), patch: vi.fn(), post: vi.fn(), delete: vi.fn() } }))

const account = {
  email: 'owner@gmail.com', display_name: 'Owner', bio: '', avatar_url: '',
  email_verified: true, google_linked: true, joined_at: '2026-01-01T00:00:00Z',
  has_usable_password: true,
  has_password_auth: true, has_google_auth: true, auth_methods: ['password', 'google'],
}
const stats = {
  current_streak_days: 4,
}

beforeEach(() => {
  api.get.mockReset()
  api.patch.mockReset()
  api.post.mockReset()
  api.get.mockImplementation((url) => Promise.resolve({ data: url === 'account/' ? account : stats }))
})

test('renders profile and only the current learning streak', async () => {
  render(<MemoryRouter><Account /></MemoryRouter>)
  expect(await screen.findByRole('heading', { name: 'Owner' })).toBeInTheDocument()
  expect(screen.getByText('owner@gmail.com')).toBeInTheDocument()
  expect(screen.getByText('4 ngày liên tiếp')).toBeInTheDocument()
  expect(screen.queryByText('Tổng số Card')).not.toBeInTheDocument()
  expect(screen.queryByText('Điểm trung bình')).not.toBeInTheDocument()
})

test('updates display name, uploads avatar and changes password', async () => {
  api.patch.mockResolvedValue({ data: { ...account, display_name: 'New Name' } })
  api.post.mockResolvedValue({ data: account })
  render(<MemoryRouter><Account /></MemoryRouter>)
  await screen.findByDisplayValue('Owner')
  fireEvent.change(screen.getByLabelText('Tên hiển thị'), { target: { value: 'New Name' } })
  fireEvent.click(screen.getByRole('button', { name: 'Lưu thông tin' }))
  await waitFor(() => expect(api.patch).toHaveBeenCalledWith('account/profile/', { display_name: 'New Name', bio: '' }))
  const file = new File(['avatar'], 'avatar.png', { type: 'image/png' })
  fireEvent.change(screen.getByLabelText('Cập nhật avatar'), { target: { files: [file] } })
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('account/avatar/', expect.any(FormData)))
  fireEvent.click(screen.getByRole('button', { name: 'Đổi mật khẩu' }))
  await waitFor(() => expect(api.post).toHaveBeenCalledWith('account/password/change/request-otp/', {}))
})

test('Google-only account never exposes password creation or change controls', async () => {
  api.get.mockImplementation((url) => Promise.resolve({ data: url === 'account/' ? { ...account, has_usable_password: false, has_password_auth: false, has_google_auth: true, auth_methods: ['google'] } : {} }))
  render(<MemoryRouter><Account /></MemoryRouter>)
  expect(await screen.findByText(/không sử dụng mật khẩu riêng/i)).toBeInTheDocument()
  expect(screen.queryByRole('button', { name: /Đổi mật khẩu|Tạo mật khẩu/ })).not.toBeInTheDocument()
})

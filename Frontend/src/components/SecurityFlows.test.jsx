import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, test, vi } from 'vitest'
import api from '../lib/api'
import PasswordChangeFlow from './PasswordChangeFlow'
import ForgotPassword from './ForgotPassword'

vi.mock('../lib/api', () => ({ default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } }))
vi.mock('../lib/authSession', () => ({ clearTokens: vi.fn() }))

beforeEach(() => {
  for (const method of ['get', 'post', 'patch', 'delete']) api[method].mockReset()
})

test('password change uses OTP then a one-time action token', async () => {
  api.post.mockResolvedValueOnce({ data: {} }).mockResolvedValueOnce({ data: { action_token: 'action' } })
  render(<MemoryRouter><PasswordChangeFlow /></MemoryRouter>)
  fireEvent.click(screen.getByRole('button', { name: 'Đổi mật khẩu' }))
  await screen.findByLabelText('Mã OTP')
  fireEvent.change(screen.getByLabelText('Mã OTP'), { target: { value: '123456' } })
  fireEvent.click(screen.getByRole('button', { name: 'Xác minh OTP' }))
  expect(await screen.findByLabelText('Mật khẩu mới')).toBeInTheDocument()
  expect(api.post).toHaveBeenNthCalledWith(2, 'account/password/change/verify-otp/', { otp: '123456' })
})

test('forgot password has three private body-based steps', async () => {
  api.post.mockResolvedValueOnce({ data: { message: 'Nếu Gmail hợp lệ...' } }).mockResolvedValueOnce({ data: { action_token: 'reset-action' } })
  render(<MemoryRouter><ForgotPassword /></MemoryRouter>)
  fireEvent.change(screen.getByLabelText('Gmail'), { target: { value: 'owner@gmail.com' } })
  fireEvent.click(screen.getByRole('button', { name: 'Gửi mã OTP' }))
  fireEvent.change(await screen.findByLabelText('Mã OTP'), { target: { value: '654321' } })
  fireEvent.click(screen.getByRole('button', { name: 'Xác minh OTP' }))
  expect(await screen.findByLabelText('Mật khẩu mới')).toBeInTheDocument()
})

import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { expect, test, vi } from 'vitest'
import api from '../lib/api'
import VerifyEmail from './VerifyEmail'

vi.mock('../lib/api', () => ({ default: { post: vi.fn() } }))

test('verifies a signed token and provides the login link', async () => {
  api.post.mockResolvedValueOnce({ data: { message: 'Gmail đã được xác minh.' } })
  render(<MemoryRouter initialEntries={['/verify-email?token=signed-token']}><VerifyEmail /></MemoryRouter>)
  expect(await screen.findByText('Gmail đã được xác minh.')).toBeInTheDocument()
  expect(api.post).toHaveBeenCalledWith('auth/verify-email/', { token: 'signed-token' })
  expect(screen.getByRole('link', { name: 'Đến trang đăng nhập' })).toHaveAttribute('href', '/login')
})

test('rejects a verification link without a token without calling the API', async () => {
  api.post.mockReset()
  render(<MemoryRouter initialEntries={['/verify-email']}><VerifyEmail /></MemoryRouter>)
  expect(await screen.findByText('Liên kết xác minh không hợp lệ.')).toBeInTheDocument()
  expect(api.post).not.toHaveBeenCalled()
})

import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { beforeEach, expect, test, vi } from 'vitest'
import Auth from './Auth'
import api from '../lib/api'

const navigate = vi.fn()
vi.mock('react-router-dom', async () => ({
  ...(await vi.importActual('react-router-dom')),
  useNavigate: () => navigate,
}))
vi.mock('@react-oauth/google', () => ({ GoogleLogin: () => <button>Tiếp tục với Google</button> }))
vi.mock('../lib/api', () => ({ default: { post: vi.fn() } }))
vi.mock('../lib/authSession', () => ({ setTokens: vi.fn() }))

beforeEach(() => {
  api.post.mockReset()
  navigate.mockReset()
})

function renderAuth(props = {}, routerProps = {}) {
  return render(
    <MemoryRouter {...routerProps}>
      <Auth setIsLoggedIn={vi.fn()} {...props} />
    </MemoryRouter>,
  )
}

test('registration has exactly Gmail and password inputs with accessible labels', () => {
  renderAuth()
  fireEvent.click(screen.getByRole('button', { name: /Đăng ký ngay/i }))
  expect(screen.getByLabelText('Gmail')).toBeInTheDocument()
  expect(screen.getByLabelText('Mật khẩu')).toBeInTheDocument()
  expect(document.querySelectorAll('input')).toHaveLength(2)
  expect(screen.queryByLabelText(/xác nhận mật khẩu/i)).not.toBeInTheDocument()
})

test('validates Gmail, toggles password visibility and prevents double submit', async () => {
  let resolveRequest
  api.post.mockReturnValue(new Promise((resolve) => { resolveRequest = resolve }))
  renderAuth()
  fireEvent.change(screen.getByLabelText('Gmail'), { target: { value: 'person@yahoo.com' } })
  fireEvent.change(screen.getByLabelText('Mật khẩu'), { target: { value: 'Strong-pass-812!' } })
  fireEvent.click(screen.getByRole('button', { name: /Vào học ngay/i }))
  expect(await screen.findByText(/chỉ hỗ trợ địa chỉ @gmail.com/i)).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Gmail'), { target: { value: 'person@gmail.com' } })
  fireEvent.click(screen.getByRole('button', { name: /Hiện mật khẩu/i }))
  expect(screen.getByLabelText('Mật khẩu')).toHaveAttribute('type', 'text')
  fireEvent.click(screen.getByRole('button', { name: /Vào học ngay/i }))
  fireEvent.click(screen.getByRole('button', { name: /Đang đăng nhập/i }))
  expect(api.post).toHaveBeenCalledTimes(1)
  resolveRequest({ data: { access: 'a', refresh: 'r' } })
  await waitFor(() => expect(navigate).toHaveBeenCalledWith('/', { replace: true }))
})

test('shows backend errors and the verification screen after registration', async () => {
  api.post.mockResolvedValueOnce({ data: { verification_required: true } })
  renderAuth()
  fireEvent.click(screen.getByRole('button', { name: /Đăng ký ngay/i }))
  fireEvent.change(screen.getByLabelText('Gmail'), { target: { value: 'person@gmail.com' } })
  fireEvent.change(screen.getByLabelText('Mật khẩu'), { target: { value: 'Strong-pass-812!' } })
  fireEvent.click(screen.getByRole('button', { name: /Tạo tài khoản/i }))
  expect(await screen.findByText(/Hãy kiểm tra Gmail/i)).toBeInTheDocument()
})

test('shows a backend validation error near the form', async () => {
  api.post.mockRejectedValueOnce({ response: { data: { email: ['Gmail này đã được đăng ký.'] } } })
  renderAuth({ initialMode: 'register' })
  fireEvent.change(screen.getByLabelText('Gmail'), { target: { value: 'person@gmail.com' } })
  fireEvent.change(screen.getByLabelText('Mật khẩu'), { target: { value: 'Strong-pass-812!' } })
  fireEvent.click(screen.getByRole('button', { name: 'Tạo tài khoản' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Gmail này đã được đăng ký.')
})

test('returns to the protected study route after login', async () => {
  api.post.mockResolvedValueOnce({ data: { access: 'a', refresh: 'r' } })
  renderAuth({}, {
    initialEntries: [{ pathname: '/login', state: { from: { pathname: '/study', search: '', hash: '', state: { deck: { id: 9 } } } } }],
  })
  fireEvent.change(screen.getByLabelText('Gmail'), { target: { value: 'person@gmail.com' } })
  fireEvent.change(screen.getByLabelText('Mật khẩu'), { target: { value: 'Strong-pass-812!' } })
  fireEvent.click(screen.getByRole('button', { name: /Vào học ngay/i }))
  await waitFor(() => expect(navigate).toHaveBeenCalledWith('/study', {
    replace: true,
    state: { deck: { id: 9 } },
  }))
})

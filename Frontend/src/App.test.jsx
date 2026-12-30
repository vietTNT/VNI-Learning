import { render, screen, waitFor, within } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { beforeEach, expect, test, vi } from 'vitest'
import App from './App'
import api, { getDeduped } from './lib/api'

vi.mock('./lib/api', () => ({
  default: {
    get: vi.fn(),
  },
  getDeduped: vi.fn(),
}))
vi.mock('@react-oauth/google', () => ({ GoogleLogin: () => <button>Tiếp tục với Google</button> }))

const appStyles = readFileSync('src/index.css', 'utf8')

beforeEach(() => {
  localStorage.clear()
  window.history.pushState({}, '', '/community')
  api.get.mockResolvedValue({ data: [] })
  getDeduped.mockResolvedValue({ data: [] })
})

test('renders the application shell and keeps the community API contract', async () => {
  render(<App />)

  expect(screen.getByRole('link', { name: /VNI-LEARNING/i })).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Đăng nhập' })).toBeInTheDocument()
  expect(screen.queryByRole('link', { name: 'Đăng ký' })).not.toBeInTheDocument()
  await waitFor(() =>
    expect(api.get).toHaveBeenCalledWith('community-decks/', { params: { page: 1, page_size: 12, level: 'n2' } }),
  )
})

test('keeps the mobile navbar and collection menu on the public community page', () => {
  render(<App />)

  expect(screen.getByRole('navigation', { name: 'Điều hướng nhanh' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Mở thao tác nhanh' })).toBeInTheDocument()
})

test('redirects an unauthenticated study route to login without mobile navigation', async () => {
  window.history.pushState({}, '', '/study')

  render(<App />)

  await screen.findByRole('heading')

  expect(screen.getByRole('heading', { name: 'Đăng Nhập' })).toBeInTheDocument()
  expect(screen.queryByRole('navigation', { name: 'Điều hướng nhanh' })).not.toBeInTheDocument()
})

test('protects the create-book route for unauthenticated users', async () => {
  window.history.pushState({}, '', '/books/create')

  render(<App />)

  expect(await screen.findByRole('heading', { name: 'Đăng Nhập' })).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'Tạo sách' })).not.toBeInTheDocument()
})

test('keeps all existing mobile navbar destinations for an authenticated user', async () => {
  localStorage.setItem('token', 'access-token')

  render(<App />)

  const navigation = screen.getByRole('navigation', { name: 'Điều hướng nhanh' })
  const nav = within(navigation)
  expect(navigation).toBeInTheDocument()
  expect(nav.getByRole('link', { name: 'Thư viện' })).toHaveAttribute('href', '/')
  expect(nav.getByRole('link', { name: 'Cộng đồng' })).toHaveAttribute('href', '/community')
  expect(nav.getByRole('link', { name: 'Tạo bộ mới' })).toHaveAttribute('href', '/create')
  expect(nav.getByRole('link', { name: 'Tài khoản' })).toHaveAttribute('href', '/account')
  expect(nav.getByRole('link', { name: 'Cộng đồng' })).toHaveAttribute('aria-current', 'page')
  await waitFor(() => expect(getDeduped).toHaveBeenCalledWith('account/'))
})

test('pins the mobile navbar to the viewport bottom and includes iPhone safe area spacing', () => {
  expect(appStyles).toMatch(/\.mobile-bottom-nav\s*\{[\s\S]*?position:\s*fixed/)
  expect(appStyles).toMatch(/\.mobile-bottom-nav\s*\{[\s\S]*?bottom:\s*0/)
  expect(appStyles).toMatch(/\.mobile-bottom-nav\s*\{[\s\S]*?left:\s*0/)
  expect(appStyles).toMatch(/\.mobile-bottom-nav\s*\{[\s\S]*?width:\s*100%/)
  expect(appStyles).toContain('env(safe-area-inset-bottom)')
})

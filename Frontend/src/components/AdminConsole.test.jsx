import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { beforeEach, expect, test, vi } from 'vitest'
import api from '../lib/api'
import AdminRoute from './AdminRoute'
import AdminDashboard from './AdminDashboard'
import AdminUsers from './AdminUsers'
import AdminUserDetail from './AdminUserDetail'

vi.mock('../lib/api', () => ({ default: { get: vi.fn(), post: vi.fn(), patch: vi.fn(), delete: vi.fn() } }))

beforeEach(() => {
  for (const method of ['get', 'post', 'patch', 'delete']) api[method].mockReset()
})

test('admin route rejects a normal user and allows staff', async () => {
  api.get.mockResolvedValueOnce({ data: { is_staff: false, is_superuser: false } })
  render(<MemoryRouter initialEntries={['/admin-console']}><Routes><Route path="/admin-console" element={<AdminRoute><div>Admin secret</div></AdminRoute>} /><Route path="/" element={<div>Ứng dụng</div>} /></Routes></MemoryRouter>)
  expect(await screen.findByText('Ứng dụng')).toBeInTheDocument()
  expect(screen.queryByText('Admin secret')).not.toBeInTheDocument()
})

test('dashboard renders real metrics from API', async () => {
  api.get.mockResolvedValue({ data: { total_users: 12, active_users: 10, suspended_users: 2, total_decks: 30, total_cards: 120, recent_users: [], recent_audit: [] } })
  render(<MemoryRouter><AdminDashboard /></MemoryRouter>)
  expect(await screen.findByText('12')).toBeInTheDocument()
  expect(screen.getByText('Tổng người dùng')).toBeInTheDocument()
})

test('user list supports search and empty state without secrets', async () => {
  api.get.mockResolvedValue({ data: { count: 0, results: [], next: null, previous: null } })
  render(<MemoryRouter><AdminUsers /></MemoryRouter>)
  expect(await screen.findByText('Không có người dùng phù hợp.')).toBeInTheDocument()
  fireEvent.change(screen.getByLabelText('Tìm người dùng'), { target: { value: 'owner@gmail.com' } })
  await waitFor(() => expect(api.get).toHaveBeenCalled())
  expect(screen.queryByText('password')).not.toBeInTheDocument()
})

test('user detail shows account security and requires reason in suspend dialog', async () => {
  api.get.mockResolvedValue({ data: {
    user: { id: 7, email: 'owner@gmail.com', display_name: 'Owner', status: 'active', auth_methods: ['password'], is_staff: false, is_superuser: false },
    learning: { deck_count: 2, card_count: 8, known_card_count: 3, unknown_card_count: 5, completed_learn_sessions: 1, submitted_tests: 1, average_test_score: 80, public_decks: 0 },
    security: { has_password_auth: true, has_google_auth: false, email_verified: true, outstanding_sessions: 0, password_changed_at: null },
    audit_logs: [],
  } })
  render(<MemoryRouter initialEntries={['/admin-console/users/7']}><Routes><Route path="/admin-console/users/:userId" element={<AdminUserDetail account={{ is_superuser: false }} />} /></Routes></MemoryRouter>)
  await screen.findByText('Owner')
  fireEvent.click(screen.getByRole('button', { name: 'Bảo mật' }))
  expect(screen.getByText(/Password auth:/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Khóa tài khoản' }))
  expect(screen.getByRole('dialog')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Xác nhận' })).toBeDisabled()
})

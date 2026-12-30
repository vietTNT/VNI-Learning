import { fireEvent, render, screen } from '@testing-library/react'
import { expect, test, vi } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import AccountMenu from './AccountMenu'

test('account menu is keyboard accessible and closes with Escape', () => {
  render(<MemoryRouter><AccountMenu account={{ display_name: 'Owner', email: 'owner@gmail.com', avatar_url: '' }} onLogout={vi.fn()} /></MemoryRouter>)
  const trigger = screen.getByRole('button', { name: /Mở menu tài khoản/i })
  expect(trigger).toHaveAttribute('aria-expanded', 'false')
  fireEvent.click(trigger)
  expect(trigger).toHaveAttribute('aria-expanded', 'true')
  expect(screen.getByRole('link', { name: 'Tài khoản của tôi' })).toBeInTheDocument()
  fireEvent.keyDown(document, { key: 'Escape' })
  expect(screen.queryByRole('link', { name: 'Tài khoản của tôi' })).not.toBeInTheDocument()
})

test('closes outside and exposes logout', () => {
  const logout = vi.fn()
  render(<MemoryRouter><div><AccountMenu account={{ display_name: 'Owner', email: 'owner@gmail.com' }} onLogout={logout} /><button>Outside</button></div></MemoryRouter>)
  fireEvent.click(screen.getByRole('button', { name: /Mở menu tài khoản/i }))
  fireEvent.click(screen.getByRole('button', { name: 'Đăng xuất' }))
  expect(logout).toHaveBeenCalledOnce()
  fireEvent.mouseDown(screen.getByRole('button', { name: 'Outside' }))
})

import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { beforeEach, expect, test } from 'vitest'

import { PrivateRoute } from './App'

beforeEach(() => localStorage.clear())

function LoginPage() {
  const location = useLocation()
  return <div>Login page from {location.state?.from?.pathname || 'unknown'}</div>
}

function renderRoute() {
  return render(
    <MemoryRouter initialEntries={['/protected']}>
      <Routes>
        <Route path="/login" element={<LoginPage />} />
        <Route
          path="/protected"
          element={
            <PrivateRoute>
              <div>Protected page</div>
            </PrivateRoute>
          }
        />
      </Routes>
    </MemoryRouter>,
  )
}

test('redirects unauthenticated users to login', () => {
  renderRoute()
  expect(screen.getByText('Login page from /protected')).toBeInTheDocument()
})

test('renders protected routes for authenticated users', () => {
  localStorage.setItem('token', 'access-token')
  renderRoute()
  expect(screen.getByText('Protected page')).toBeInTheDocument()
})

test('keeps a protected route open while a stored refresh token restores the access token', () => {
  localStorage.setItem('refreshToken', 'refresh-token')
  renderRoute()
  expect(screen.getByText('Protected page')).toBeInTheDocument()
})

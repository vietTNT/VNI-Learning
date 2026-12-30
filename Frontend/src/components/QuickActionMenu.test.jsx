import { fireEvent, render, screen, within } from '@testing-library/react'
import { readFileSync } from 'node:fs'
import { expect, test } from 'vitest'
import { MemoryRouter, useLocation } from 'react-router-dom'
import QuickActionMenu from './QuickActionMenu'

function LocationProbe() {
  const location = useLocation()
  return <output aria-label="Vị trí hiện tại">{`${location.pathname}${location.search}`}</output>
}

function renderMenu(initialEntry = '/', props = {}) {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <QuickActionMenu {...props} />
      <LocationProbe />
    </MemoryRouter>,
  )
}

function openMenu(label = 'Thao tác nhanh trong thư viện') {
  const trigger = screen.getByRole('button', { name: 'Mở thao tác nhanh' })
  fireEvent.click(trigger)
  return screen.getByRole('menu', { name: label })
}

test('nút nổi mở menu, nhận focus và nhấn lần nữa sẽ đóng', () => {
  renderMenu()

  const menu = openMenu()
  expect(screen.getByRole('button', { name: 'Đóng thao tác nhanh' })).toHaveAttribute('aria-expanded', 'true')
  expect(within(menu).getByRole('menuitem', { name: 'Tạo sách' })).toHaveFocus()

  fireEvent.click(screen.getByRole('button', { name: 'Đóng thao tác nhanh' }))
  expect(screen.getByRole('button', { name: 'Mở thao tác nhanh' })).toHaveAttribute('aria-expanded', 'false')
  expect(menu).toHaveAttribute('aria-hidden', 'true')
})

test('nhấn ngoài hoặc Escape đóng menu, Escape trả focus về nút nổi', () => {
  renderMenu()

  openMenu()
  fireEvent.pointerDown(document.body)
  expect(screen.getByRole('button', { name: 'Mở thao tác nhanh' })).toHaveAttribute('aria-expanded', 'false')

  openMenu()
  fireEvent.keyDown(document, { key: 'Escape' })
  expect(screen.getByRole('button', { name: 'Mở thao tác nhanh' })).toHaveFocus()
})

test('Tạo sách điều hướng bằng client router tới route thống nhất và đóng menu', () => {
  renderMenu()

  fireEvent.click(within(openMenu()).getByRole('menuitem', { name: 'Tạo sách' }))

  expect(screen.getByRole('status', { name: 'Vị trí hiện tại' })).toHaveTextContent('/books/create')
  expect(screen.queryByRole('button', { name: 'Mở thao tác nhanh' })).not.toBeInTheDocument()
})

test.each([
  ['Sách', '/?view=books'],
  ['Flashcard', '/?view=flashcards'],
])('%s chuyển đúng chế độ thư viện và đóng menu', (label, destination) => {
  const { container } = renderMenu()

  fireEvent.click(within(openMenu()).getByRole('menuitemradio', { name: label }))

  expect(screen.getByRole('status', { name: 'Vị trí hiện tại' })).toHaveTextContent(destination)
  expect(screen.getByRole('button', { name: 'Mở thao tác nhanh' })).toHaveAttribute('aria-expanded', 'false')
  expect(container.querySelector('.quick-action-menu')).toHaveAttribute(
    'data-library-view',
    new URLSearchParams(destination.split('?')[1]).get('view'),
  )
})

test('các action có semantic label, trạng thái chọn và điều hướng bàn phím', () => {
  renderMenu('/?view=books')

  const menu = openMenu()
  const createBook = within(menu).getByRole('menuitem', { name: 'Tạo sách' })
  const books = within(menu).getByRole('menuitemradio', { name: 'Sách' })
  const flashcards = within(menu).getByRole('menuitemradio', { name: 'Flashcard' })

  expect(books).toHaveAttribute('aria-checked', 'true')
  expect(flashcards).toHaveAttribute('aria-checked', 'false')
  fireEvent.keyDown(createBook, { key: 'ArrowDown' })
  expect(books).toHaveFocus()
  fireEvent.keyDown(books, { key: 'End' })
  expect(flashcards).toHaveFocus()
})

test('trang cộng đồng chỉ hiển thị hai lựa chọn Sách và Flashcard', () => {
  renderMenu('/community', { mode: 'community' })

  const menu = openMenu('Thao tác nhanh trong cộng đồng')

  expect(within(menu).getAllByRole('menuitemradio')).toHaveLength(2)
  expect(within(menu).getByRole('menuitemradio', { name: 'Sách' })).toBeInTheDocument()
  expect(within(menu).getByRole('menuitemradio', { name: 'Flashcard' })).toBeInTheDocument()
  expect(within(menu).queryByRole('menuitem', { name: 'Tạo sách' })).not.toBeInTheDocument()
})

test('thư viện dùng đúng ba icon từ bộ ảnh tham chiếu', () => {
  renderMenu()

  const menu = openMenu()
  const iconSources = Array.from(menu.querySelectorAll('.quick-action-icon img'))
    .map((image) => image.getAttribute('src'))

  expect(iconSources).toEqual([
    '/assets/quick-action-create-book.png',
    '/assets/quick-action-books.png',
    '/assets/quick-action-flashcards.png',
  ])
})

test('cộng đồng chỉ dùng icon Sách và Flashcard từ cùng bộ ảnh', () => {
  renderMenu('/community', { mode: 'community' })

  const menu = openMenu('Thao tác nhanh trong cộng đồng')
  const iconSources = Array.from(menu.querySelectorAll('.quick-action-icon img'))
    .map((image) => image.getAttribute('src'))

  expect(iconSources).toEqual([
    '/assets/quick-action-books.png',
    '/assets/quick-action-flashcards.png',
  ])
})

test.each([
  ['Sách', '/community?view=books'],
  ['Flashcard', '/community?view=flashcards'],
])('lựa chọn cộng đồng %s điều hướng đúng và đóng menu', (label, destination) => {
  renderMenu('/community', { mode: 'community' })

  fireEvent.click(within(openMenu('Thao tác nhanh trong cộng đồng')).getByRole('menuitemradio', { name: label }))

  expect(screen.getByRole('status', { name: 'Vị trí hiện tại' })).toHaveTextContent(destination)
  expect(screen.getByRole('button', { name: 'Mở thao tác nhanh' })).toHaveAttribute('aria-expanded', 'false')
})

test('chỉ một Quick Action Menu được mở tại một thời điểm', () => {
  render(
    <MemoryRouter>
      <QuickActionMenu />
      <QuickActionMenu />
    </MemoryRouter>,
  )

  const triggers = screen.getAllByRole('button', { name: 'Mở thao tác nhanh' })
  fireEvent.click(triggers[0])
  fireEvent.click(triggers[1])

  expect(triggers[0]).toHaveAttribute('aria-expanded', 'false')
  expect(triggers[1]).toHaveAttribute('aria-expanded', 'true')
})

test('CSS riêng của menu bảo đảm vùng chạm, animation và reduced motion', () => {
  const styles = readFileSync('src/components/QuickActionMenu.css', 'utf8')
  const appStyles = readFileSync('src/index.css', 'utf8')

  expect(styles).toMatch(/min-width:\s*44px/)
  expect(styles).toMatch(/min-height:\s*44px/)
  expect(styles).toMatch(/transform 240ms/)
  expect(styles).toMatch(/prefers-reduced-motion:\s*reduce/)
  expect(styles).toContain('[data-library-view="books"]')
  expect(styles).toContain('[data-library-view="flashcards"]')
  expect(appStyles).toMatch(
    /\.quick-action-menu\s*\{[\s\S]*?bottom:\s*calc\(72px \+ env\(safe-area-inset-bottom\) \+ 1\.25rem\)/,
  )
})

test('community keeps the two-option radial menu without the create-book branch', () => {
  const { container } = renderMenu('/community', { mode: 'community' })
  const appStyles = readFileSync('src/index.css', 'utf8')

  expect(container.querySelectorAll('.quick-action-lines path')).toHaveLength(2)
  expect(container.querySelectorAll('.quick-action-lines circle')).toHaveLength(0)
  expect(appStyles).not.toContain(
    '.quick-action-menu[data-action-surface="community"] .quick-action-items',
  )
  expect(appStyles).toMatch(
    /\.quick-action-menu\[data-action-surface="community"\]\s+\.quick-action-lines path\s*\{[\s\S]*?fill:\s*none;[\s\S]*?stroke-dasharray:\s*4 6;[\s\S]*?stroke-linecap:\s*round;/,
  )
})

test('ArrowUp on the closed community trigger opens the menu at Flashcard', () => {
  renderMenu('/community', { mode: 'community' })

  fireEvent.keyDown(screen.getByRole('button', { name: /mở thao tác nhanh/i }), {
    key: 'ArrowUp',
  })

  expect(within(screen.getByRole('menu')).getByRole('menuitemradio', { name: 'Flashcard' })).toHaveFocus()
})

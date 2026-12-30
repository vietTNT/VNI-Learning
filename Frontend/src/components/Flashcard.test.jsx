import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

import Flashcard from './Flashcard'

const card = {
  id: 1,
  front_content: '改正',
  front_reading: 'かいせい',
  back_content: 'Sự thay đổi; Sự chỉnh sửa',
}

beforeEach(() => {
  vi.useFakeTimers()
  Object.defineProperty(HTMLElement.prototype, 'animate', {
    configurable: true,
    value: vi.fn(() => ({
      finished: Promise.resolve(),
      cancel: vi.fn(),
    })),
  })
})

afterEach(() => {
  vi.useRealTimers()
  delete HTMLElement.prototype.animate
})

async function markByGesture(element, horizontalOffset) {
  fireEvent.pointerDown(element, {
    pointerId: 1,
    clientX: 160,
    clientY: 250,
  })
  act(() => {
    vi.advanceTimersByTime(281)
  })
  fireEvent.pointerMove(element, {
    pointerId: 1,
    clientX: 160 + horizontalOffset,
    clientY: 140,
  })
  await act(async () => {
    fireEvent.pointerUp(element, { pointerId: 1 })
    await Promise.resolve()
    await Promise.resolve()
  })
}

test('shows and hides the existing Hiragana reading', () => {
  render(<Flashcard card={card} />)

  expect(screen.queryByText('かいせい')).not.toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Hiện Hiragana' }))
  expect(screen.getByText('かいせい')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Ẩn Hiragana' })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
})

test('includes the decorative torii scene for the mobile card artwork', () => {
  const { container } = render(<Flashcard card={card} />)
  const artwork = container.querySelector('.flashcard-torii-scene')

  expect(artwork).toHaveAttribute('src', '/assets/torii-scene.webp')
  expect(artwork).toHaveAttribute('alt', '')
  expect(artwork).toHaveAttribute('aria-hidden', 'true')
})

test('keeps the existing hold-and-left gesture for unknown cards', async () => {
  const onSwipe = vi.fn().mockResolvedValue(undefined)
  const { container } = render(
    <Flashcard card={card} onSwipe={onSwipe} phoneSwipeEnabled />,
  )

  await markByGesture(container.querySelector('.flashcard-container'), -90)

  expect(onSwipe).toHaveBeenCalledTimes(1)
  expect(onSwipe).toHaveBeenCalledWith('unknown')
})

test('keeps the existing hold-and-right gesture for known cards', async () => {
  const onSwipe = vi.fn().mockResolvedValue(undefined)
  const { container } = render(
    <Flashcard card={card} onSwipe={onSwipe} phoneSwipeEnabled />,
  )

  await markByGesture(container.querySelector('.flashcard-container'), 90)

  expect(onSwipe).toHaveBeenCalledTimes(1)
  expect(onSwipe).toHaveBeenCalledWith('known')
})

test('keeps horizontal card navigation without marking progress', () => {
  const onSwipe = vi.fn()
  const onNavigate = vi.fn()
  const { container } = render(
    <Flashcard
      card={card}
      onSwipe={onSwipe}
      onNavigate={onNavigate}
      phoneSwipeEnabled
    />,
  )
  const element = container.querySelector('.flashcard-container')

  fireEvent.pointerDown(element, {
    pointerId: 1,
    clientX: 180,
    clientY: 220,
  })
  fireEvent.pointerMove(element, {
    pointerId: 1,
    clientX: 100,
    clientY: 222,
  })
  fireEvent.pointerUp(element, { pointerId: 1 })

  expect(onNavigate).toHaveBeenCalledWith('next')
  expect(onSwipe).not.toHaveBeenCalled()
})

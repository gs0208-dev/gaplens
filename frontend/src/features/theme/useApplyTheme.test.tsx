import { act, renderHook } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { useThemeStore } from './store'
import { useApplyTheme } from './useApplyTheme'

function fakeSystemTheme(dark: boolean) {
  const listeners = new Set<() => void>()
  const media = {
    matches: dark,
    addEventListener: (_: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
  }
  vi.stubGlobal('matchMedia', () => media)
  return {
    change(next: boolean) {
      media.matches = next
      listeners.forEach((listener) => listener())
    },
    listeners,
  }
}

const isDark = () => document.documentElement.classList.contains('dark')

afterEach(() => {
  document.documentElement.classList.remove('dark')
  useThemeStore.setState({ choice: 'system' })
})

describe('useApplyTheme', () => {
  it('follows the system setting, also when it changes', () => {
    const system = fakeSystemTheme(true)
    renderHook(() => useApplyTheme())
    expect(isDark()).toBe(true)

    act(() => system.change(false))
    expect(isDark()).toBe(false)
  })

  it('lets an explicit choice win over the system and stops listening to it', () => {
    const system = fakeSystemTheme(true)
    renderHook(() => useApplyTheme())

    act(() => useThemeStore.getState().setChoice('light'))
    expect(isDark()).toBe(false)
    expect(system.listeners.size).toBe(0)

    act(() => useThemeStore.getState().setChoice('dark'))
    expect(isDark()).toBe(true)
  })

  it('remembers the choice in localStorage', () => {
    useThemeStore.getState().setChoice('dark')
    expect(JSON.parse(localStorage.getItem('gaplens-theme') ?? '{}')).toMatchObject({
      state: { choice: 'dark' },
    })
  })
})

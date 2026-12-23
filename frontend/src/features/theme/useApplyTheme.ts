import { useEffect } from 'react'

import { useThemeStore } from './store'

const DARK_QUERY = '(prefers-color-scheme: dark)'

/** Keeps the .dark class on <html> in step with the choice, and with the OS while on System. */
export function useApplyTheme(): void {
  const choice = useThemeStore((state) => state.choice)

  useEffect(() => {
    // matchMedia is missing in some test environments; without it, System means light.
    const media = typeof window.matchMedia === 'function' ? window.matchMedia(DARK_QUERY) : null
    const apply = () => {
      const dark = choice === 'dark' || (choice === 'system' && media?.matches === true)
      document.documentElement.classList.toggle('dark', dark)
    }
    apply()
    if (choice !== 'system' || media === null) {
      return undefined
    }
    media.addEventListener('change', apply)
    return () => media.removeEventListener('change', apply)
  }, [choice])
}

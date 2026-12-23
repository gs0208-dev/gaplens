import { create } from 'zustand'

// 'unknown' lasts only until the first refresh on page load has answered. 'unreachable' means
// the refresh could not get an answer, so whether there is a session is not known.
export type AuthStatus = 'unknown' | 'authenticated' | 'anonymous' | 'unreachable'

interface AuthState {
  status: AuthStatus
  /**
   * The access token lives here, in memory, and nowhere else: not in localStorage, not in
   * sessionStorage, not in a cookie scripts can read. A reload loses it on purpose, and the
   * httpOnly refresh cookie gets a new one (docs/security.md).
   */
  accessToken: string | null
  setSession: (accessToken: string) => void
  clearSession: () => void
  markUnreachable: () => void
}

export const useAuthStore = create<AuthState>()((set) => ({
  status: 'unknown',
  accessToken: null,
  setSession: (accessToken) => set({ status: 'authenticated', accessToken }),
  clearSession: () => set({ status: 'anonymous', accessToken: null }),
  markUnreachable: () => set({ status: 'unreachable', accessToken: null }),
}))

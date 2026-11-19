'use client';

/**
 * Session handling. The JWT lives in sessionStorage (cleared when the tab closes) and
 * in memory. Trade-off: an httpOnly cookie would be out of reach of XSS but needs
 * CSRF protection and same-site deployment; short-lived tokens + a strict CSP are the
 * mitigation here. Hiding UI by role is UX only: the gateway enforces RBAC.
 */
import { useRouter } from 'next/navigation';
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { api, ApiError } from '@/lib/api';
import type { Session } from '@/lib/types';

const STORAGE_KEY = 'medidoc.session';

interface AuthContextValue {
  session: Session | null;
  ready: boolean; // false until sessionStorage has been read (avoids redirect flicker)
  login: (email: string, password: string) => Promise<void>;
  logout: () => void;
  can: (permission: string) => boolean;
  /** Wraps API calls: an expired/invalid token signs the user out. */
  call: <T>(fn: (token: string) => Promise<T>) => Promise<T>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function readStoredSession(): Session | null {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const session = JSON.parse(raw) as Session;
    return new Date(session.expiresAt) > new Date() ? session : null;
  } catch {
    return null;
  }
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const [session, setSession] = useState<Session | null>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    // Hydrate from sessionStorage once on the client.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setSession(readStoredSession());
    setReady(true);
  }, []);

  const logout = useCallback(() => {
    try {
      sessionStorage.removeItem(STORAGE_KEY);
    } catch {
      /* storage unavailable */
    }
    setSession(null);
    router.replace('/login');
  }, [router]);

  const login = useCallback(async (email: string, password: string) => {
    const next = await api.login(email, password);
    try {
      sessionStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    } catch {
      /* storage unavailable: session lives in memory only */
    }
    setSession(next);
  }, []);

  const call = useCallback(
    async <T,>(fn: (token: string) => Promise<T>): Promise<T> => {
      if (!session) throw new ApiError(401, 'Not signed in');
      try {
        return await fn(session.token);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) logout();
        throw err;
      }
    },
    [session, logout],
  );

  const value = useMemo<AuthContextValue>(
    () => ({
      session,
      ready,
      login,
      logout,
      call,
      can: (permission) => session?.permissions.includes(permission) ?? false,
    }),
    [session, ready, login, logout, call],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used inside <AuthProvider>');
  return ctx;
}

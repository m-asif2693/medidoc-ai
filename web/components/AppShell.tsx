'use client';

import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { useEffect, type ReactNode } from 'react';
import { useAuth } from './AuthProvider';
import { Badge, Button, Spinner } from './ui';

const NAV = [
  { href: '/documents', label: 'Documents', permission: 'documents:read' },
  { href: '/chat', label: 'Ask', permission: 'chat:query' },
  { href: '/ehr', label: 'EHR (SMART)', permission: 'ehr:connect' },
  { href: '/admin/audit', label: 'Audit log', permission: 'audit:read' },
];

/** Authenticated page chrome. Redirects to /login when there is no session. */
export function AppShell({ children }: { children: ReactNode }) {
  const { session, ready, logout, can } = useAuth();
  const router = useRouter();
  const pathname = usePathname();

  useEffect(() => {
    if (ready && !session) router.replace(`/login?next=${encodeURIComponent(pathname)}`);
  }, [ready, session, router, pathname]);

  if (!ready || !session) {
    return (
      <div className="flex min-h-screen items-center justify-center">
        <Spinner label="Checking session" />
      </div>
    );
  }

  return (
    <div className="min-h-screen">
      <div className="bg-amber-100 px-4 py-1.5 text-center text-xs font-medium text-amber-900">
        Demo environment: synthetic data only. Do not upload real patient information.
      </div>
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-7xl items-center gap-6 px-6 py-3">
          <Link href="/documents" className="flex items-center gap-2">
            <span className="flex h-8 w-8 items-center justify-center rounded-md bg-teal-700 text-sm font-bold text-white">
              M
            </span>
            <span className="text-base font-semibold text-slate-900">MediDoc AI</span>
          </Link>
          <nav aria-label="Main" className="flex gap-1">
            {NAV.filter((item) => can(item.permission)).map((item) => {
              const active = pathname.startsWith(item.href);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={active ? 'page' : undefined}
                  className={`rounded-md px-3 py-1.5 text-sm font-medium ${
                    active ? 'bg-teal-50 text-teal-800' : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
                  }`}
                >
                  {item.label}
                </Link>
              );
            })}
          </nav>
          <div className="ml-auto flex items-center gap-3">
            <div className="text-right leading-tight">
              <div className="text-sm font-medium text-slate-800">{session.user.name}</div>
              <div className="text-xs text-slate-500">{session.user.email}</div>
            </div>
            <Badge tone={session.user.role === 'admin' ? 'warn' : 'info'}>{session.user.role}</Badge>
            <Button variant="ghost" onClick={logout}>
              Sign out
            </Button>
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-7xl px-6 py-8">{children}</main>
    </div>
  );
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold tracking-tight text-slate-900">{title}</h1>
        {subtitle && <p className="mt-1 text-sm text-slate-600">{subtitle}</p>}
      </div>
      {actions}
    </div>
  );
}

'use client';

import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { AppShell, PageHeader } from '@/components/AppShell';
import { useAuth } from '@/components/AuthProvider';
import { Alert, Badge, Button, Card, EmptyState, Spinner } from '@/components/ui';
import { api, ApiError } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import type { AuditPage } from '@/lib/types';

const PAGE_SIZE = 50;
const ACTIONS = [
  'auth.login',
  'auth.token_rejected',
  'document.upload',
  'document.list',
  'document.view',
  'document.delete',
  'fhir.export',
  'chat.query',
  'audit.view',
  'ehr.launch',
  'ehr.connect',
  'ehr.patient.read',
  'ehr.observations.write',
];

function StatusBadge({ code }: { code: number | null }) {
  if (code === null) return <Badge>-</Badge>;
  if (code < 300) return <Badge tone="ok">{code}</Badge>;
  if (code < 500) return <Badge tone={code === 401 || code === 403 ? 'high' : 'warn'}>{code}</Badge>;
  return <Badge tone="high">{code}</Badge>;
}

function AuditTable() {
  const { call, can } = useAuth();
  const [page, setPage] = useState<AuditPage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [offset, setOffset] = useState(0);
  const [userId, setUserId] = useState('');
  const [action, setAction] = useState('');
  const [filters, setFilters] = useState({ userId: '', action: '' });

  const load = useCallback(async () => {
    setError(null);
    try {
      setPage(
        await call((token) =>
          api.auditLogs(token, { limit: PAGE_SIZE, offset, user_id: filters.userId || undefined, action: filters.action || undefined }),
        ),
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not load the audit log.');
    }
  }, [call, offset, filters]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    if (can('audit:read')) void load();
  }, [load, can]);

  if (!can('audit:read')) {
    return <Alert>Access denied: the audit log is only available to administrators.</Alert>;
  }

  function apply(e: FormEvent) {
    e.preventDefault();
    setOffset(0);
    setFilters({ userId: userId.trim(), action });
  }

  return (
    <Card
      title={page ? `${page.total} entries` : 'Audit entries'}
      actions={
        <Button variant="ghost" onClick={() => void load()}>
          Refresh
        </Button>
      }
    >
      <form onSubmit={apply} className="mb-4 flex flex-wrap items-end gap-3">
        <div>
          <label htmlFor="user" className="block text-xs font-medium text-slate-600">
            User id
          </label>
          <input
            id="user"
            value={userId}
            onChange={(e) => setUserId(e.target.value)}
            placeholder="e.g. u-clinician-1"
            className="mt-1 rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
          />
        </div>
        <div>
          <label htmlFor="action" className="block text-xs font-medium text-slate-600">
            Action
          </label>
          <select
            id="action"
            value={action}
            onChange={(e) => setAction(e.target.value)}
            className="mt-1 rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
          >
            <option value="">All actions</option>
            {ACTIONS.map((a) => (
              <option key={a} value={a}>
                {a}
              </option>
            ))}
          </select>
        </div>
        <Button type="submit" variant="secondary">
          Apply
        </Button>
      </form>
      {error && <Alert>{error}</Alert>}
      {!page && !error && <Spinner />}
      {page && page.items.length === 0 && <EmptyState>No matching entries.</EmptyState>}
      {page && page.items.length > 0 && (
        <>
          <div className="-mx-5 overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50 text-left text-xs font-medium uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="px-5 py-2.5">Time</th>
                  <th className="px-3 py-2.5">User</th>
                  <th className="px-3 py-2.5">Role</th>
                  <th className="px-3 py-2.5">Action</th>
                  <th className="px-3 py-2.5">Resource</th>
                  <th className="px-3 py-2.5">IP</th>
                  <th className="px-5 py-2.5">Outcome</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {page.items.map((row) => (
                  <tr key={row.id}>
                    <td className="whitespace-nowrap px-5 py-2 text-slate-600">{formatDateTime(row.createdAt)}</td>
                    <td className="px-3 py-2 font-mono text-xs">{row.userId}</td>
                    <td className="px-3 py-2 text-slate-600">{row.role}</td>
                    <td className="px-3 py-2 font-mono text-xs text-slate-800">{row.action}</td>
                    <td className="max-w-xs truncate px-3 py-2 font-mono text-xs text-slate-500" title={row.resource ?? ''}>
                      {row.resource ?? '-'}
                    </td>
                    <td className="px-3 py-2 font-mono text-xs text-slate-500">{row.ip ?? '-'}</td>
                    <td className="px-5 py-2">
                      <StatusBadge code={row.statusCode} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="mt-4 flex items-center justify-between text-xs text-slate-600">
            <span>
              {offset + 1}-{offset + page.items.length} of {page.total}
            </span>
            <div className="flex gap-2">
              <Button variant="secondary" disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>
                Previous
              </Button>
              <Button variant="secondary" disabled={offset + PAGE_SIZE >= page.total} onClick={() => setOffset(offset + PAGE_SIZE)}>
                Next
              </Button>
            </div>
          </div>
        </>
      )}
    </Card>
  );
}

export default function AuditPageView() {
  return (
    <AppShell>
      <PageHeader
        title="Audit log"
        subtitle="Append-only record of logins, document access, chat queries, FHIR exports, EHR actions and denied attempts."
      />
      <AuditTable />
    </AppShell>
  );
}

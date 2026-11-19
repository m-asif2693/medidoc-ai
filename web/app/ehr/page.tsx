'use client';

import { useSearchParams } from 'next/navigation';
import { Suspense, useCallback, useEffect, useState } from 'react';
import { AppShell, PageHeader } from '@/components/AppShell';
import { useAuth } from '@/components/AuthProvider';
import { Alert, Badge, Button, Card, Spinner } from '@/components/ui';
import { api, ApiError } from '@/lib/api';
import type { DocumentSummary, EhrSession } from '@/lib/types';

type Patient = { id?: string; gender?: string; birthDate?: string; name?: { given?: string[]; family?: string }[] };

function EhrPanel() {
  const { call } = useAuth();
  const status = useSearchParams().get('status');
  const reason = useSearchParams().get('reason');
  const [session, setSession] = useState<EhrSession | null>(null);
  const [patient, setPatient] = useState<Patient | null>(null);
  const [docs, setDocs] = useState<DocumentSummary[]>([]);
  const [docId, setDocId] = useState('');
  const [message, setMessage] = useState<{ tone: 'info' | 'error'; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      setSession(await call((token) => api.ehrSession(token)));
      setDocs(await call((token) => api.listDocuments(token)));
    } catch (err) {
      setMessage({ tone: 'error', text: err instanceof ApiError ? err.message : 'Could not load EHR status.' });
    }
  }, [call]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
  }, [refresh]);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setMessage(null);
    try {
      await action();
    } catch (err) {
      setMessage({ tone: 'error', text: err instanceof ApiError ? err.message : 'Request failed.' });
    } finally {
      setBusy(false);
    }
  }

  const connect = () =>
    run(async () => {
      const { authorizeUrl } = await call((token) => api.ehrLaunch(token));
      window.location.assign(authorizeUrl); // to the EHR's login + patient picker
    });

  if (!session) return <Spinner />;
  const name = patient?.name?.[0];

  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <Card title="Connection" actions={session.connected ? <Badge tone="ok">Connected</Badge> : <Badge>Not connected</Badge>}>
        {status === 'connected' && <Alert tone="info">EHR authorization complete.</Alert>}
        {status === 'error' && <Alert>EHR authorization failed ({reason ?? 'unknown'}).</Alert>}
        <dl className="mt-3 space-y-2 text-sm">
          <div>
            <dt className="text-xs uppercase tracking-wide text-slate-500">FHIR server</dt>
            <dd className="break-all font-mono text-xs">{session.fhirBaseUrl}</dd>
          </div>
          {session.connected && (
            <>
              <div>
                <dt className="text-xs uppercase tracking-wide text-slate-500">Patient in context</dt>
                <dd className="font-mono text-xs">{session.patientId}</dd>
              </div>
              <div>
                <dt className="text-xs uppercase tracking-wide text-slate-500">Granted scopes</dt>
                <dd className="font-mono text-xs">{session.scope}</dd>
              </div>
            </>
          )}
        </dl>
        <div className="mt-4 flex gap-2">
          {!session.connected ? (
            <Button disabled={busy} onClick={() => void connect()}>
              Connect to EHR sandbox
            </Button>
          ) : (
            <Button
              variant="secondary"
              disabled={busy}
              onClick={() =>
                void run(async () => {
                  await call((token) => api.ehrDisconnect(token));
                  setPatient(null);
                  await refresh();
                })
              }
            >
              Disconnect
            </Button>
          )}
        </div>
        <p className="mt-4 text-xs text-slate-500">
          OAuth 2.0 authorization code flow with PKCE. The EHR access token is kept by the gateway and never sent to
          the browser.
        </p>
      </Card>

      {session.connected && (
        <Card title="Patient & export">
          <Button
            variant="secondary"
            disabled={busy}
            onClick={() => void run(async () => setPatient((await call((token) => api.ehrPatient(token))) as Patient))}
          >
            Load patient from EHR
          </Button>
          {patient && (
            <p className="mt-3 text-sm text-slate-800">
              {[...(name?.given ?? []), name?.family].filter(Boolean).join(' ') || patient.id} &middot; {patient.gender ?? '?'} &middot; born{' '}
              {patient.birthDate ?? '?'}
            </p>
          )}
          <div className="mt-6">
            <label htmlFor="doc" className="block text-xs font-medium text-slate-600">
              Write a document&apos;s lab results to this patient as FHIR Observations
            </label>
            <div className="mt-1 flex gap-2">
              <select
                id="doc"
                value={docId}
                onChange={(e) => setDocId(e.target.value)}
                className="min-w-0 flex-1 rounded-md border border-slate-300 px-2.5 py-1.5 text-sm"
              >
                <option value="">Select a document</option>
                {docs
                  .filter((d) => d.extraction_status === 'succeeded')
                  .map((d) => (
                    <option key={d.id} value={d.id}>
                      {d.filename} ({d.test_count} results)
                    </option>
                  ))}
              </select>
              <Button
                disabled={busy || !docId}
                onClick={() =>
                  void run(async () => {
                    const r = await call((token) => api.ehrExport(token, docId));
                    setMessage({
                      tone: 'info',
                      text: `Sent ${r.submitted} Observations: ${r.created} created, ${r.alreadyPresent} already present.`,
                    });
                  })
                }
              >
                Export
              </Button>
            </div>
          </div>
        </Card>
      )}
      {message && (
        <div className="lg:col-span-2">
          <Alert tone={message.tone}>{message.text}</Alert>
        </div>
      )}
    </div>
  );
}

export default function EhrPage() {
  return (
    <AppShell>
      <PageHeader
        title="EHR integration (SMART on FHIR)"
        subtitle="Connect to the SMART Health IT sandbox (FHIR R4), read the in-context patient, and write lab results back."
      />
      <Suspense fallback={<Spinner />}>
        <EhrPanel />
      </Suspense>
    </AppShell>
  );
}

'use client';

import Link from 'next/link';
import { useCallback, useEffect, useState } from 'react';
import { AppShell, PageHeader } from '@/components/AppShell';
import { useAuth } from '@/components/AuthProvider';
import { Alert, Badge, Button, Card, EmptyState, Spinner } from '@/components/ui';
import { UploadDropzone } from '@/components/UploadDropzone';
import { api, ApiError } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import type { DocumentSummary } from '@/lib/types';

function DocumentsList() {
  const { call, can } = useAuth();
  const [docs, setDocs] = useState<DocumentSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setDocs(await call((token) => api.listDocuments(token)));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not load documents.');
    }
  }, [call]);

  useEffect(() => {
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void load();
  }, [load]);

  return (
    <div className="grid gap-6 lg:grid-cols-3">
      {can('documents:upload') && (
        <Card title="Upload" className="lg:col-span-1">
          <UploadDropzone onUploaded={() => void load()} />
        </Card>
      )}
      <Card
        title="Documents"
        className="lg:col-span-2"
        actions={
          <Button variant="ghost" onClick={() => void load()}>
            Refresh
          </Button>
        }
      >
        {error && <Alert>{error}</Alert>}
        {!docs && !error && <Spinner />}
        {docs && docs.length === 0 && <EmptyState>No documents yet. Upload one of the PDFs in sample-data/.</EmptyState>}
        {docs && docs.length > 0 && (
          <div className="-mx-5 -my-5 overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-sm">
              <thead className="bg-slate-50 text-left text-xs font-medium uppercase tracking-wide text-slate-500">
                <tr>
                  <th className="px-5 py-3">File</th>
                  <th className="px-3 py-3">Pages</th>
                  <th className="px-3 py-3">Lab results</th>
                  <th className="px-3 py-3">Extraction</th>
                  <th className="px-5 py-3">Uploaded</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {docs.map((d) => (
                  <tr key={d.id} className="hover:bg-slate-50">
                    <td className="px-5 py-3">
                      <Link href={`/documents/${d.id}`} className="font-medium text-teal-800 hover:underline">
                        {d.filename}
                      </Link>
                    </td>
                    <td className="px-3 py-3 text-slate-600">{d.page_count}</td>
                    <td className="px-3 py-3 text-slate-600">{d.test_count}</td>
                    <td className="px-3 py-3">
                      {d.extraction_status === 'succeeded' ? <Badge tone="ok">Extracted</Badge> : <Badge tone="warn">Failed</Badge>}
                    </td>
                    <td className="px-5 py-3 text-slate-600">{formatDateTime(d.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}

export default function DocumentsPage() {
  return (
    <AppShell>
      <PageHeader
        title="Documents"
        subtitle="Lab reports and discharge summaries: OCR, structured lab results, FHIR export, and Q&A with citations."
      />
      <DocumentsList />
    </AppShell>
  );
}

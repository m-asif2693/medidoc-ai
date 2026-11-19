'use client';

import Link from 'next/link';
import { useParams, useRouter, useSearchParams } from 'next/navigation';
import { Suspense, useEffect, useState } from 'react';
import { AppShell, PageHeader } from '@/components/AppShell';
import { useAuth } from '@/components/AuthProvider';
import { ChatPanel } from '@/components/ChatPanel';
import { FhirButton } from '@/components/FhirDialog';
import { LabResultsTable } from '@/components/LabResultsTable';
import { Alert, Badge, Button, Card, Spinner } from '@/components/ui';
import { api, ApiError } from '@/lib/api';
import { formatDateTime } from '@/lib/format';
import type { DocumentDetail } from '@/lib/types';

function Meta({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</dt>
      <dd className="mt-0.5 text-sm text-slate-800">{children}</dd>
    </div>
  );
}

function DocumentView() {
  const { id } = useParams<{ id: string }>();
  const citedPage = useSearchParams().get('page');
  const router = useRouter();
  const { call, can } = useAuth();
  const [doc, setDoc] = useState<DocumentDetail | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    call((token) => api.getDocument(token, id))
      .then((d) => !cancelled && setDoc(d))
      .catch((err) => !cancelled && setError(err instanceof ApiError ? err.message : 'Could not load the document.'));
    return () => {
      cancelled = true;
    };
  }, [call, id]);

  async function remove() {
    if (!doc || !confirm(`Delete ${doc.filename} and its index? This cannot be undone.`)) return;
    try {
      await call((token) => api.deleteDocument(token, doc.id));
      router.replace('/documents');
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Delete failed.');
    }
  }

  if (error) return <Alert>{error}</Alert>;
  if (!doc) return <Spinner />;

  const report = doc.extracted;
  return (
    <>
      <PageHeader
        title={doc.filename}
        subtitle={
          <Link href="/documents" className="text-teal-800 hover:underline">
            &larr; All documents
          </Link>
        }
        actions={
          <div className="flex gap-2">
            {report && <FhirButton documentId={doc.id} filename={doc.filename} />}
            {can('documents:delete') && (
              <Button variant="danger" onClick={() => void remove()}>
                Delete
              </Button>
            )}
          </div>
        }
      />
      {citedPage && (
        <div className="mb-4">
          <Alert tone="info">Opened from a citation on page {citedPage} of this document.</Alert>
        </div>
      )}
      <div className="grid gap-6 lg:grid-cols-5">
        <div className="space-y-6 lg:col-span-3">
          <Card>
            <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
              <Meta label="Pages">{doc.page_count}</Meta>
              <Meta label="Report date">{report?.report_date ?? '-'}</Meta>
              <Meta label="Patient ref">
                <span className="font-mono text-xs" title="Keyed pseudonym of the MRN: links documents per patient without exposing the MRN">
                  {report?.patient_ref ?? '-'}
                </span>
              </Meta>
              <Meta label="Uploaded">{formatDateTime(doc.created_at)}</Meta>
              <Meta label="Indexed chunks">{doc.chunk_count}</Meta>
              <Meta label="OCR">{doc.ocr_provider}</Meta>
              <Meta label="Extraction">
                {report ? <Badge tone="ok">Validated</Badge> : <Badge tone="warn">Failed</Badge>}
              </Meta>
            </dl>
          </Card>
          <Card title="Lab results">
            {report ? (
              <LabResultsTable tests={report.tests} />
            ) : (
              <Alert tone="warn">
                Structured extraction failed ({doc.extraction_error ?? 'unknown error'}). The document is still searchable in
                Q&amp;A.
              </Alert>
            )}
          </Card>
        </div>
        <Card title="Ask about this document" className="lg:col-span-2">
          <ChatPanel documentIds={[doc.id]} placeholder="e.g. What was the potassium level?" />
        </Card>
      </div>
    </>
  );
}

export default function DocumentPage() {
  return (
    <AppShell>
      <Suspense fallback={<Spinner />}>
        <DocumentView />
      </Suspense>
    </AppShell>
  );
}

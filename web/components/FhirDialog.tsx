'use client';

import { useRef, useState } from 'react';
import { api, ApiError } from '@/lib/api';
import { useAuth } from './AuthProvider';
import { Alert, Button, Spinner } from './ui';

/** "View FHIR JSON": lazily fetches the R4 Bundle and shows it in a modal dialog. */
export function FhirButton({ documentId, filename }: { documentId: string; filename: string }) {
  const { call } = useAuth();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const [json, setJson] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  async function open() {
    dialogRef.current?.showModal();
    if (json) return;
    setError(null);
    try {
      const bundle = await call((token) => api.getFhir(token, documentId));
      setJson(JSON.stringify(bundle, null, 2));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Could not load the FHIR bundle.');
    }
  }

  function download() {
    if (!json) return;
    const url = URL.createObjectURL(new Blob([json], { type: 'application/fhir+json' }));
    const a = document.createElement('a');
    a.href = url;
    a.download = `${filename.replace(/\.[^.]+$/, '')}.fhir.json`;
    a.click();
    URL.revokeObjectURL(url);
  }

  async function copy() {
    if (!json) return;
    await navigator.clipboard.writeText(json);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  }

  const count = json ? (JSON.parse(json).entry?.length ?? 0) : null;

  return (
    <>
      <Button variant="secondary" onClick={() => void open()}>
        View FHIR JSON
      </Button>
      <dialog
        ref={dialogRef}
        className="m-auto w-full max-w-3xl rounded-lg p-0 shadow-xl backdrop:bg-slate-900/40"
        aria-label="FHIR R4 Bundle"
      >
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3">
          <div>
            <h2 className="text-sm font-semibold text-slate-900">FHIR R4 Bundle</h2>
            <p className="text-xs text-slate-500">
              {count === null ? 'Observations with LOINC codes, UCUM units, reference ranges and interpretation' : `${count} Observation resources`}
            </p>
          </div>
          <div className="flex gap-2">
            <Button variant="secondary" disabled={!json} onClick={() => void copy()}>
              {copied ? 'Copied' : 'Copy'}
            </Button>
            <Button variant="secondary" disabled={!json} onClick={download}>
              Download
            </Button>
            <Button variant="ghost" onClick={() => dialogRef.current?.close()}>
              Close
            </Button>
          </div>
        </div>
        <div className="max-h-[70vh] overflow-auto bg-slate-950 p-4">
          {error && <Alert>{error}</Alert>}
          {!json && !error && <Spinner label="Loading FHIR bundle" />}
          {json && <pre className="font-mono text-xs leading-relaxed text-emerald-200">{json}</pre>}
        </div>
      </dialog>
    </>
  );
}

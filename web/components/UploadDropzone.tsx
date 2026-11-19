'use client';

import { useRef, useState, type DragEvent } from 'react';
import { ApiError, uploadDocument } from '@/lib/api';
import { formatBytes } from '@/lib/format';
import type { UploadResult } from '@/lib/types';
import { useAuth } from './AuthProvider';
import { Alert, Button } from './ui';

const ACCEPT = '.pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg';
const MAX_BYTES = 20 * 1024 * 1024;

type State =
  | { phase: 'idle' }
  | { phase: 'uploading'; file: File; progress: number }
  | { phase: 'processing'; file: File }
  | { phase: 'done'; result: UploadResult }
  | { phase: 'error'; message: string };

export function UploadDropzone({ onUploaded }: { onUploaded: (result: UploadResult) => void }) {
  const { call } = useAuth();
  const inputRef = useRef<HTMLInputElement>(null);
  const abortRef = useRef<(() => void) | null>(null);
  const [state, setState] = useState<State>({ phase: 'idle' });
  const [dragging, setDragging] = useState(false);
  const busy = state.phase === 'uploading' || state.phase === 'processing';

  async function start(file: File) {
    if (!/\.(pdf|png|jpe?g)$/i.test(file.name)) {
      setState({ phase: 'error', message: 'Only PDF, PNG and JPEG files are supported.' });
      return;
    }
    if (file.size > MAX_BYTES) {
      setState({ phase: 'error', message: `File is ${formatBytes(file.size)}; the limit is 20 MB.` });
      return;
    }
    setState({ phase: 'uploading', file, progress: 0 });
    try {
      const result = await call((token) => {
        const upload = uploadDocument(token, file, (progress) =>
          // Bytes sent != done: after 100% the server still OCRs and extracts.
          setState(progress < 1 ? { phase: 'uploading', file, progress } : { phase: 'processing', file }),
        );
        abortRef.current = upload.abort;
        return upload.promise;
      });
      setState({ phase: 'done', result });
      onUploaded(result);
    } catch (err) {
      setState({ phase: 'error', message: err instanceof ApiError ? err.message : 'Upload failed.' });
    } finally {
      abortRef.current = null;
    }
  }

  function onDrop(e: DragEvent) {
    e.preventDefault();
    setDragging(false);
    const file = e.dataTransfer.files[0];
    if (file && !busy) void start(file);
  }

  return (
    <div className="space-y-3">
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={`flex flex-col items-center justify-center rounded-lg border-2 border-dashed px-6 py-10 text-center transition-colors ${
          dragging ? 'border-teal-600 bg-teal-50' : 'border-slate-300 bg-slate-50'
        }`}
      >
        <svg aria-hidden className="mb-3 h-10 w-10 text-slate-400" fill="none" viewBox="0 0 24 24" stroke="currentColor" strokeWidth={1.5}>
          <path strokeLinecap="round" strokeLinejoin="round" d="M12 16.5V3m0 0L7.5 7.5M12 3l4.5 4.5M3.75 15v3.75A2.25 2.25 0 006 21h12a2.25 2.25 0 002.25-2.25V15" />
        </svg>
        <p className="text-sm font-medium text-slate-700">Drag and drop a lab report or discharge summary</p>
        <p className="mt-1 text-xs text-slate-500">PDF, PNG or JPEG, up to 20 MB</p>
        <Button variant="secondary" className="mt-4" disabled={busy} onClick={() => inputRef.current?.click()}>
          Choose file
        </Button>
        <input
          ref={inputRef}
          type="file"
          accept={ACCEPT}
          className="sr-only"
          aria-label="Upload document"
          onChange={(e) => {
            const file = e.target.files?.[0];
            e.target.value = ''; // allow re-selecting the same file
            if (file) void start(file);
          }}
        />
      </div>

      {state.phase === 'uploading' && (
        <div>
          <div className="mb-1 flex justify-between text-xs text-slate-600">
            <span>Uploading {state.file.name}</span>
            <span>{Math.round(state.progress * 100)}%</span>
          </div>
          <div className="h-2 overflow-hidden rounded-full bg-slate-200" role="progressbar" aria-valuenow={Math.round(state.progress * 100)} aria-valuemin={0} aria-valuemax={100}>
            <div className="h-full rounded-full bg-teal-600 transition-all" style={{ width: `${state.progress * 100}%` }} />
          </div>
          <Button variant="ghost" className="mt-1 px-0 text-xs" onClick={() => abortRef.current?.()}>
            Cancel
          </Button>
        </div>
      )}
      {state.phase === 'processing' && (
        <div>
          <div className="mb-1 text-xs text-slate-600">
            Processing {state.file.name}: OCR, lab-result extraction and indexing (this can take ~30 s)
          </div>
          <div className="h-2 overflow-hidden rounded-full bg-slate-200">
            <div className="h-full w-1/3 animate-pulse rounded-full bg-teal-600" />
          </div>
        </div>
      )}
      {state.phase === 'done' && (
        <Alert tone={state.result.duplicate ? 'warn' : 'info'}>
          {state.result.duplicate
            ? `This file was already uploaded as "${state.result.filename}".`
            : `Processed ${state.result.filename}: ${state.result.page_count} pages, ${state.result.test_count} lab results extracted.`}
        </Alert>
      )}
      {state.phase === 'error' && <Alert>{state.message}</Alert>}
    </div>
  );
}

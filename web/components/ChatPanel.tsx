'use client';

import Link from 'next/link';
import { useState, type FormEvent } from 'react';
import { api, ApiError } from '@/lib/api';
import type { ChatResponse, Citation } from '@/lib/types';
import { useAuth } from './AuthProvider';
import { Alert, Button, Spinner } from './ui';

interface Turn {
  id: number;
  question: string;
  response?: ChatResponse;
  error?: string;
}

function CitationChip({ citation, index }: { citation: Citation; index: number }) {
  const [open, setOpen] = useState(false);
  return (
    <li className="rounded-md border border-slate-200 bg-white text-xs">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        aria-expanded={open}
        className="flex w-full items-center gap-2 px-2.5 py-1.5 text-left hover:bg-slate-50"
      >
        <span className="flex h-5 w-5 items-center justify-center rounded bg-teal-100 font-semibold text-teal-800">
          {index + 1}
        </span>
        <span className="truncate font-medium text-slate-700">{citation.filename}</span>
        <span className="shrink-0 text-slate-500">p. {citation.page}</span>
        {citation.quote_verified && (
          <span className="ml-auto shrink-0 text-emerald-700" title="The supporting quote was found verbatim in the source">
            &#10003; verified
          </span>
        )}
      </button>
      {open && (
        <div className="border-t border-slate-200 px-3 py-2">
          <blockquote className="border-l-2 border-teal-500 pl-2 font-mono text-[11px] leading-relaxed text-slate-700">
            {citation.snippet}
          </blockquote>
          <Link href={`/documents/${citation.document_id}?page=${citation.page}`} className="mt-1.5 inline-block text-teal-800 hover:underline">
            Open document (page {citation.page}) &rarr;
          </Link>
        </div>
      )}
    </li>
  );
}

/**
 * Q&A over the documents. Answers come only from retrieved chunks; every answer carries
 * citations (document, page, snippet), or the assistant says it could not find it.
 */
export function ChatPanel({ documentIds, placeholder }: { documentIds?: string[]; placeholder?: string }) {
  const { call } = useAuth();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState('');
  const [busy, setBusy] = useState(false);

  async function ask(e: FormEvent) {
    e.preventDefault();
    const q = question.trim();
    if (!q || busy) return;
    const id = Date.now();
    setTurns((t) => [...t, { id, question: q }]);
    setQuestion('');
    setBusy(true);
    try {
      const response = await call((token) => api.chat(token, q, documentIds));
      setTurns((t) => t.map((turn) => (turn.id === id ? { ...turn, response } : turn)));
    } catch (err) {
      const error =
        err instanceof ApiError && err.status === 429
          ? 'You are asking too quickly. Please wait a moment.'
          : err instanceof ApiError
            ? err.message
            : 'Request failed.';
      setTurns((t) => t.map((turn) => (turn.id === id ? { ...turn, error } : turn)));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col gap-4">
      {turns.length === 0 && (
        <p className="text-sm text-slate-500">
          Ask about values, flags, reference ranges, medications or follow-up. Try:{' '}
          <em>&quot;What was the hemoglobin value?&quot;</em>
        </p>
      )}
      <ol className="flex flex-col gap-4" aria-live="polite">
        {turns.map((turn) => (
          <li key={turn.id} className="space-y-2">
            <div className="ml-8 rounded-lg bg-teal-700 px-3 py-2 text-sm text-white">{turn.question}</div>
            {!turn.response && !turn.error && <Spinner label="Searching documents" />}
            {turn.error && <Alert>{turn.error}</Alert>}
            {turn.response && (
              <div className="mr-8 space-y-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2">
                <p className={`text-sm ${turn.response.found ? 'text-slate-900' : 'italic text-slate-600'}`}>
                  {turn.response.answer}
                </p>
                {turn.response.citations.length > 0 && (
                  <ul className="space-y-1.5" aria-label="Citations">
                    {turn.response.citations.map((c, i) => (
                      <CitationChip key={`${c.document_id}-${c.page}-${i}`} citation={c} index={i} />
                    ))}
                  </ul>
                )}
              </div>
            )}
          </li>
        ))}
      </ol>
      <form onSubmit={ask} className="flex gap-2">
        <label htmlFor="question" className="sr-only">
          Question
        </label>
        <input
          id="question"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          maxLength={2000}
          placeholder={placeholder ?? 'Ask a question about the documents'}
          className="min-w-0 flex-1 rounded-md border border-slate-300 px-3 py-2 text-sm shadow-sm focus:border-teal-600"
        />
        <Button type="submit" disabled={busy || !question.trim()}>
          Ask
        </Button>
      </form>
      <p className="text-[11px] text-slate-500">
        Answers are generated only from the cited documents and are not medical advice. Identifiers are redacted before
        any text reaches the language model.
      </p>
    </div>
  );
}

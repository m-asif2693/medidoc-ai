'use client';

import { useEffect, useState } from 'react';
import { AppShell, PageHeader } from '@/components/AppShell';
import { useAuth } from '@/components/AuthProvider';
import { ChatPanel } from '@/components/ChatPanel';
import { Card } from '@/components/ui';
import { api } from '@/lib/api';
import type { DocumentSummary } from '@/lib/types';

function ScopedChat() {
  const { call } = useAuth();
  const [docs, setDocs] = useState<DocumentSummary[]>([]);
  const [selected, setSelected] = useState<string[]>([]);

  useEffect(() => {
    call((token) => api.listDocuments(token))
      .then(setDocs)
      .catch(() => setDocs([]));
  }, [call]);

  const toggle = (id: string) =>
    setSelected((s) => (s.includes(id) ? s.filter((x) => x !== id) : [...s, id]));

  return (
    <div className="grid gap-6 lg:grid-cols-4">
      <Card title="Search in" className="lg:col-span-1">
        <p className="mb-3 text-xs text-slate-500">
          {selected.length === 0 ? 'All documents' : `${selected.length} selected`}
        </p>
        <ul className="space-y-1.5">
          {docs.map((d) => (
            <li key={d.id}>
              <label className="flex cursor-pointer items-start gap-2 text-sm text-slate-700">
                <input
                  type="checkbox"
                  checked={selected.includes(d.id)}
                  onChange={() => toggle(d.id)}
                  className="mt-0.5 accent-teal-700"
                />
                <span className="break-all">{d.filename}</span>
              </label>
            </li>
          ))}
        </ul>
      </Card>
      <Card title="Ask" className="lg:col-span-3">
        {/* key: reset the conversation when the scope changes */}
        <ChatPanel key={selected.join(',')} documentIds={selected} />
      </Card>
    </div>
  );
}

export default function ChatPage() {
  return (
    <AppShell>
      <PageHeader
        title="Ask your documents"
        subtitle="Hybrid retrieval (vector + keyword, fused with RRF). Every answer cites document and page."
      />
      <ScopedChat />
    </AppShell>
  );
}

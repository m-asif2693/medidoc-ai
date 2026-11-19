import { formatValue } from '@/lib/format';
import type { Flag, LabResult } from '@/lib/types';
import { Badge, EmptyState } from './ui';

function FlagBadge({ flag }: { flag: Flag }) {
  if (flag === 'H') return <Badge tone="high" title="Above reference range">&#9650; High</Badge>;
  if (flag === 'L') return <Badge tone="low" title="Below reference range">&#9660; Low</Badge>;
  return <Badge>Normal</Badge>;
}

export function LabResultsTable({ tests }: { tests: LabResult[] }) {
  if (tests.length === 0) return <EmptyState>No lab results were found in this document.</EmptyState>;
  const abnormal = tests.filter((t) => t.flag !== 'normal').length;
  return (
    <div>
      <p className="mb-3 text-xs text-slate-500">
        {tests.length} results, {abnormal} outside the reference range. LOINC codes come from a curated table, never
        from the model; &quot;-&quot; means the test isn&apos;t in the table.
      </p>
      <div className="-mx-5 overflow-x-auto">
        <table className="min-w-full divide-y divide-slate-200 text-sm">
          <thead className="bg-slate-50 text-left text-xs font-medium uppercase tracking-wide text-slate-500">
            <tr>
              <th className="px-5 py-2.5">Test</th>
              <th className="px-3 py-2.5 text-right">Result</th>
              <th className="px-3 py-2.5">Unit</th>
              <th className="px-3 py-2.5">Reference</th>
              <th className="px-3 py-2.5">Flag</th>
              <th className="px-5 py-2.5">LOINC</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {tests.map((t, i) => {
              const tint = t.flag === 'H' ? 'bg-red-50/60' : t.flag === 'L' ? 'bg-sky-50/60' : '';
              return (
                <tr key={`${t.test_name}-${i}`} className={tint}>
                  <td className="px-5 py-2.5 font-medium text-slate-800">{t.test_name}</td>
                  <td className={`px-3 py-2.5 text-right tabular-nums ${t.flag !== 'normal' ? 'font-semibold' : ''}`}>
                    {formatValue(t.value)}
                  </td>
                  <td className="px-3 py-2.5 text-slate-600">{t.unit ?? '-'}</td>
                  <td className="px-3 py-2.5 text-slate-600">{t.reference_range ?? '-'}</td>
                  <td className="px-3 py-2.5">
                    <FlagBadge flag={t.flag} />
                  </td>
                  <td className="px-5 py-2.5">
                    {t.loinc_code ? (
                      <a
                        href={`https://loinc.org/${t.loinc_code}`}
                        target="_blank"
                        rel="noreferrer"
                        className="font-mono text-xs text-teal-800 hover:underline"
                      >
                        {t.loinc_code}
                      </a>
                    ) : (
                      <span className="text-slate-400">-</span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/**
 * Typed client for the gateway. The browser talks ONLY to the gateway; it never sees
 * the AI service, the database or the EHR tokens.
 */
import type {
  AuditPage,
  ChatResponse,
  DocumentDetail,
  DocumentSummary,
  EhrSession,
  Session,
  UploadResult,
  User,
} from './types';

export const GATEWAY_URL = process.env.NEXT_PUBLIC_GATEWAY_URL ?? 'http://localhost:4000';

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function parseError(res: Response): Promise<ApiError> {
  let detail = res.statusText || 'Request failed';
  try {
    const body = await res.json();
    if (typeof body?.detail === 'string') detail = body.detail;
  } catch {
    /* non-JSON error body */
  }
  return new ApiError(res.status, detail);
}

async function request<T>(
  path: string,
  token: string | null,
  init: { method?: string; body?: unknown } = {},
): Promise<T> {
  const res = await fetch(`${GATEWAY_URL}${path}`, {
    method: init.method ?? 'GET',
    headers: {
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(init.body !== undefined ? { 'Content-Type': 'application/json' } : {}),
    },
    body: init.body !== undefined ? JSON.stringify(init.body) : undefined,
    cache: 'no-store',
  });
  if (!res.ok) throw await parseError(res);
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

export const api = {
  login: (email: string, password: string) =>
    request<Session>('/auth/login', null, { method: 'POST', body: { email, password } }),
  me: (token: string) => request<{ user: User; permissions: string[] }>('/auth/me', token),

  listDocuments: (token: string) => request<DocumentSummary[]>('/documents?limit=200', token),
  getDocument: (token: string, id: string) => request<DocumentDetail>(`/documents/${id}`, token),
  getFhir: (token: string, id: string) => request<Record<string, unknown>>(`/documents/${id}/fhir`, token),
  deleteDocument: (token: string, id: string) => request<void>(`/documents/${id}`, token, { method: 'DELETE' }),

  chat: (token: string, question: string, documentIds?: string[]) =>
    request<ChatResponse>('/chat', token, {
      method: 'POST',
      body: { question, ...(documentIds?.length ? { document_ids: documentIds } : {}) },
    }),

  auditLogs: (token: string, params: { limit: number; offset: number; user_id?: string; action?: string }) => {
    const query = new URLSearchParams(
      Object.entries(params)
        .filter(([, v]) => v !== undefined && v !== '')
        .map(([k, v]) => [k, String(v)]),
    );
    return request<AuditPage>(`/audit-logs?${query}`, token);
  },

  ehrSession: (token: string) => request<EhrSession>('/fhir/session', token),
  ehrLaunch: (token: string) => request<{ authorizeUrl: string }>('/fhir/launch', token),
  ehrDisconnect: (token: string) => request<void>('/fhir/session', token, { method: 'DELETE' }),
  ehrPatient: (token: string) => request<Record<string, unknown>>('/fhir/patient', token),
  ehrExport: (token: string, documentId: string) =>
    request<{ patientId: string; submitted: number; created: number; alreadyPresent: number }>(
      '/fhir/observations',
      token,
      { method: 'POST', body: { document_id: documentId } },
    ),
};

/**
 * Upload with progress. fetch() has no upload-progress events, so this uses XHR.
 * The multipart body is streamed by the gateway straight to the AI service.
 */
export function uploadDocument(
  token: string,
  file: File,
  onProgress: (fraction: number) => void,
): { promise: Promise<UploadResult>; abort: () => void } {
  const xhr = new XMLHttpRequest();
  const promise = new Promise<UploadResult>((resolve, reject) => {
    xhr.open('POST', `${GATEWAY_URL}/documents`);
    xhr.setRequestHeader('Authorization', `Bearer ${token}`);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded / e.total);
    };
    xhr.onload = () => {
      let body: unknown = null;
      try {
        body = JSON.parse(xhr.responseText);
      } catch {
        /* ignore */
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve(body as UploadResult);
      } else {
        const detail = (body as { detail?: unknown } | null)?.detail;
        reject(new ApiError(xhr.status, typeof detail === 'string' ? detail : 'Upload failed'));
      }
    };
    xhr.onerror = () => reject(new ApiError(0, 'Network error: is the gateway running?'));
    xhr.onabort = () => reject(new ApiError(0, 'Upload cancelled'));
    const form = new FormData();
    form.append('file', file);
    xhr.send(form);
  });
  return { promise, abort: () => xhr.abort() };
}

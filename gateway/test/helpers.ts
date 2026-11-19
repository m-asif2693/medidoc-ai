import request from 'supertest';
import { vi } from 'vitest';
import { AiServiceClient } from '../src/aiClient.js';
import { createApp } from '../src/app.js';
import { MemoryAuditStore } from '../src/audit.js';
import { TokenService } from '../src/auth/tokens.js';
import { UserStore } from '../src/auth/users.js';
import { loadConfig } from '../src/config.js';
import { silentLogger } from '../src/logger.js';
import { SmartClient, SmartStateStore } from '../src/smart.js';

export const PASSWORDS = { clinician: 'clinician-pass-123', admin: 'admin-pass-123' };
export const JWT_SECRET = 'test-jwt-secret-0123456789-abcdefghijklmnop';
export const INTERNAL_TOKEN = 'test-internal-token-0123456789-abcdefghijkl';

export const config = loadConfig({
  NODE_ENV: 'test',
  DATABASE_URL: 'postgres://unused-in-tests',
  JWT_SECRET,
  INTERNAL_API_TOKEN: INTERNAL_TOKEN,
  DEMO_CLINICIAN_PASSWORD: PASSWORDS.clinician,
  DEMO_ADMIN_PASSWORD: PASSWORDS.admin,
  AI_SERVICE_URL: 'http://ai.internal:8000',
  SMART_FHIR_BASE_URL: 'https://ehr.example/fhir',
  SMART_REDIRECT_URI: 'http://localhost:4000/fhir/callback',
  SMART_APP_REDIRECT: 'http://localhost:3000/ehr',
  WEB_ORIGIN: 'http://localhost:3000',
});

export type FetchMock = ReturnType<typeof vi.fn<(input: string | URL | Request, init?: RequestInit) => Promise<Response>>>;

export function json(body: unknown, status = 200, contentType = 'application/json'): Response {
  return new Response(status === 204 ? null : JSON.stringify(body), {
    status,
    headers: { 'content-type': contentType },
  });
}

/** Full app with in-memory audit store and mocked fetch for the AI service and the EHR. */
export async function buildTestApp() {
  const audit = new MemoryAuditStore();
  const aiFetch: FetchMock = vi.fn(async () => json({ ok: true }));
  const smartFetch: FetchMock = vi.fn(async () => json({}, 500));
  const smartState = new SmartStateStore();
  const tokens = new TokenService(JWT_SECRET, 3600);
  const app = createApp({
    config,
    logger: silentLogger,
    users: await UserStore.seed(PASSWORDS),
    tokens,
    audit,
    ai: new AiServiceClient(config.AI_SERVICE_URL, INTERNAL_TOKEN, aiFetch as unknown as typeof fetch),
    smart: new SmartClient(
      {
        fhirBaseUrl: config.SMART_FHIR_BASE_URL,
        clientId: config.SMART_CLIENT_ID,
        redirectUri: config.SMART_REDIRECT_URI,
        scopes: config.SMART_SCOPES,
      },
      smartFetch as unknown as typeof fetch,
    ),
    smartState,
  });

  async function login(role: 'clinician' | 'admin'): Promise<string> {
    const res = await request(app)
      .post('/auth/login')
      .send({ email: `${role}@medidoc.test`, password: PASSWORDS[role] });
    if (res.status !== 200) throw new Error(`login failed: ${res.status}`);
    return res.body.token as string;
  }

  return { app, audit, aiFetch, smartFetch, smartState, tokens, login };
}

/** Headers of the n-th call to a fetch mock, as a plain object. */
export function callHeaders(mock: FetchMock, n = 0): Record<string, string> {
  const init = mock.mock.calls[n]?.[1];
  return Object.fromEntries(new Headers(init?.headers).entries());
}

export function callUrl(mock: FetchMock, n = 0): string {
  return String(mock.mock.calls[n]?.[0]);
}

export async function readBody(body: unknown): Promise<Buffer> {
  if (body == null) return Buffer.alloc(0);
  if (typeof body === 'string') return Buffer.from(body);
  const chunks: Buffer[] = [];
  for await (const chunk of body as AsyncIterable<Uint8Array>) chunks.push(Buffer.from(chunk));
  return Buffer.concat(chunks);
}

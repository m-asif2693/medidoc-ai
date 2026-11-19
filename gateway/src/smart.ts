/**
 * SMART on FHIR (R4) client: OAuth 2.0 Authorization Code flow with PKCE.
 *
 *   1. GET /fhir/launch (clinician, JWT)
 *        discover endpoints from {fhirBase}/.well-known/smart-configuration
 *        create PKCE verifier + S256 challenge and a random one-time `state`
 *        remember {state -> user, verifier} server-side (10 min TTL)
 *        return the EHR's authorize URL; the browser navigates there
 *   2. The clinician signs in to the EHR and picks a patient
 *   3. GET /fhir/callback?code&state (browser redirect from the EHR)
 *        consume `state` (single use; ties the callback to the user who started it)
 *        POST token endpoint: code + code_verifier -> access_token + patient context
 *        keep the token server-side (never sent to the browser), redirect to the app
 *   4. GET /fhir/patient           -> read the in-context Patient from the EHR
 *      POST /fhir/observations     -> export a document's lab results to the EHR as
 *                                     Observations (FHIR transaction Bundle)
 *
 * PKCE (RFC 7636) protects the code exchange for a public client with no client
 * secret: an intercepted authorization code is useless without the verifier.
 */
import { createHash, randomBytes } from 'node:crypto';
import { z } from 'zod';

// --- PKCE ---------------------------------------------------------------------

export function pkceChallenge(verifier: string): string {
  return createHash('sha256').update(verifier).digest('base64url');
}

export function createPkcePair(): { verifier: string; challenge: string } {
  const verifier = randomBytes(32).toString('base64url'); // 43 chars, within RFC 43-128
  return { verifier, challenge: pkceChallenge(verifier) };
}

// --- protocol types -------------------------------------------------------------

const smartConfigurationSchema = z.object({
  authorization_endpoint: z.url(),
  token_endpoint: z.url(),
  code_challenge_methods_supported: z.array(z.string()).optional(),
});
export type SmartConfiguration = z.infer<typeof smartConfigurationSchema>;

const tokenResponseSchema = z.object({
  access_token: z.string().min(1),
  token_type: z.string(),
  expires_in: z.number().optional(),
  scope: z.string().optional(),
  patient: z.string().optional(), // launch context: the patient the clinician picked
  id_token: z.string().optional(),
  refresh_token: z.string().optional(),
});
export type TokenResponse = z.infer<typeof tokenResponseSchema>;

export interface SmartSession {
  userId: string;
  accessToken: string;
  patientId: string;
  scope: string;
  expiresAt: number; // epoch ms
}

type FhirResource = { resourceType: string; [key: string]: unknown };

export class SmartError extends Error {}

// --- client ---------------------------------------------------------------------

export interface SmartClientConfig {
  fhirBaseUrl: string;
  clientId: string;
  redirectUri: string;
  scopes: string;
}

export class SmartClient {
  private discovered?: SmartConfiguration;

  constructor(
    readonly config: SmartClientConfig,
    private readonly fetchImpl: typeof fetch = fetch,
  ) {}

  async discover(): Promise<SmartConfiguration> {
    if (this.discovered) return this.discovered;
    const url = `${this.config.fhirBaseUrl.replace(/\/$/, '')}/.well-known/smart-configuration`;
    const res = await this.fetchImpl(url, {
      headers: { accept: 'application/json' },
      signal: AbortSignal.timeout(10_000),
    });
    if (!res.ok) throw new SmartError(`SMART discovery failed (${res.status})`);
    const conf = smartConfigurationSchema.parse(await res.json());
    if (conf.code_challenge_methods_supported && !conf.code_challenge_methods_supported.includes('S256')) {
      throw new SmartError('EHR does not support PKCE S256');
    }
    this.discovered = conf;
    return conf;
  }

  buildAuthorizeUrl(conf: SmartConfiguration, state: string, codeChallenge: string): string {
    const url = new URL(conf.authorization_endpoint);
    url.search = new URLSearchParams({
      response_type: 'code',
      client_id: this.config.clientId,
      redirect_uri: this.config.redirectUri,
      scope: this.config.scopes,
      state,
      aud: this.config.fhirBaseUrl, // SMART: which FHIR server the token is for
      code_challenge: codeChallenge,
      code_challenge_method: 'S256',
    }).toString();
    return url.toString();
  }

  async exchangeCode(conf: SmartConfiguration, code: string, verifier: string): Promise<TokenResponse> {
    const res = await this.fetchImpl(conf.token_endpoint, {
      method: 'POST',
      headers: { 'content-type': 'application/x-www-form-urlencoded', accept: 'application/json' },
      body: new URLSearchParams({
        grant_type: 'authorization_code',
        code,
        redirect_uri: this.config.redirectUri,
        client_id: this.config.clientId,
        code_verifier: verifier,
      }).toString(),
      signal: AbortSignal.timeout(10_000),
    });
    if (!res.ok) throw new SmartError(`token exchange failed (${res.status})`);
    return tokenResponseSchema.parse(await res.json());
  }

  async fetchPatient(session: SmartSession): Promise<FhirResource> {
    return this.fhir(session, 'GET', `Patient/${encodeURIComponent(session.patientId)}`);
  }

  /** POST a transaction Bundle creating the Observations against the EHR patient. */
  async postObservations(session: SmartSession, collection: FhirResource): Promise<FhirResource> {
    return this.fhir(session, 'POST', '', toTransactionBundle(collection, session.patientId));
  }

  private async fhir(
    session: SmartSession,
    method: 'GET' | 'POST',
    path: string,
    body?: FhirResource,
  ): Promise<FhirResource> {
    const base = this.config.fhirBaseUrl.replace(/\/$/, '');
    const res = await this.fetchImpl(path ? `${base}/${path}` : base, {
      method,
      headers: {
        authorization: `Bearer ${session.accessToken}`,
        accept: 'application/fhir+json',
        ...(body ? { 'content-type': 'application/fhir+json' } : {}),
      },
      ...(body ? { body: JSON.stringify(body) } : {}),
      signal: AbortSignal.timeout(15_000),
    });
    if (!res.ok) throw new SmartError(`FHIR ${method} ${path || '/'} failed (${res.status})`);
    return (await res.json()) as FhirResource;
  }
}

/**
 * Turn our export Bundle (type "collection", subject = pseudonymous identifier) into
 * a FHIR transaction for the EHR:
 *  - subject becomes a literal reference to the EHR's in-context Patient;
 *  - resource ids are dropped (the server assigns ids on create);
 *  - each entry is a *conditional create* keyed on our business identifier, so
 *    re-exporting the same document does not create duplicate Observations.
 */
export function toTransactionBundle(collection: FhirResource, patientId: string): FhirResource {
  const entries = (collection.entry as { fullUrl?: string; resource: FhirResource }[] | undefined) ?? [];
  return {
    resourceType: 'Bundle',
    type: 'transaction',
    entry: entries.map(({ fullUrl, resource }) => {
      const { id: _id, subject: _subject, ...rest } = resource;
      const identifier = (rest.identifier as { system: string; value: string }[] | undefined)?.[0];
      return {
        ...(fullUrl ? { fullUrl } : {}),
        resource: { ...rest, subject: { reference: `Patient/${patientId}` } },
        request: {
          method: 'POST',
          url: 'Observation',
          ...(identifier ? { ifNoneExist: `identifier=${identifier.system}|${identifier.value}` } : {}),
        },
      };
    }),
  };
}

// --- server-side state --------------------------------------------------------------

interface PendingAuthorization {
  userId: string;
  role: string;
  verifier: string;
  createdAt: number;
}

/**
 * In-memory store for pending authorizations (state -> verifier) and EHR sessions.
 * Production: Redis/DynamoDB with TTLs, so it survives restarts and works across
 * several gateway tasks; EHR tokens encrypted at rest (KMS).
 */
export class SmartStateStore {
  private readonly pending = new Map<string, PendingAuthorization>();
  private readonly sessions = new Map<string, SmartSession>();

  constructor(
    private readonly ttlMs = 10 * 60_000,
    private readonly now: () => number = Date.now,
  ) {}

  createState(user: { userId: string; role: string }, verifier: string): string {
    this.sweep();
    const state = randomBytes(24).toString('base64url');
    this.pending.set(state, { ...user, verifier, createdAt: this.now() });
    return state;
  }

  /** Single use: the entry is deleted whether or not it is still valid. */
  consumeState(state: string): PendingAuthorization | null {
    const entry = this.pending.get(state);
    this.pending.delete(state);
    if (!entry || this.now() - entry.createdAt > this.ttlMs) return null;
    return entry;
  }

  saveSession(session: SmartSession): void {
    this.sessions.set(session.userId, session);
  }

  getSession(userId: string): SmartSession | null {
    const session = this.sessions.get(userId);
    if (!session) return null;
    if (session.expiresAt <= this.now()) {
      this.sessions.delete(userId);
      return null;
    }
    return session;
  }

  clearSession(userId: string): void {
    this.sessions.delete(userId);
  }

  private sweep(): void {
    for (const [state, entry] of this.pending) {
      if (this.now() - entry.createdAt > this.ttlMs) this.pending.delete(state);
    }
  }
}

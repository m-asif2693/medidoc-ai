import request from 'supertest';
import { describe, expect, it } from 'vitest';
import { createPkcePair, pkceChallenge, SmartStateStore, toTransactionBundle } from '../src/smart.js';
import { buildTestApp, callUrl, json, readBody } from './helpers.js';

const DOC = '6f1c2d3e-4a5b-4c6d-8e7f-001122334455';
const SMART_CONFIG = {
  authorization_endpoint: 'https://ehr.example/auth/authorize',
  token_endpoint: 'https://ehr.example/auth/token',
  code_challenge_methods_supported: ['S256'],
};
const COLLECTION = {
  resourceType: 'Bundle',
  type: 'collection',
  entry: [
    {
      fullUrl: 'urn:uuid:11111111-1111-4111-8111-111111111111',
      resource: {
        resourceType: 'Observation',
        id: '11111111-1111-4111-8111-111111111111',
        identifier: [{ system: 'urn:medidoc:observation', value: `${DOC}/0` }],
        status: 'final',
        code: { coding: [{ system: 'http://loinc.org', code: '718-7' }], text: 'Hemoglobin' },
        subject: { identifier: { system: 'urn:medidoc:patient-ref', value: 'pt_0123456789abcdef' } },
        valueQuantity: { value: 11.2, unit: 'g/dL' },
      },
    },
  ],
};

describe('PKCE (RFC 7636)', () => {
  it('matches the RFC 7636 Appendix B test vector', () => {
    expect(pkceChallenge('dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk')).toBe(
      'E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM',
    );
  });

  it('generates high-entropy verifiers within the allowed length', () => {
    const a = createPkcePair();
    const b = createPkcePair();
    expect(a.verifier).toMatch(/^[A-Za-z0-9_-]{43,128}$/);
    expect(a.verifier).not.toBe(b.verifier);
    expect(a.challenge).toBe(pkceChallenge(a.verifier));
  });
});

describe('state store', () => {
  it('state is single-use and expires', () => {
    let now = 0;
    const store = new SmartStateStore(1000, () => now);
    const user = { userId: 'u1', role: 'clinician' };
    const s1 = store.createState(user, 'v1');
    expect(store.consumeState(s1)?.verifier).toBe('v1');
    expect(store.consumeState(s1)).toBeNull(); // replay rejected

    const s2 = store.createState(user, 'v2');
    now = 2000;
    expect(store.consumeState(s2)).toBeNull(); // expired
  });
});

describe('toTransactionBundle', () => {
  it('re-targets Observations at the EHR patient with idempotent conditional creates', () => {
    const tx = toTransactionBundle(COLLECTION, 'smart-1288992') as unknown as {
      type: string;
      entry: { resource: Record<string, unknown>; request: Record<string, string> }[];
    };
    expect(tx.type).toBe('transaction');
    const [entry] = tx.entry;
    expect(entry!.resource.subject).toEqual({ reference: 'Patient/smart-1288992' });
    expect(entry!.resource.id).toBeUndefined(); // server assigns ids on create
    expect(entry!.request).toEqual({
      method: 'POST',
      url: 'Observation',
      ifNoneExist: `identifier=urn:medidoc:observation|${DOC}/0`,
    });
  });
});

describe('SMART on FHIR authorization code + PKCE flow', () => {
  it('launch -> callback -> session -> read Patient -> write Observations', async () => {
    const { app, aiFetch, smartFetch, audit, login } = await buildTestApp();
    const token = await login('clinician');
    let tokenRequest = new URLSearchParams();
    let transaction: Record<string, unknown> = {};
    smartFetch.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.endsWith('/.well-known/smart-configuration')) return json(SMART_CONFIG);
      if (url === SMART_CONFIG.token_endpoint) {
        tokenRequest = new URLSearchParams((await readBody(init?.body)).toString());
        return json({
          access_token: 'ehr-access-token',
          token_type: 'Bearer',
          expires_in: 3600,
          scope: 'launch/patient patient/Patient.read patient/Observation.write',
          patient: 'smart-1288992',
        });
      }
      if (url === 'https://ehr.example/fhir/Patient/smart-1288992') {
        return json({ resourceType: 'Patient', id: 'smart-1288992' }, 200, 'application/fhir+json');
      }
      if (url === 'https://ehr.example/fhir' && init?.method === 'POST') {
        transaction = JSON.parse((await readBody(init.body)).toString());
        return json({ resourceType: 'Bundle', type: 'transaction-response', entry: [{ response: { status: '201 Created' } }] });
      }
      return json({}, 404);
    });

    // 1. launch: authorize URL with PKCE challenge and state
    const launch = await request(app).get('/fhir/launch').set('Authorization', `Bearer ${token}`);
    expect(launch.status).toBe(200);
    const authorize = new URL(launch.body.authorizeUrl);
    expect(authorize.origin + authorize.pathname).toBe(SMART_CONFIG.authorization_endpoint);
    const params = Object.fromEntries(authorize.searchParams);
    expect(params).toMatchObject({
      response_type: 'code',
      client_id: 'medidoc-demo',
      redirect_uri: 'http://localhost:4000/fhir/callback',
      aud: 'https://ehr.example/fhir',
      code_challenge_method: 'S256',
    });
    expect(params.scope).toContain('patient/Observation.write');

    // 2. callback: code exchanged with the matching verifier; redirected to the app
    const callback = await request(app).get('/fhir/callback').query({ code: 'auth-code-xyz', state: params.state });
    expect(callback.status).toBe(303);
    expect(callback.headers.location).toBe('http://localhost:3000/ehr?status=connected');
    expect(tokenRequest.get('grant_type')).toBe('authorization_code');
    expect(tokenRequest.get('code')).toBe('auth-code-xyz');
    expect(pkceChallenge(tokenRequest.get('code_verifier')!)).toBe(params.code_challenge);

    // replaying the same state is rejected
    const replay = await request(app).get('/fhir/callback').query({ code: 'auth-code-xyz', state: params.state });
    expect(replay.headers.location).toBe('http://localhost:3000/ehr?status=error&reason=invalid_state');

    // 3. session: the EHR token stays server-side
    const session = await request(app).get('/fhir/session').set('Authorization', `Bearer ${token}`);
    expect(session.body).toMatchObject({ connected: true, patientId: 'smart-1288992' });
    expect(JSON.stringify(session.body)).not.toContain('ehr-access-token');

    // 4a. read the in-context Patient
    const patient = await request(app).get('/fhir/patient').set('Authorization', `Bearer ${token}`);
    expect(patient.status).toBe(200);
    expect(patient.body).toEqual({ resourceType: 'Patient', id: 'smart-1288992' });

    // 4b. export a document's Observations to the EHR
    aiFetch.mockResolvedValue(json(COLLECTION, 200, 'application/fhir+json'));
    const exported = await request(app)
      .post('/fhir/observations')
      .set('Authorization', `Bearer ${token}`)
      .send({ document_id: DOC });
    expect(exported.status).toBe(200);
    expect(exported.body).toEqual({ patientId: 'smart-1288992', submitted: 1, created: 1, alreadyPresent: 0 });
    expect(callUrl(aiFetch)).toBe(`http://ai.internal:8000/documents/${DOC}/fhir`);
    const sent = transaction as { entry: { resource: { subject: unknown } }[] };
    expect(sent.entry[0]!.resource.subject).toEqual({ reference: 'Patient/smart-1288992' });

    expect(audit.entries.map((e) => [e.action, e.statusCode])).toEqual(
      expect.arrayContaining([
        ['ehr.launch', 200],
        ['ehr.connect', 200],
        ['ehr.connect', 400],
        ['ehr.patient.read', 200],
        ['ehr.observations.write', 200],
      ]),
    );
  });

  it('rejects callbacks with an unknown state', async () => {
    const { app, smartFetch } = await buildTestApp();
    const res = await request(app).get('/fhir/callback').query({ code: 'x', state: 'forged' });
    expect(res.status).toBe(303);
    expect(res.headers.location).toContain('status=error');
    expect(smartFetch).not.toHaveBeenCalled(); // no token exchange attempted
  });

  it('requires an EHR session before reading Patient data', async () => {
    const { app, login } = await buildTestApp();
    const res = await request(app).get('/fhir/patient').set('Authorization', `Bearer ${await login('clinician')}`);
    expect(res.status).toBe(409);
  });
});

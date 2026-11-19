import request from 'supertest';
import { describe, expect, it } from 'vitest';
import { buildTestApp, callHeaders, callUrl, INTERNAL_TOKEN, json, readBody } from './helpers.js';

const DOC = '6f1c2d3e-4a5b-4c6d-8e7f-001122334455';

describe('forwarding to the AI service', () => {
  it('forwards the verified identity, internal token and request id, and relays the response', async () => {
    const { app, aiFetch, login } = await buildTestApp();
    aiFetch.mockResolvedValue(json({ id: DOC, filename: 'a.pdf' }));
    const res = await request(app)
      .get(`/documents/${DOC}`)
      .set('Authorization', `Bearer ${await login('clinician')}`)
      .set('X-Request-Id', 'trace-123')
      // a client trying to impersonate someone else is ignored
      .set('X-User-Id', 'u-admin-1');

    expect(res.status).toBe(200);
    expect(res.body).toEqual({ id: DOC, filename: 'a.pdf' });
    expect(res.headers['x-request-id']).toBe('trace-123');
    expect(callUrl(aiFetch)).toBe(`http://ai.internal:8000/documents/${DOC}`);
    const headers = callHeaders(aiFetch);
    expect(headers['x-internal-token']).toBe(INTERNAL_TOKEN);
    expect(headers['x-user-id']).toBe('u-clinician-1'); // from the JWT, not the client header
    expect(headers['x-user-role']).toBe('clinician');
    expect(headers['x-request-id']).toBe('trace-123');
    expect(headers['x-forwarded-for']).toBe('127.0.0.1');
  });

  it('relays upstream status codes and FHIR content type', async () => {
    const { app, aiFetch, login } = await buildTestApp();
    const token = await login('clinician');
    aiFetch.mockResolvedValueOnce(json({ resourceType: 'Bundle', type: 'collection', entry: [] }, 200, 'application/fhir+json'));
    const fhir = await request(app).get(`/documents/${DOC}/fhir`).set('Authorization', `Bearer ${token}`);
    expect(fhir.status).toBe(200);
    expect(fhir.headers['content-type']).toContain('application/fhir+json');

    aiFetch.mockResolvedValueOnce(json({ detail: 'Document not found.' }, 404));
    const missing = await request(app).get(`/documents/${DOC}`).set('Authorization', `Bearer ${token}`);
    expect(missing.status).toBe(404);
    expect(missing.body.detail).toBe('Document not found.');
  });

  it('validates path and query params before calling upstream', async () => {
    const { app, aiFetch, login } = await buildTestApp();
    const token = await login('clinician');
    expect((await request(app).get('/documents/not-a-uuid').set('Authorization', `Bearer ${token}`)).status).toBe(400);
    expect((await request(app).get('/documents').query({ limit: 0 }).set('Authorization', `Bearer ${token}`)).status).toBe(400);
    expect(aiFetch).not.toHaveBeenCalled();

    aiFetch.mockResolvedValue(json([]));
    await request(app).get('/documents').query({ limit: '25' }).set('Authorization', `Bearer ${token}`);
    expect(callUrl(aiFetch)).toBe('http://ai.internal:8000/documents?limit=25&offset=0');
  });

  it('returns 502 when the AI service is unreachable', async () => {
    const { app, aiFetch, login } = await buildTestApp();
    aiFetch.mockRejectedValue(new TypeError('fetch failed'));
    const res = await request(app).get('/documents').set('Authorization', `Bearer ${await login('clinician')}`);
    expect(res.status).toBe(502);
    expect(res.body.detail).toBe('AI service unavailable');
  });
});

describe('POST /chat', () => {
  it.each([
    [{}],
    [{ question: '   ' }],
    [{ question: 'x'.repeat(2001) }],
    [{ question: 'ok', document_ids: ['not-a-uuid'] }],
    [{ question: 'ok', extra: true }],
  ])('rejects invalid bodies: %j', async (body) => {
    const { app, aiFetch, login } = await buildTestApp();
    const res = await request(app).post('/chat').set('Authorization', `Bearer ${await login('clinician')}`).send(body);
    expect(res.status).toBe(400);
    expect(aiFetch).not.toHaveBeenCalled();
  });

  it('forwards only the validated, normalised body', async () => {
    const { app, aiFetch, login } = await buildTestApp();
    aiFetch.mockResolvedValue(json({ answer: '11.2 g/dL', found: true, citations: [] }));
    const res = await request(app)
      .post('/chat')
      .set('Authorization', `Bearer ${await login('clinician')}`)
      .send({ question: '  What was the hemoglobin value?  ', document_ids: [DOC] });
    expect(res.status).toBe(200);
    const sent = JSON.parse((await readBody(aiFetch.mock.calls[0]?.[1]?.body)).toString());
    expect(sent).toEqual({ question: 'What was the hemoglobin value?', document_ids: [DOC] });
  });

  it('rate-limits per user (20 questions/minute)', async () => {
    const { app, aiFetch, login } = await buildTestApp();
    aiFetch.mockImplementation(async () => json({ answer: 'a', found: false, citations: [] }));
    const token = await login('clinician');
    let last = 0;
    for (let i = 0; i < 21; i++) {
      last = (await request(app).post('/chat').set('Authorization', `Bearer ${token}`).send({ question: `q${i}` })).status;
    }
    expect(last).toBe(429);
    expect(aiFetch).toHaveBeenCalledTimes(20);
  });
});

describe('POST /documents (upload)', () => {
  it('streams the multipart body through unchanged', async () => {
    const { app, aiFetch, login } = await buildTestApp();
    let received: Buffer = Buffer.alloc(0);
    aiFetch.mockImplementation(async (_url, init) => {
      received = await readBody(init?.body);
      return json({ id: DOC, duplicate: false }, 201);
    });
    const pdf = Buffer.from('%PDF-1.4 synthetic test document');
    const res = await request(app)
      .post('/documents')
      .set('Authorization', `Bearer ${await login('clinician')}`)
      .attach('file', pdf, { filename: 'report.pdf', contentType: 'application/pdf' });

    expect(res.status).toBe(201);
    const headers = callHeaders(aiFetch);
    expect(headers['content-type']).toMatch(/^multipart\/form-data; boundary=/);
    expect(received.includes(pdf)).toBe(true);
    expect(received.toString()).toContain('filename="report.pdf"');
  });

  it('rejects non-multipart bodies and oversized uploads before calling upstream', async () => {
    const { app, aiFetch, login } = await buildTestApp();
    const token = await login('clinician');
    const json415 = await request(app).post('/documents').set('Authorization', `Bearer ${token}`).send({ file: 'x' });
    expect(json415.status).toBe(415);

    const big = await request(app)
      .post('/documents')
      .set('Authorization', `Bearer ${token}`)
      .set('Content-Type', 'multipart/form-data; boundary=x')
      .set('Content-Length', String(21 * 1024 * 1024))
      .send('');
    expect(big.status).toBe(413);
    expect(aiFetch).not.toHaveBeenCalled();
  });
});

describe('hardening', () => {
  it('sets security headers and restricts CORS to the web origin', async () => {
    const { app, aiFetch } = await buildTestApp();
    aiFetch.mockImplementation(async () => json({ status: 'ok' }));
    const allowed = await request(app).get('/health').set('Origin', 'http://localhost:3000');
    expect(allowed.headers['x-content-type-options']).toBe('nosniff');
    expect(allowed.headers['strict-transport-security']).toBeDefined();
    expect(allowed.headers['x-powered-by']).toBeUndefined();
    expect(allowed.headers['access-control-allow-origin']).toBe('http://localhost:3000');

    const foreign = await request(app).get('/health').set('Origin', 'https://evil.example');
    expect(foreign.headers['access-control-allow-origin']).toBeUndefined();
  });

  it('reports degraded health when the AI service is down', async () => {
    const { app, aiFetch } = await buildTestApp();
    aiFetch.mockRejectedValue(new TypeError('fetch failed'));
    const res = await request(app).get('/health');
    expect(res.status).toBe(503);
    expect(res.body).toEqual({ status: 'degraded', aiService: 'unavailable' });
    // ...but liveness (used by the ALB) stays green: no cascading failure
    expect((await request(app).get('/livez')).status).toBe(200);
  });

  it('returns 400 for malformed JSON and 404 for unknown routes', async () => {
    const { app, login } = await buildTestApp();
    const token = await login('clinician');
    const malformed = await request(app)
      .post('/chat')
      .set('Authorization', `Bearer ${token}`)
      .set('Content-Type', 'application/json')
      .send('{"question": ');
    expect(malformed.status).toBe(400);
    expect((await request(app).get('/nope').set('Authorization', `Bearer ${token}`)).status).toBe(404);
  });
});

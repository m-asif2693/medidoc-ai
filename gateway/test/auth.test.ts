import { SignJWT, UnsecuredJWT } from 'jose';
import request from 'supertest';
import { describe, expect, it } from 'vitest';
import { AUDIENCE, ISSUER } from '../src/auth/tokens.js';
import { hashPassword, verifyPassword } from '../src/auth/password.js';
import { buildTestApp, JWT_SECRET, PASSWORDS } from './helpers.js';

describe('passwords', () => {
  it('hashes with a random salt and verifies', async () => {
    const a = await hashPassword('s3cret-pass');
    const b = await hashPassword('s3cret-pass');
    expect(a).not.toEqual(b); // salted
    expect(a.startsWith('scrypt$')).toBe(true);
    expect(await verifyPassword('s3cret-pass', a)).toBe(true);
    expect(await verifyPassword('wrong', a)).toBe(false);
    expect(await verifyPassword('s3cret-pass', 'garbage')).toBe(false);
  });
});

describe('POST /auth/login', () => {
  it('issues a JWT and audits the login', async () => {
    const { app, audit } = await buildTestApp();
    const res = await request(app)
      .post('/auth/login')
      .send({ email: 'Clinician@MediDoc.test', password: PASSWORDS.clinician });
    expect(res.status).toBe(200);
    expect(res.body.tokenType).toBe('Bearer');
    expect(res.body.user).toEqual({
      id: 'u-clinician-1',
      email: 'clinician@medidoc.test',
      name: 'Dr. Demo Clinician',
      role: 'clinician',
    });
    expect(res.body.permissions).toContain('chat:query');
    expect(res.body.permissions).not.toContain('audit:read');
    expect(audit.entries.at(-1)).toMatchObject({ userId: 'u-clinician-1', action: 'auth.login', statusCode: 200 });
  });

  it('rejects bad credentials with one generic message and audits the attempt', async () => {
    const { app, audit } = await buildTestApp();
    const wrongPassword = await request(app)
      .post('/auth/login')
      .send({ email: 'admin@medidoc.test', password: 'nope' });
    const unknownUser = await request(app)
      .post('/auth/login')
      .send({ email: 'nobody@medidoc.test', password: 'nope' });
    expect(wrongPassword.status).toBe(401);
    expect(unknownUser.status).toBe(401);
    // no user enumeration: identical responses
    expect(wrongPassword.body).toEqual(unknownUser.body);
    expect(audit.entries.map((e) => [e.userId, e.action, e.statusCode])).toEqual([
      ['admin@medidoc.test', 'auth.login', 401],
      ['nobody@medidoc.test', 'auth.login', 401],
    ]);
  });

  it.each([
    [{ email: 'not-an-email', password: 'x' }],
    [{ email: 'admin@medidoc.test' }],
    [{ email: 'admin@medidoc.test', password: 'x', role: 'admin' }], // unknown keys rejected
  ])('validates the body with zod: %j', async (body) => {
    const { app } = await buildTestApp();
    const res = await request(app).post('/auth/login').send(body);
    expect(res.status).toBe(400);
    expect(res.body.issues.length).toBeGreaterThan(0);
  });

  it('rate-limits credential guessing (10 per 15 min per IP)', async () => {
    const { app, audit } = await buildTestApp();
    const statuses: number[] = [];
    for (let i = 0; i < 11; i++) {
      const res = await request(app).post('/auth/login').send({ email: 'admin@medidoc.test', password: `guess-${i}` });
      statuses.push(res.status);
    }
    expect(statuses.slice(0, 10).every((s) => s === 401)).toBe(true);
    expect(statuses[10]).toBe(429);
    expect(audit.entries.at(-1)).toMatchObject({ action: 'auth.login.rate_limited', statusCode: 429 });
  });
});

describe('JWT verification', () => {
  const key = new TextEncoder().encode(JWT_SECRET);

  it('/auth/me accepts a valid token', async () => {
    const { app, login } = await buildTestApp();
    const res = await request(app).get('/auth/me').set('Authorization', `Bearer ${await login('admin')}`);
    expect(res.status).toBe(200);
    expect(res.body.user.role).toBe('admin');
    expect(res.body.permissions).toContain('audit:read');
  });

  it('requires a bearer token', async () => {
    const { app } = await buildTestApp();
    expect((await request(app).get('/documents')).status).toBe(401);
    expect((await request(app).get('/documents').set('Authorization', 'Basic abc')).status).toBe(401);
  });

  it('rejects tampered, foreign, expired and unsigned tokens (and audits them)', async () => {
    const { app, audit, login } = await buildTestApp();
    const good = await login('clinician');
    const now = Math.floor(Date.now() / 1000);
    const claims = { role: 'admin', name: 'Mallory', email: 'm@evil.test' };

    const tampered = good.slice(0, -2) + (good.endsWith('AA') ? 'BB' : 'AA');
    const otherSecret = await new SignJWT(claims)
      .setProtectedHeader({ alg: 'HS256' })
      .setSubject('u-admin-1')
      .setIssuer(ISSUER)
      .setAudience(AUDIENCE)
      .setExpirationTime(now + 60)
      .sign(new TextEncoder().encode('a-completely-different-secret-value-123456'));
    const expired = await new SignJWT(claims)
      .setProtectedHeader({ alg: 'HS256' })
      .setSubject('u-admin-1')
      .setIssuer(ISSUER)
      .setAudience(AUDIENCE)
      .setIssuedAt(now - 7200)
      .setExpirationTime(now - 3600)
      .sign(key);
    const wrongAudience = await new SignJWT(claims)
      .setProtectedHeader({ alg: 'HS256' })
      .setSubject('u-admin-1')
      .setIssuer(ISSUER)
      .setAudience('some-other-app')
      .setExpirationTime(now + 60)
      .sign(key);
    const unsigned = new UnsecuredJWT(claims) // "alg": "none"
      .setSubject('u-admin-1')
      .setIssuer(ISSUER)
      .setAudience(AUDIENCE)
      .setExpirationTime(now + 60)
      .encode();

    for (const token of [tampered, otherSecret, expired, wrongAudience, unsigned]) {
      const res = await request(app).get('/audit-logs').set('Authorization', `Bearer ${token}`);
      expect(res.status).toBe(401);
    }
    expect(audit.entries.filter((e) => e.action === 'auth.token_rejected')).toHaveLength(5);
  });
});

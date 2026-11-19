import request from 'supertest';
import { describe, expect, it } from 'vitest';
import { can, permissionsOf } from '../src/rbac.js';
import { buildTestApp, json } from './helpers.js';

const DOC = '6f1c2d3e-4a5b-4c6d-8e7f-001122334455';

describe('role -> permission matrix', () => {
  it('clinicians can upload, view and chat but not read audit logs or delete', () => {
    expect(can('clinician', 'documents:upload')).toBe(true);
    expect(can('clinician', 'documents:read')).toBe(true);
    expect(can('clinician', 'chat:query')).toBe(true);
    expect(can('clinician', 'audit:read')).toBe(false);
    expect(can('clinician', 'documents:delete')).toBe(false);
    expect(can('clinician', 'chat:debug')).toBe(false);
  });

  it('admins have every clinician permission plus audit access', () => {
    for (const p of permissionsOf('clinician')) expect(can('admin', p)).toBe(true);
    expect(can('admin', 'audit:read')).toBe(true);
  });
});

describe('GET /audit-logs', () => {
  it('is forbidden to clinicians, and the denial itself is audited', async () => {
    const { app, audit, login } = await buildTestApp();
    const res = await request(app).get('/audit-logs').set('Authorization', `Bearer ${await login('clinician')}`);
    expect(res.status).toBe(403);
    expect(audit.entries.at(-1)).toMatchObject({
      userId: 'u-clinician-1',
      role: 'clinician',
      action: 'audit.view',
      statusCode: 403,
    });
  });

  it('lets admins page and filter, and audits the read', async () => {
    const { app, audit, login } = await buildTestApp();
    const clinician = await login('clinician');
    await request(app).get('/audit-logs').set('Authorization', `Bearer ${clinician}`); // denied
    const admin = await login('admin');

    const res = await request(app)
      .get('/audit-logs')
      .query({ action: 'audit.view', limit: 10 })
      .set('Authorization', `Bearer ${admin}`);
    expect(res.status).toBe(200);
    expect(res.body.total).toBe(1);
    expect(res.body.items[0]).toMatchObject({ userId: 'u-clinician-1', statusCode: 403 });
    expect(audit.entries.at(-1)).toMatchObject({ userId: 'u-admin-1', action: 'audit.view', statusCode: 200 });

    const bad = await request(app).get('/audit-logs').query({ limit: 9999 }).set('Authorization', `Bearer ${admin}`);
    expect(bad.status).toBe(400);
  });
});

describe('admin-only operations', () => {
  it('only admins can delete documents', async () => {
    const { app, aiFetch, login } = await buildTestApp();
    aiFetch.mockResolvedValue(json(null, 204));
    const asClinician = await request(app)
      .delete(`/documents/${DOC}`)
      .set('Authorization', `Bearer ${await login('clinician')}`);
    expect(asClinician.status).toBe(403);
    expect(aiFetch).not.toHaveBeenCalled();

    const asAdmin = await request(app).delete(`/documents/${DOC}`).set('Authorization', `Bearer ${await login('admin')}`);
    expect(asAdmin.status).toBe(204);
    expect(aiFetch).toHaveBeenCalledOnce();
  });

  it('only admins may request raw retrieved context in chat', async () => {
    const { app, aiFetch, login } = await buildTestApp();
    aiFetch.mockResolvedValue(json({ answer: 'x', found: true, citations: [], context: [] }));
    const body = { question: 'What was the hemoglobin value?', include_context: true };

    const asClinician = await request(app).post('/chat').set('Authorization', `Bearer ${await login('clinician')}`).send(body);
    expect(asClinician.status).toBe(403);
    expect(aiFetch).not.toHaveBeenCalled();

    const asAdmin = await request(app).post('/chat').set('Authorization', `Bearer ${await login('admin')}`).send(body);
    expect(asAdmin.status).toBe(200);
  });
});

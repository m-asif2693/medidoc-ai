/**
 * SMART on FHIR routes (EHR integration). Flow overview: see src/smart.ts.
 */
import { Router } from 'express';
import { z } from 'zod';
import type { Deps } from '../deps.js';
import { clientIp, identityOf, problem, requirePermission, validate } from '../middleware.js';
import { createPkcePair, SmartError } from '../smart.js';

const callbackQuery = z.object({
  state: z.string().min(1).max(200),
  code: z.string().min(1).max(4096).optional(),
  error: z.string().max(200).optional(),
});
const exportBody = z.strictObject({ document_id: z.uuid() });

/** Public: the EHR redirects the *browser* here, so there is no bearer token. The
 * single-use `state` is what ties this request to the user who started the launch. */
export function fhirCallbackRouter(deps: Deps): Router {
  const router = Router();

  router.get('/fhir/callback', async (req, res) => {
    const back = (status: 'connected' | 'error', reason?: string) => {
      const url = new URL(deps.config.SMART_APP_REDIRECT);
      url.searchParams.set('status', status);
      if (reason) url.searchParams.set('reason', reason);
      res.redirect(303, url.toString());
    };
    const ip = clientIp(req);
    const parsed = callbackQuery.safeParse(req.query);
    const pending = parsed.success ? deps.smartState.consumeState(parsed.data.state) : null;
    if (!parsed.success || !pending) {
      // Unknown, expired or replayed state: possible CSRF / code injection attempt.
      await deps.audit.record({
        userId: 'anonymous',
        role: 'unauthenticated',
        action: 'ehr.connect',
        resource: 'state:invalid',
        ip,
        statusCode: 400,
      });
      back('error', 'invalid_state');
      return;
    }
    const who = { userId: pending.userId, role: pending.role, ip };
    if (parsed.data.error || !parsed.data.code) {
      await deps.audit.record({ ...who, action: 'ehr.connect', statusCode: 400 });
      back('error', 'authorization_denied');
      return;
    }
    try {
      const conf = await deps.smart.discover();
      const token = await deps.smart.exchangeCode(conf, parsed.data.code, pending.verifier);
      if (!token.patient) throw new SmartError('EHR returned no patient context');
      deps.smartState.saveSession({
        userId: pending.userId,
        accessToken: token.access_token,
        patientId: token.patient,
        scope: token.scope ?? '',
        expiresAt: Date.now() + (token.expires_in ?? 3600) * 1000,
      });
      await deps.audit.record({
        ...who,
        action: 'ehr.connect',
        resource: `Patient/${token.patient}`,
        statusCode: 200,
      });
      back('connected');
    } catch (err) {
      deps.logger.warn('smart token exchange failed', {
        request_id: req.requestId,
        error: err instanceof Error ? err.message : 'unknown',
      });
      await deps.audit.record({ ...who, action: 'ehr.connect', statusCode: 502 });
      back('error', 'token_exchange_failed');
    }
  });

  return router;
}

/** Authenticated (JWT) EHR routes. */
export function fhirRouter(deps: Deps): Router {
  const router = Router();
  const { audit, smart, smartState } = deps;
  const ehr = (action: string) => requirePermission('ehr:connect', action, audit);

  router.get('/fhir/launch', ehr('ehr.launch'), async (req, res) => {
    let conf;
    try {
      conf = await smart.discover();
    } catch {
      problem(res, 502, 'Could not reach the EHR authorization server');
      return;
    }
    const { verifier, challenge } = createPkcePair();
    const state = smartState.createState({ userId: req.user!.sub, role: req.user!.role }, verifier);
    await audit.record({
      userId: req.user!.sub,
      role: req.user!.role,
      action: 'ehr.launch',
      resource: smart.config.fhirBaseUrl,
      ip: clientIp(req),
      statusCode: 200,
    });
    // The SPA navigates the browser to this URL (a JSON response rather than a 302,
    // because the API call carries the JWT in a header a redirect can't send).
    res.json({ authorizeUrl: smart.buildAuthorizeUrl(conf, state, challenge), fhirBaseUrl: smart.config.fhirBaseUrl });
  });

  router.get('/fhir/session', ehr('ehr.session'), (req, res) => {
    const session = smartState.getSession(req.user!.sub);
    res.json(
      session
        ? {
            connected: true,
            patientId: session.patientId,
            scope: session.scope,
            expiresAt: new Date(session.expiresAt).toISOString(),
            fhirBaseUrl: smart.config.fhirBaseUrl,
          }
        : { connected: false, fhirBaseUrl: smart.config.fhirBaseUrl },
    );
  });

  router.delete('/fhir/session', ehr('ehr.disconnect'), (req, res) => {
    smartState.clearSession(req.user!.sub);
    res.status(204).end();
  });

  router.get('/fhir/patient', ehr('ehr.patient.read'), async (req, res) => {
    const session = smartState.getSession(req.user!.sub);
    if (!session) {
      problem(res, 409, 'Not connected to an EHR. Start with GET /fhir/launch.');
      return;
    }
    const patient = await smart.fetchPatient(session).catch((err: unknown) => err);
    const ok = !(patient instanceof Error);
    await audit.record({
      userId: req.user!.sub,
      role: req.user!.role,
      action: 'ehr.patient.read',
      resource: `Patient/${session.patientId}`,
      ip: clientIp(req),
      statusCode: ok ? 200 : 502,
    });
    if (!ok) {
      problem(res, 502, 'EHR request failed');
      return;
    }
    res.json(patient);
  });

  router.post(
    '/fhir/observations',
    ehr('ehr.observations.write'),
    validate(exportBody, 'body'),
    async (req, res) => {
      const session = smartState.getSession(req.user!.sub);
      if (!session) {
        problem(res, 409, 'Not connected to an EHR. Start with GET /fhir/launch.');
        return;
      }
      const { document_id } = res.locals.body as z.infer<typeof exportBody>;
      // 1. Our FHIR export of the document (the AI service audits this read).
      const exported = await deps.ai.request(identityOf(req), 'GET', `/documents/${document_id}/fhir`);
      if (!exported.ok) {
        res.status(exported.status).type('application/json').send(await exported.text());
        return;
      }
      const bundle = (await exported.json()) as { resourceType: string; entry?: unknown[] };
      // 2. Write it to the EHR against the in-context patient.
      let outcome: { resourceType: string; entry?: { response?: { status?: string } }[] };
      try {
        outcome = await smart.postObservations(session, bundle);
      } catch {
        await audit.record({
          userId: req.user!.sub,
          role: req.user!.role,
          action: 'ehr.observations.write',
          resource: `Patient/${session.patientId}`,
          ip: clientIp(req),
          statusCode: 502,
        });
        problem(res, 502, 'EHR rejected the Observations');
        return;
      }
      const statuses = (outcome.entry ?? []).map((e) => e.response?.status ?? '');
      await audit.record({
        userId: req.user!.sub,
        role: req.user!.role,
        action: 'ehr.observations.write',
        resource: `Patient/${session.patientId} <- document:${document_id}`,
        ip: clientIp(req),
        statusCode: 200,
      });
      res.json({
        patientId: session.patientId,
        submitted: bundle.entry?.length ?? 0,
        created: statuses.filter((s) => s.startsWith('201')).length,
        alreadyPresent: statuses.filter((s) => s.startsWith('200')).length,
      });
    },
  );

  return router;
}

/**
 * Proxy routes to the AI service, each guarded by JWT auth (applied in app.ts),
 * an RBAC permission and zod validation. The AI service audits the data access
 * itself, using the identity forwarded by AiServiceClient.
 */
import { type RequestHandler, Router } from 'express';
import { z } from 'zod';
import { relay } from '../aiClient.js';
import type { Deps } from '../deps.js';
import { clientIp, identityOf, problem, requirePermission, validate } from '../middleware.js';
import { can } from '../rbac.js';

const idParams = z.object({ id: z.uuid() });
const listQuery = z.object({
  limit: z.coerce.number().int().min(1).max(500).default(100),
  offset: z.coerce.number().int().min(0).default(0),
});
export const chatBody = z.strictObject({
  question: z.string().trim().min(1).max(2000),
  document_ids: z.array(z.uuid()).max(100).optional(),
  include_context: z.boolean().optional(),
});

export function documentsRouter(deps: Deps, chatLimiter: RequestHandler): Router {
  const router = Router();
  const { ai, audit } = deps;
  const maxBytes = deps.config.MAX_UPLOAD_MB * 1024 * 1024;

  router.post(
    '/documents',
    requirePermission('documents:upload', 'document.upload', audit),
    async (req, res) => {
      const contentType = req.get('content-type') ?? '';
      if (!contentType.startsWith('multipart/form-data')) {
        problem(res, 415, 'Expected multipart/form-data with a "file" field');
        return;
      }
      const length = Number(req.get('content-length') ?? 0);
      if (length > maxBytes) {
        problem(res, 413, `File exceeds the ${deps.config.MAX_UPLOAD_MB} MB limit`);
        return;
      }
      // Stream the multipart body straight through: the gateway never buffers or
      // parses the document. (The AI service enforces the size limit for chunked
      // uploads without a Content-Length.)
      const upstream = await ai.request(identityOf(req), 'POST', '/documents', {
        body: req,
        contentType,
        ...(req.get('content-length') ? { contentLength: req.get('content-length')! } : {}),
        timeoutMs: 180_000, // OCR + LLM extraction
      });
      await relay(upstream, res);
    },
  );

  router.get(
    '/documents',
    requirePermission('documents:read', 'document.list', audit),
    validate(listQuery, 'query'),
    async (req, res) => {
      const { limit, offset } = res.locals.query as z.infer<typeof listQuery>;
      const upstream = await ai.request(
        identityOf(req),
        'GET',
        `/documents?limit=${limit}&offset=${offset}`,
      );
      await relay(upstream, res);
    },
  );

  router.get(
    '/documents/:id',
    requirePermission('documents:read', 'document.view', audit),
    validate(idParams, 'params'),
    async (req, res) => {
      const { id } = res.locals.params as z.infer<typeof idParams>;
      await relay(await ai.request(identityOf(req), 'GET', `/documents/${id}`), res);
    },
  );

  router.get(
    '/documents/:id/fhir',
    requirePermission('documents:read', 'fhir.export', audit),
    validate(idParams, 'params'),
    async (req, res) => {
      const { id } = res.locals.params as z.infer<typeof idParams>;
      await relay(await ai.request(identityOf(req), 'GET', `/documents/${id}/fhir`), res);
    },
  );

  router.delete(
    '/documents/:id',
    requirePermission('documents:delete', 'document.delete', audit),
    validate(idParams, 'params'),
    async (req, res) => {
      const { id } = res.locals.params as z.infer<typeof idParams>;
      await relay(await ai.request(identityOf(req), 'DELETE', `/documents/${id}`), res);
    },
  );

  router.post(
    '/chat',
    chatLimiter,
    requirePermission('chat:query', 'chat.query', audit),
    validate(chatBody, 'body'),
    async (req, res) => {
      const body = res.locals.body as z.infer<typeof chatBody>;
      // Raw retrieved chunks are a debugging/evaluation view: admins only.
      if (body.include_context && !can(req.user!.role, 'chat:debug')) {
        await audit.record({
          userId: req.user!.sub,
          role: req.user!.role,
          action: 'chat.debug',
          resource: req.path,
          ip: clientIp(req),
          statusCode: 403,
        });
        problem(res, 403, 'Forbidden: include_context requires chat:debug');
        return;
      }
      const upstream = await ai.request(identityOf(req), 'POST', '/chat', {
        body: JSON.stringify(body),
        contentType: 'application/json',
        timeoutMs: 120_000,
      });
      await relay(upstream, res);
    },
  );

  return router;
}

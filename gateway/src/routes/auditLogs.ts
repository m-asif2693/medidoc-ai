import { Router } from 'express';
import { z } from 'zod';
import type { Deps } from '../deps.js';
import { clientIp, requirePermission, validate } from '../middleware.js';

const auditQuery = z.object({
  limit: z.coerce.number().int().min(1).max(500).default(100),
  offset: z.coerce.number().int().min(0).default(0),
  user_id: z.string().max(128).optional(),
  action: z.string().max(64).optional(),
  since: z.iso.datetime({ offset: true }).optional(),
  until: z.iso.datetime({ offset: true }).optional(),
});

export function auditRouter(deps: Deps): Router {
  const router = Router();

  router.get(
    '/audit-logs',
    requirePermission('audit:read', 'audit.view', deps.audit),
    validate(auditQuery, 'query'),
    async (req, res) => {
      const q = res.locals.query as z.infer<typeof auditQuery>;
      const page = await deps.audit.list({
        limit: q.limit,
        offset: q.offset,
        userId: q.user_id,
        action: q.action,
        since: q.since ? new Date(q.since) : undefined,
        until: q.until ? new Date(q.until) : undefined,
      });
      // Reading the audit trail is itself audited.
      await deps.audit.record({
        userId: req.user!.sub,
        role: req.user!.role,
        action: 'audit.view',
        resource: 'audit_logs',
        ip: clientIp(req),
        statusCode: 200,
      });
      res.json({ ...page, limit: q.limit, offset: q.offset });
    },
  );

  return router;
}

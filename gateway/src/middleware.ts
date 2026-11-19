import { randomUUID } from 'node:crypto';
import type { NextFunction, Request, RequestHandler, Response } from 'express';
import { ipKeyGenerator, rateLimit } from 'express-rate-limit';
import type { ZodType } from 'zod';
import type { Identity } from './aiClient.js';
import { UpstreamUnavailableError } from './aiClient.js';
import { type AuditStore, normaliseIp } from './audit.js';
import type { TokenService } from './auth/tokens.js';
import type { Logger } from './logger.js';
import { can, type Permission } from './rbac.js';

// --- helpers --------------------------------------------------------------------

export function clientIp(req: Request): string | null {
  return normaliseIp(req.ip);
}

export function identityOf(req: Request): Identity {
  if (!req.user) throw new Error('identityOf() called on an unauthenticated request');
  return { userId: req.user.sub, role: req.user.role, ip: clientIp(req), requestId: req.requestId };
}

export function problem(res: Response, status: number, detail: string, extra?: object): void {
  res.status(status).json({ detail, ...extra });
}

// --- request context + access log -------------------------------------------------

export function requestContext(logger: Logger): RequestHandler {
  return (req, res, next) => {
    const incoming = req.get('x-request-id');
    req.requestId = incoming && /^[\w-]{1,64}$/.test(incoming) ? incoming : randomUUID();
    res.setHeader('x-request-id', req.requestId);
    const started = performance.now();
    res.on('finish', () => {
      // Path only: no query string, no body, no headers.
      logger.info('request', {
        request_id: req.requestId,
        method: req.method,
        path: req.path,
        status: res.statusCode,
        user_id: req.user?.sub,
        duration_ms: Math.round(performance.now() - started),
      });
    });
    next();
  };
}

// --- authentication -----------------------------------------------------------------

export function authenticate(tokens: TokenService, audit: AuditStore): RequestHandler {
  return async (req, res, next) => {
    const [scheme, token] = (req.get('authorization') ?? '').split(' ');
    if (scheme?.toLowerCase() !== 'bearer' || !token) {
      problem(res, 401, 'Authentication required');
      return;
    }
    try {
      req.user = await tokens.verify(token);
    } catch {
      await audit.record({
        userId: 'anonymous',
        role: 'unauthenticated',
        action: 'auth.token_rejected',
        resource: req.path,
        ip: clientIp(req),
        statusCode: 401,
      });
      problem(res, 401, 'Invalid or expired token');
      return;
    }
    next();
  };
}

// --- authorization (RBAC) ----------------------------------------------------------

/**
 * Require a permission. Denials are audited with the attempted action and a 403, so
 * an admin can see who tried to reach what.
 */
export function requirePermission(
  permission: Permission,
  action: string,
  audit: AuditStore,
): RequestHandler {
  return async (req, res, next) => {
    const user = req.user;
    if (!user) {
      problem(res, 401, 'Authentication required');
      return;
    }
    if (!can(user.role, permission)) {
      await audit.record({
        userId: user.sub,
        role: user.role,
        action,
        resource: req.path,
        ip: clientIp(req),
        statusCode: 403,
      });
      problem(res, 403, `Forbidden: requires ${permission}`);
      return;
    }
    next();
  };
}

// --- validation -----------------------------------------------------------------------

type Source = 'body' | 'query' | 'params';

/**
 * Validate a request part with zod. Parsed (coerced, defaulted, stripped) data is put
 * on res.locals[source]: handlers only ever use validated input. (Express 5 makes
 * req.query read-only, so we don't overwrite it.)
 */
export function validate(schema: ZodType, source: Source): RequestHandler {
  return (req, res, next) => {
    const result = schema.safeParse(req[source] ?? {});
    if (!result.success) {
      problem(res, 400, 'Invalid request', {
        issues: result.error.issues.map((i) => ({ path: i.path.join('.'), message: i.message })),
      });
      return;
    }
    res.locals[source] = result.data;
    next();
  };
}

// --- rate limiting ---------------------------------------------------------------------

function limited(audit: AuditStore, action: string): RequestHandler {
  return async (req, res) => {
    await audit.record({
      userId: req.user?.sub ?? 'anonymous',
      role: req.user?.role ?? 'unauthenticated',
      action,
      resource: req.path,
      ip: clientIp(req),
      statusCode: 429,
    });
    problem(res, 429, 'Too many requests, slow down');
  };
}

export function rateLimiters(audit: AuditStore) {
  const common = { standardHeaders: 'draft-8' as const, legacyHeaders: false };
  return {
    // Coarse per-IP ceiling for everything.
    global: rateLimit({ ...common, windowMs: 15 * 60_000, limit: 1000 }),
    // Brute-force protection on credentials.
    login: rateLimit({
      ...common,
      windowMs: 15 * 60_000,
      limit: 10,
      handler: limited(audit, 'auth.login.rate_limited'),
    }),
    // Per-user cap on LLM-backed calls: cost control and abuse protection.
    chat: rateLimit({
      ...common,
      windowMs: 60_000,
      limit: 20,
      keyGenerator: (req) => req.user?.sub ?? ipKeyGenerator(req.ip ?? ''),
      handler: limited(audit, 'chat.rate_limited'),
    }),
  };
}

// --- errors -------------------------------------------------------------------------------

export function notFound(_req: Request, res: Response): void {
  problem(res, 404, 'Not found');
}

export function errorHandler(logger: Logger) {
  return (err: unknown, req: Request, res: Response, _next: NextFunction): void => {
    if (err instanceof UpstreamUnavailableError) {
      logger.error('ai service unavailable', { request_id: req.requestId });
      problem(res, 502, 'AI service unavailable');
      return;
    }
    const e = err as { type?: string; status?: number; name?: string };
    if (e?.type === 'entity.parse.failed') {
      problem(res, 400, 'Malformed JSON body');
      return;
    }
    if (e?.type === 'entity.too.large') {
      problem(res, 413, 'Request body too large');
      return;
    }
    // Error name only: messages can carry request data.
    logger.error('unhandled error', { request_id: req.requestId, error: e?.name ?? 'Error' });
    if (!res.headersSent) problem(res, 500, 'Internal error');
  };
}

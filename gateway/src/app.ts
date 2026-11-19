/**
 * Express app factory. Middleware order is the security model:
 *
 *   request id + access log -> helmet -> CORS -> global rate limit -> JSON body (100 kB)
 *   -> public routes (/health, /auth/login, /fhir/callback)
 *   -> authenticate (JWT) -> per-route RBAC + zod validation -> proxy / handler
 *   -> 404 -> error handler
 */
import cors from 'cors';
import express, { type Express } from 'express';
import helmet from 'helmet';
import type { Deps } from './deps.js';
import { authenticate, errorHandler, notFound, rateLimiters, requestContext } from './middleware.js';
import { auditRouter } from './routes/auditLogs.js';
import { authRouter } from './routes/auth.js';
import { documentsRouter } from './routes/documents.js';
import { fhirCallbackRouter, fhirRouter } from './routes/fhir.js';

export function createApp(deps: Deps): Express {
  const app = express();
  app.disable('x-powered-by');
  // Behind an ALB, trust exactly that many hops so req.ip is the real client
  // (used for audit and rate limiting) and X-Forwarded-For can't be spoofed further.
  app.set('trust proxy', deps.config.TRUST_PROXY);

  const limits = rateLimiters(deps.audit);
  const origins = deps.config.WEB_ORIGIN.split(',').map((o) => o.trim()).filter(Boolean);

  app.use(requestContext(deps.logger));
  app.use(helmet());
  app.use(
    cors({
      origin: origins,
      methods: ['GET', 'POST', 'DELETE'],
      allowedHeaders: ['Authorization', 'Content-Type', 'X-Request-Id'],
      exposedHeaders: ['X-Request-Id'],
      maxAge: 600,
    }),
  );
  app.use(limits.global);
  app.use(express.json({ limit: '100kb' })); // multipart uploads are streamed, not parsed

  // --- public -------------------------------------------------------------------
  // Liveness (load balancer): no downstream checks, so an AI-service outage doesn't
  // take every gateway task out of the target group.
  app.get('/livez', (_req, res) => {
    res.json({ status: 'ok' });
  });
  // Readiness/diagnostics: includes the AI service.
  app.get('/health', async (_req, res) => {
    const aiOk = await deps.ai.health();
    res.status(aiOk ? 200 : 503).json({ status: aiOk ? 'ok' : 'degraded', aiService: aiOk ? 'ok' : 'unavailable' });
  });
  app.use(authRouter(deps, limits.login));
  app.use(fhirCallbackRouter(deps));

  // --- everything below requires a valid JWT ----------------------------------------
  app.use(authenticate(deps.tokens, deps.audit));
  app.use(documentsRouter(deps, limits.chat));
  app.use(auditRouter(deps));
  app.use(fhirRouter(deps));

  app.use(notFound);
  app.use(errorHandler(deps.logger));
  return app;
}

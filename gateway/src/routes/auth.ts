import { type RequestHandler, Router } from 'express';
import { z } from 'zod';
import type { Deps } from '../deps.js';
import { authenticate, clientIp, problem, validate } from '../middleware.js';
import { permissionsOf } from '../rbac.js';

const loginBody = z.strictObject({
  email: z.email().max(254),
  password: z.string().min(1).max(256),
});

export function authRouter(deps: Deps, loginLimiter: RequestHandler): Router {
  const router = Router();

  router.post('/auth/login', loginLimiter, validate(loginBody, 'body'), async (req, res) => {
    const { email, password } = res.locals.body as z.infer<typeof loginBody>;
    const user = await deps.users.authenticate(email, password);
    if (!user) {
      await deps.audit.record({
        userId: email.toLowerCase(), // attempted workforce login, not patient data
        role: 'unauthenticated',
        action: 'auth.login',
        ip: clientIp(req),
        statusCode: 401,
      });
      problem(res, 401, 'Invalid email or password'); // same message for both cases
      return;
    }
    const { token, expiresAt } = await deps.tokens.issue(user);
    await deps.audit.record({
      userId: user.id,
      role: user.role,
      action: 'auth.login',
      ip: clientIp(req),
      statusCode: 200,
    });
    res.json({ token, tokenType: 'Bearer', expiresAt, user, permissions: permissionsOf(user.role) });
  });

  router.get('/auth/me', authenticate(deps.tokens, deps.audit), (req, res) => {
    const user = req.user!;
    res.json({
      user: { id: user.sub, email: user.email, name: user.name, role: user.role },
      permissions: permissionsOf(user.role),
    });
  });

  return router;
}

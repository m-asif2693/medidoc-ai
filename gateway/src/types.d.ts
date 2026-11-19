import type { AuthenticatedUser } from './auth/tokens.js';

declare global {
  namespace Express {
    interface Request {
      /** Set by the authenticate middleware after JWT verification. */
      user?: AuthenticatedUser;
      /** Correlation id: incoming X-Request-Id or a generated UUID. */
      requestId: string;
    }
  }
}

export {};

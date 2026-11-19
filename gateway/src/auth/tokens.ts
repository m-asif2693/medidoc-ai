/**
 * Short-lived JWT access tokens (HS256, signed with JWT_SECRET).
 *
 * Verification pins the algorithm, issuer and audience: a token signed with another
 * algorithm (the classic "alg: none" / RS256-vs-HS256 confusion attacks), for another
 * audience, or expired is rejected. Claims are re-validated with zod rather than
 * trusted as `any`.
 */
import { randomUUID } from 'node:crypto';
import { SignJWT, jwtVerify } from 'jose';
import { z } from 'zod';
import { ROLES, type Role } from '../rbac.js';
import type { PublicUser } from './users.js';

export const ISSUER = 'medidoc-gateway';
export const AUDIENCE = 'medidoc';

export interface AuthenticatedUser {
  sub: string;
  role: Role;
  name: string;
  email: string;
}

const claimsSchema = z.object({
  sub: z.string().min(1),
  role: z.enum(ROLES as [Role, ...Role[]]),
  name: z.string(),
  email: z.string(),
});

export class TokenService {
  private readonly key: Uint8Array;

  constructor(
    secret: string,
    private readonly ttlSeconds: number,
  ) {
    this.key = new TextEncoder().encode(secret);
  }

  async issue(user: PublicUser): Promise<{ token: string; expiresAt: string }> {
    const now = Math.floor(Date.now() / 1000);
    const exp = now + this.ttlSeconds;
    const token = await new SignJWT({ role: user.role, name: user.name, email: user.email })
      .setProtectedHeader({ alg: 'HS256', typ: 'JWT' })
      .setSubject(user.id)
      .setIssuer(ISSUER)
      .setAudience(AUDIENCE)
      .setIssuedAt(now)
      .setExpirationTime(exp)
      .setJti(randomUUID())
      .sign(this.key);
    return { token, expiresAt: new Date(exp * 1000).toISOString() };
  }

  /** Throws if the token is invalid, expired, or carries unexpected claims. */
  async verify(token: string): Promise<AuthenticatedUser> {
    const { payload } = await jwtVerify(token, this.key, {
      issuer: ISSUER,
      audience: AUDIENCE,
      algorithms: ['HS256'],
    });
    return claimsSchema.parse(payload);
  }
}

/**
 * Two seeded demo users. Passwords come from env vars (hashed at startup), never
 * from source code. Production: an identity provider (Cognito / Entra ID / Okta)
 * with MFA, and these become OIDC claims instead of a local table.
 */
import { randomBytes } from 'node:crypto';
import type { Role } from '../rbac.js';
import { hashPassword, verifyPassword } from './password.js';

export interface PublicUser {
  id: string;
  email: string;
  name: string;
  role: Role;
}

interface StoredUser extends PublicUser {
  passwordHash: string;
}

export class UserStore {
  private constructor(
    private readonly users: readonly StoredUser[],
    // Verified against when the e-mail is unknown, so a login attempt costs the same
    // scrypt work either way and response time does not reveal which e-mails exist.
    private readonly dummyHash: string,
  ) {}

  static async seed(passwords: { clinician: string; admin: string }): Promise<UserStore> {
    const users: StoredUser[] = [
      {
        id: 'u-clinician-1',
        email: 'clinician@medidoc.test',
        name: 'Dr. Demo Clinician',
        role: 'clinician',
        passwordHash: await hashPassword(passwords.clinician),
      },
      {
        id: 'u-admin-1',
        email: 'admin@medidoc.test',
        name: 'Demo Admin',
        role: 'admin',
        passwordHash: await hashPassword(passwords.admin),
      },
    ];
    return new UserStore(users, await hashPassword(randomBytes(16).toString('hex')));
  }

  async authenticate(email: string, password: string): Promise<PublicUser | null> {
    const user = this.users.find((u) => u.email === email.trim().toLowerCase());
    const ok = await verifyPassword(password, user?.passwordHash ?? this.dummyHash);
    return user && ok ? toPublic(user) : null;
  }
}

function toPublic({ id, email, name, role }: StoredUser): PublicUser {
  return { id, email, name, role };
}

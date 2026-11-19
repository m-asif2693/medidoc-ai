/**
 * Audit trail at the gateway.
 *
 * Division of labour (no duplicate rows):
 *  - The AI service audits *data access* (document upload/list/view/delete, FHIR
 *    export, chat) with the outcome, using the identity the gateway forwards.
 *  - The gateway audits what only it sees: logins (success and failure), rejected
 *    tokens, RBAC denials (403), rate-limit hits (429), audit-log reads, and the
 *    SMART on FHIR (EHR) actions.
 * Both write to the same append-only `audit_logs` table.
 */
import { isIP } from 'node:net';
import type { Pool } from 'pg';

export interface AuditEntry {
  userId: string;
  role: string;
  action: string;
  resource?: string | null;
  ip?: string | null;
  statusCode?: number | null;
}

export interface AuditRecord {
  id: number;
  userId: string;
  role: string;
  action: string;
  resource: string | null;
  ip: string | null;
  statusCode: number | null;
  createdAt: string;
}

export interface AuditQuery {
  limit: number;
  offset: number;
  userId?: string | undefined;
  action?: string | undefined;
  since?: Date | undefined;
  until?: Date | undefined;
}

export interface AuditPage {
  items: AuditRecord[];
  total: number;
}

export interface AuditStore {
  record(entry: AuditEntry): Promise<void>;
  list(query: AuditQuery): Promise<AuditPage>;
}

/** Normalise "::ffff:10.0.0.1" and drop anything that isn't an IP (column is INET). */
export function normaliseIp(ip: string | null | undefined): string | null {
  if (!ip) return null;
  const candidate = ip.startsWith('::ffff:') ? ip.slice(7) : ip;
  return isIP(candidate) ? candidate : null;
}

export class PgAuditStore implements AuditStore {
  constructor(private readonly pool: Pool) {}

  async record(entry: AuditEntry): Promise<void> {
    await this.pool.query(
      `INSERT INTO audit_logs (user_id, role, action, resource, ip, status_code)
       VALUES ($1, $2, $3, $4, $5::inet, $6)`,
      [
        entry.userId.slice(0, 128),
        entry.role.slice(0, 64),
        entry.action,
        entry.resource ?? null,
        normaliseIp(entry.ip),
        entry.statusCode ?? null,
      ],
    );
  }

  async list(query: AuditQuery): Promise<AuditPage> {
    const where: string[] = [];
    const params: unknown[] = [];
    const add = (sql: string, value: unknown) => {
      params.push(value);
      where.push(sql.replace('?', `$${params.length}`));
    };
    if (query.userId) add('user_id = ?', query.userId);
    if (query.action) add('action = ?', query.action);
    if (query.since) add('created_at >= ?', query.since);
    if (query.until) add('created_at < ?', query.until);
    const filter = where.length ? `WHERE ${where.join(' AND ')}` : '';

    params.push(query.limit, query.offset);
    const { rows } = await this.pool.query(
      `SELECT id, user_id, role, action, resource, host(ip) AS ip, status_code, created_at,
              count(*) OVER () AS total
       FROM audit_logs ${filter}
       ORDER BY id DESC
       LIMIT $${params.length - 1} OFFSET $${params.length}`,
      params,
    );
    return {
      total: rows.length ? Number(rows[0].total) : 0,
      items: rows.map((r) => ({
        id: Number(r.id),
        userId: r.user_id,
        role: r.role,
        action: r.action,
        resource: r.resource,
        ip: r.ip,
        statusCode: r.status_code,
        createdAt: new Date(r.created_at).toISOString(),
      })),
    };
  }
}

/** In-memory implementation for tests and for running without a database. */
export class MemoryAuditStore implements AuditStore {
  readonly entries: AuditRecord[] = [];

  async record(entry: AuditEntry): Promise<void> {
    this.entries.push({
      id: this.entries.length + 1,
      userId: entry.userId,
      role: entry.role,
      action: entry.action,
      resource: entry.resource ?? null,
      ip: normaliseIp(entry.ip),
      statusCode: entry.statusCode ?? null,
      createdAt: new Date().toISOString(),
    });
  }

  async list(query: AuditQuery): Promise<AuditPage> {
    const matching = this.entries
      .filter((e) => !query.userId || e.userId === query.userId)
      .filter((e) => !query.action || e.action === query.action)
      .filter((e) => !query.since || new Date(e.createdAt) >= query.since)
      .filter((e) => !query.until || new Date(e.createdAt) < query.until)
      .sort((a, b) => b.id - a.id);
    return {
      total: matching.length,
      items: matching.slice(query.offset, query.offset + query.limit),
    };
  }
}

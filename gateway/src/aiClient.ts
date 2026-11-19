/**
 * Client for the internal AI service.
 *
 * Every call carries:
 *  - X-Internal-Token: proves the call comes from the gateway (the AI service rejects
 *    requests without it), which is what makes the identity headers trustworthy;
 *  - X-User-Id / X-User-Role: the identity verified from the user's JWT, used by the
 *    AI service for its audit trail;
 *  - X-Forwarded-For / X-Request-Id: client IP for audit, correlation id for tracing.
 */
import type { Response as ExpressResponse } from 'express';

export interface Identity {
  userId: string;
  role: string;
  ip: string | null;
  requestId: string;
}

export interface ForwardOptions {
  body?: string | AsyncIterable<Uint8Array> | null;
  contentType?: string;
  contentLength?: string;
  timeoutMs?: number;
}

export class UpstreamUnavailableError extends Error {
  constructor(cause: unknown) {
    super('AI service unavailable', { cause });
  }
}

export class AiServiceClient {
  constructor(
    private readonly baseUrl: string,
    private readonly internalToken: string,
    private readonly fetchImpl: typeof fetch = fetch,
  ) {}

  async request(
    identity: Identity,
    method: string,
    path: string,
    options: ForwardOptions = {},
  ): Promise<Response> {
    const headers: Record<string, string> = {
      'x-internal-token': this.internalToken,
      'x-user-id': identity.userId,
      'x-user-role': identity.role,
      'x-request-id': identity.requestId,
      accept: 'application/json',
    };
    if (identity.ip) headers['x-forwarded-for'] = identity.ip;
    if (options.contentType) headers['content-type'] = options.contentType;
    if (options.contentLength) headers['content-length'] = options.contentLength;

    try {
      return await this.fetchImpl(new URL(path, this.baseUrl), {
        method,
        headers,
        // Streams (multipart uploads) are passed through without buffering.
        body: options.body ?? null,
        ...(options.body && typeof options.body !== 'string' ? { duplex: 'half' } : {}),
        signal: AbortSignal.timeout(options.timeoutMs ?? 60_000),
      } as RequestInit);
    } catch (err) {
      throw new UpstreamUnavailableError(err);
    }
  }

  async health(): Promise<boolean> {
    try {
      const res = await this.fetchImpl(new URL('/health', this.baseUrl), {
        signal: AbortSignal.timeout(3_000),
      });
      return res.ok;
    } catch {
      return false;
    }
  }
}

/** Copy an upstream response (status, content type, body) onto the Express response. */
export async function relay(upstream: Response, res: ExpressResponse): Promise<void> {
  res.status(upstream.status);
  const contentType = upstream.headers.get('content-type');
  if (contentType) res.setHeader('content-type', contentType);
  if (upstream.status === 204) {
    res.end();
    return;
  }
  res.send(Buffer.from(await upstream.arrayBuffer()));
}

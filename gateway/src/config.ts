/**
 * Configuration from environment variables only, validated at startup.
 * Secrets have no defaults: the gateway refuses to start without them.
 * Error messages name the variable, never its value.
 */
import { z } from 'zod';

const schema = z.object({
  NODE_ENV: z.enum(['development', 'test', 'production']).default('development'),
  PORT: z.coerce.number().int().positive().default(4000),
  // Case-insensitive: the shared .env uses the Python convention (INFO).
  LOG_LEVEL: z
    .string()
    .default('info')
    .transform((s) => s.toLowerCase())
    .pipe(z.enum(['debug', 'info', 'warn', 'error'])),

  // --- secrets --------------------------------------------------------------
  DATABASE_URL: z.string().min(1),
  JWT_SECRET: z.string().min(32, 'JWT_SECRET must be at least 32 characters'),
  INTERNAL_API_TOKEN: z.string().min(32, 'INTERNAL_API_TOKEN must be at least 32 characters'),
  DEMO_CLINICIAN_PASSWORD: z.string().min(8),
  DEMO_ADMIN_PASSWORD: z.string().min(8),

  // --- services -------------------------------------------------------------
  AI_SERVICE_URL: z.url().default('http://localhost:8000'),
  JWT_TTL_SECONDS: z.coerce.number().int().positive().default(3600),
  // Comma-separated list of browser origins allowed by CORS.
  WEB_ORIGIN: z.string().default('http://localhost:3000'),
  // Number of reverse-proxy hops in front of the gateway (1 behind an ALB), so
  // req.ip is the real client address rather than the proxy's.
  TRUST_PROXY: z.coerce.number().int().min(0).default(0),
  MAX_UPLOAD_MB: z.coerce.number().positive().default(20),

  // --- SMART on FHIR (EHR integration) --------------------------------------
  SMART_FHIR_BASE_URL: z.url().default('https://launch.smarthealthit.org/v/r4/fhir'),
  SMART_CLIENT_ID: z.string().min(1).default('medidoc-demo'),
  SMART_REDIRECT_URI: z.url().default('http://localhost:4000/fhir/callback'),
  SMART_SCOPES: z
    .string()
    .default('launch/patient openid fhirUser patient/Patient.read patient/Observation.write'),
  // Where the browser is sent after the EHR authorization completes.
  SMART_APP_REDIRECT: z.url().default('http://localhost:3000/ehr'),
});

export type Config = z.infer<typeof schema>;

export function loadConfig(env: NodeJS.ProcessEnv = process.env): Config {
  const parsed = schema.safeParse(env);
  if (!parsed.success) {
    const problems = parsed.error.issues
      .map((issue) => `  ${issue.path.join('.')}: ${issue.message}`)
      .join('\n');
    throw new Error(`Invalid gateway configuration:\n${problems}`);
  }
  return parsed.data;
}

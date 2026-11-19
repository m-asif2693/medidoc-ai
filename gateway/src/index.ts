import pg from 'pg';
import { AiServiceClient } from './aiClient.js';
import { createApp } from './app.js';
import { PgAuditStore } from './audit.js';
import { TokenService } from './auth/tokens.js';
import { UserStore } from './auth/users.js';
import { loadConfig } from './config.js';
import { createLogger } from './logger.js';
import { SmartClient, SmartStateStore } from './smart.js';

const config = loadConfig();
const logger = createLogger(config.LOG_LEVEL);
const pool = new pg.Pool({ connectionString: config.DATABASE_URL, max: 5 });

const app = createApp({
  config,
  logger,
  users: await UserStore.seed({
    clinician: config.DEMO_CLINICIAN_PASSWORD,
    admin: config.DEMO_ADMIN_PASSWORD,
  }),
  tokens: new TokenService(config.JWT_SECRET, config.JWT_TTL_SECONDS),
  audit: new PgAuditStore(pool),
  ai: new AiServiceClient(config.AI_SERVICE_URL, config.INTERNAL_API_TOKEN),
  smart: new SmartClient({
    fhirBaseUrl: config.SMART_FHIR_BASE_URL,
    clientId: config.SMART_CLIENT_ID,
    redirectUri: config.SMART_REDIRECT_URI,
    scopes: config.SMART_SCOPES,
  }),
  smartState: new SmartStateStore(),
});

const server = app.listen(config.PORT, () => {
  logger.info('gateway listening', { port: config.PORT, ai_service: config.AI_SERVICE_URL });
});

// Graceful shutdown (ECS sends SIGTERM before stopping a task).
for (const signal of ['SIGTERM', 'SIGINT'] as const) {
  process.on(signal, () => {
    logger.info('shutting down', { signal });
    server.close(() => void pool.end().finally(() => process.exit(0)));
  });
}

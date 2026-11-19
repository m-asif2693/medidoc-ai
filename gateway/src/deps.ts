import type { AiServiceClient } from './aiClient.js';
import type { AuditStore } from './audit.js';
import type { TokenService } from './auth/tokens.js';
import type { UserStore } from './auth/users.js';
import type { Config } from './config.js';
import type { Logger } from './logger.js';
import type { SmartClient, SmartStateStore } from './smart.js';

/** Everything the routes need, injected (tests swap in fakes). */
export interface Deps {
  config: Config;
  logger: Logger;
  users: UserStore;
  tokens: TokenService;
  audit: AuditStore;
  ai: AiServiceClient;
  smart: SmartClient;
  smartState: SmartStateStore;
}

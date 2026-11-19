import { describe, expect, it } from 'vitest';
import { loadConfig } from '../src/config.js';

const REQUIRED = {
  DATABASE_URL: 'postgres://x',
  JWT_SECRET: 'j'.repeat(32),
  INTERNAL_API_TOKEN: 't'.repeat(32),
  DEMO_CLINICIAN_PASSWORD: 'clinician-pass',
  DEMO_ADMIN_PASSWORD: 'admin-pass',
};

describe('loadConfig', () => {
  it('applies defaults and accepts the Python-style LOG_LEVEL from the shared .env', () => {
    const config = loadConfig({ ...REQUIRED, LOG_LEVEL: 'INFO' });
    expect(config.LOG_LEVEL).toBe('info');
    expect(config.PORT).toBe(4000);
    expect(config.SMART_FHIR_BASE_URL).toBe('https://launch.smarthealthit.org/v/r4/fhir');
  });

  it('fails fast on missing or weak secrets without echoing values', () => {
    const weak = 'short-secret';
    expect(() => loadConfig({ ...REQUIRED, JWT_SECRET: weak })).toThrow(/JWT_SECRET/);
    try {
      loadConfig({ ...REQUIRED, JWT_SECRET: weak });
    } catch (err) {
      expect(String(err)).not.toContain(weak);
    }
    const { INTERNAL_API_TOKEN: _omit, ...missing } = REQUIRED;
    expect(() => loadConfig(missing)).toThrow(/INTERNAL_API_TOKEN/);
  });
});

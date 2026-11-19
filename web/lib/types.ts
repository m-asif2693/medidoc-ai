// Shapes returned by the gateway (which relays the AI service's API).

export type Role = 'clinician' | 'admin';

export interface User {
  id: string;
  email: string;
  name: string;
  role: Role;
}

export interface Session {
  token: string;
  expiresAt: string;
  user: User;
  permissions: string[];
}

export type Flag = 'H' | 'L' | 'normal';

export interface LabResult {
  test_name: string;
  value: number | string | null;
  unit: string | null;
  reference_range: string | null;
  flag: Flag;
  loinc_code: string | null;
}

export interface LabReport {
  patient_ref: string | null;
  report_date: string | null;
  tests: LabResult[];
}

export interface DocumentSummary {
  id: string;
  filename: string;
  content_type: string;
  page_count: number;
  created_at: string;
  extraction_status: 'succeeded' | 'failed';
  test_count: number;
}

export interface DocumentDetail extends DocumentSummary {
  chunk_count: number;
  ocr_provider: string;
  extracted: LabReport | null;
  extraction_error: string | null;
}

export interface UploadResult extends DocumentDetail {
  duplicate: boolean;
}

export interface Citation {
  document_id: string;
  filename: string;
  page: number;
  snippet: string;
  quote_verified: boolean;
}

export interface ChatResponse {
  answer: string;
  found: boolean;
  citations: Citation[];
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

export interface AuditPage {
  items: AuditRecord[];
  total: number;
  limit: number;
  offset: number;
}

export interface EhrSession {
  connected: boolean;
  patientId?: string;
  scope?: string;
  expiresAt?: string;
  fhirBaseUrl: string;
}

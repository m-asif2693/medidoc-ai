/**
 * Role-based access control: roles map to permissions, routes require permissions.
 * Routes never check roles directly, so adding a role (e.g. "nurse") is a one-line
 * change here rather than a hunt through every handler.
 */
export type Role = 'clinician' | 'admin';

export type Permission =
  | 'documents:upload'
  | 'documents:read' // list, detail, FHIR export
  | 'documents:delete'
  | 'chat:query'
  | 'chat:debug' // include_context: see the raw retrieved chunks
  | 'audit:read'
  | 'ehr:connect'; // SMART on FHIR launch, read Patient, write Observations

const CLINICIAN: readonly Permission[] = [
  'documents:upload',
  'documents:read',
  'chat:query',
  'ehr:connect',
];

export const ROLE_PERMISSIONS: Record<Role, ReadonlySet<Permission>> = {
  clinician: new Set(CLINICIAN),
  admin: new Set<Permission>([...CLINICIAN, 'documents:delete', 'chat:debug', 'audit:read']),
};

export const ROLES = Object.keys(ROLE_PERMISSIONS) as Role[];

export function can(role: Role, permission: Permission): boolean {
  return ROLE_PERMISSIONS[role]?.has(permission) ?? false;
}

export function permissionsOf(role: Role): Permission[] {
  return [...(ROLE_PERMISSIONS[role] ?? [])];
}

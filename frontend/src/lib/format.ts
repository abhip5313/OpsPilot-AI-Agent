export function formatTime(iso: string | null | undefined): string {
  if (!iso) return "-";
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "-" : date.toLocaleString();
}

/** Only operators and above may start an analysis (the API says 403 to a viewer). Login off: everybody. */
export function canOperate(authRequired: boolean, role: string | undefined): boolean {
  if (!authRequired) return true;
  return role === "operator" || role === "approver" || role === "admin";
}
/** Deciding, dry runs and executing need the approver role (login off: everybody). */
export function canApprove(authRequired: boolean, role: string | undefined): boolean {
  if (!authRequired) return true;
  return role === "approver" || role === "admin";
}

/** The rule of the API for a person's name (2 to 60 characters). */
export const PERSON_PATTERN = /^[A-Za-z0-9][A-Za-z0-9 ._@-]{1,59}$/;
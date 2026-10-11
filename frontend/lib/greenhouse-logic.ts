/** Pure helpers for the Greenhouse settings card (no React). */

export const GREENHOUSE_POLL_MS = 3000;
export const CREATE_ROLE = "__create__";
export const NO_ROLE = "__none__";

interface ErrLike {
  code?: string;
  detail?: string;
  message?: string;
}

const fallback = (e: unknown) => {
  const x = (e ?? {}) as ErrLike;
  return x.detail || x.message || "Something went wrong";
};

export function greenhouseErrorMessage(e: unknown): string {
  switch ((e as ErrLike)?.code) {
    case "greenhouse_auth_failed":
      return "Greenhouse rejected these credentials. Use a Harvest v3 (OAuth) client id and secret with the jobs, applications, candidates and attachments scopes.";
    case "greenhouse_unreachable":
      return "Couldn't reach Greenhouse. Try again in a moment.";
    case "greenhouse_rate_limited":
      return "Greenhouse is rate limiting requests. Try again in a minute.";
    case "no_mapped_jobs":
      return "Map at least one Greenhouse job to a role first.";
    case "bad_greenhouse_user_id":
      return "User ids are numbers. Use the numeric Greenhouse user id.";
    case "role_exists":
      return "A role with that name already exists. Map the job to it instead.";
    case "conflict":
      return "A sync is already running.";
    default:
      return fallback(e);
  }
}

export function credentialsError(clientId: string, secret: string): string | null {
  if (!clientId.trim()) return "Enter the client id.";
  if (!secret.trim()) return "Enter the client secret.";
  return null;
}

/** Numeric Greenhouse user id, or empty. */
export function userIdError(raw: string): string | null {
  const v = raw.trim();
  return v === "" || /^\d{1,20}$/.test(v) ? null : "Use the numeric Greenhouse user id.";
}

export function greenhouseHint(hint: string | null | undefined): string {
  const tail = hint?.replace(/^[….]+/, "");
  return tail ? `Client secret ending in …${tail}` : "Credentials are saved";
}

export interface StatsLike {
  created?: number;
  updated?: number;
  resumes?: number;
  linked?: number;
  resume_rejected?: number;
  resume_errors?: number;
}

/** One-line summary of the last sync's counts (never candidate data). */
export function statsSummary(s: StatsLike | null | undefined): string {
  if (!s) return "";
  const parts = [`${s.created ?? 0} new`, `${s.updated ?? 0} moved`, `${s.resumes ?? 0} resumes`];
  if (s.linked) parts.push(`${s.linked} linked to existing`);
  if (s.resume_rejected) parts.push(`${s.resume_rejected} resumes rejected`);
  if (s.resume_errors) parts.push(`${s.resume_errors} resume downloads will be retried`);
  return parts.join(", ");
}

/** Validates the inline "create role from job" fields. */
export function createRoleError(level: string, years: string): string | null {
  if (!level.trim()) return "Enter a level (for example Senior).";
  if (!/^\d{1,2}$/.test(years.trim()) || Number(years) > 60) return "Years must be a whole number from 0 to 60.";
  return null;
}

import { req } from "./api";

export interface GreenhouseSyncStats {
  jobs?: number;
  applications?: number;
  created?: number;
  linked?: number;
  updated?: number;
  skipped_erased?: number;
  skipped_rejected?: number;
  resumes?: number;
  resume_rejected?: number;
  resume_errors?: number;
}

/** The credential is never returned: only a connected flag and the last 4 characters of the secret. */
export interface GreenhouseStatus {
  connected: boolean;
  hint?: string | null;
  sub_user_id?: string | null;
  status?: "idle" | "syncing" | "ok" | "error" | null;
  last_sync_at?: string | null;
  last_error?: string | null;
  last_stats?: GreenhouseSyncStats | null;
  mapped_jobs?: number;
  push_enabled?: boolean;
  push_user_id?: string | null;
  last_push_error?: string | null;
}

export interface GreenhouseJob {
  id: string;
  name: string;
  status: string | null;
  role_id: number | null;
}

export type GreenhouseMapBody =
  | { role_id: number }
  | { create_role: { name?: string; experience_level: string; experience_required_years: number } };

const body = (method: string, data?: unknown): RequestInit => ({
  method,
  ...(data === undefined ? {} : { body: JSON.stringify(data) }),
});

export const greenhouseApi = {
  status: (org: number) => req<GreenhouseStatus>(`/orgs/${org}/greenhouse`),
  connect: (org: number, data: { client_id: string; client_secret: string; sub_user_id?: string | null }) =>
    req<GreenhouseStatus>(`/orgs/${org}/greenhouse`, body("PUT", data)),
  disconnect: (org: number) => req<GreenhouseStatus>(`/orgs/${org}/greenhouse`, body("DELETE")),
  settings: (org: number, data: { push_enabled?: boolean; push_user_id?: string | null }) =>
    req<GreenhouseStatus>(`/orgs/${org}/greenhouse/settings`, body("PATCH", data)),
  jobs: (org: number) => req<{ jobs: GreenhouseJob[] }>(`/orgs/${org}/greenhouse/jobs`),
  mapJob: (org: number, jobId: string, data: GreenhouseMapBody) =>
    req<{ gh_job_id: string; role_id: number }>(`/orgs/${org}/greenhouse/jobs/${jobId}/mapping`, body("PUT", data)),
  unmapJob: (org: number, jobId: string) => req<void>(`/orgs/${org}/greenhouse/jobs/${jobId}/mapping`, body("DELETE")),
  sync: (org: number) => req<{ id: number; status: string }>(`/orgs/${org}/greenhouse/sync`, body("POST")),
};

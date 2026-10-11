"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { greenhouseApi, type GreenhouseMapBody } from "../api-greenhouse";
import { useAuthStore } from "../auth-store";
import { GREENHOUSE_POLL_MS } from "../greenhouse-logic";

export const ghKeys = {
  status: (org: number | null) => ["integrations", org, "greenhouse"] as const,
  jobs: (org: number | null) => ["integrations", org, "greenhouse", "jobs"] as const,
};

const useOrg = () => useAuthStore((s) => s.currentOrgId);

function useInvalidate() {
  const qc = useQueryClient();
  return (...keys: (readonly unknown[])[]) => Promise.all(keys.map((queryKey) => qc.invalidateQueries({ queryKey })));
}

export function useGreenhouse(forcePoll = false) {
  const org = useOrg();
  return useQuery({
    queryKey: ghKeys.status(org),
    queryFn: () => greenhouseApi.status(org as number),
    enabled: org != null,
    // poll while a sync runs so status and last error update by themselves
    refetchInterval: (q) => (forcePoll || q.state.data?.status === "syncing" ? GREENHOUSE_POLL_MS : false),
  });
}

export function useGreenhouseJobs(enabled: boolean) {
  const org = useOrg();
  return useQuery({
    queryKey: ghKeys.jobs(org),
    queryFn: () => greenhouseApi.jobs(org as number),
    select: (d) => d.jobs,
    enabled: org != null && enabled,
    retry: false,
  });
}

export function useConnectGreenhouse() {
  const org = useOrg();
  const inv = useInvalidate();
  return useMutation({
    mutationFn: (data: { client_id: string; client_secret: string; sub_user_id?: string | null }) =>
      greenhouseApi.connect(org as number, data),
    onSuccess: () => inv(ghKeys.status(org)),
  });
}

export function useDisconnectGreenhouse() {
  const org = useOrg();
  const inv = useInvalidate();
  return useMutation({
    mutationFn: () => greenhouseApi.disconnect(org as number),
    onSuccess: () => inv(ghKeys.status(org)),
  });
}

export function useGreenhouseSettings() {
  const org = useOrg();
  const inv = useInvalidate();
  return useMutation({
    mutationFn: (data: { push_enabled?: boolean; push_user_id?: string | null }) => greenhouseApi.settings(org as number, data),
    onSuccess: () => inv(ghKeys.status(org)),
  });
}

export function useMapGreenhouseJob() {
  const org = useOrg();
  const inv = useInvalidate();
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (v: { jobId: string; data: GreenhouseMapBody }) => greenhouseApi.mapJob(org as number, v.jobId, v.data),
    onSuccess: async () => {
      await inv(ghKeys.jobs(org), ghKeys.status(org));
      await qc.invalidateQueries({ queryKey: ["ranking", org, "roles"] }); // a role may have been created
    },
  });
}

export function useUnmapGreenhouseJob() {
  const org = useOrg();
  const inv = useInvalidate();
  return useMutation({
    mutationFn: (jobId: string) => greenhouseApi.unmapJob(org as number, jobId),
    onSuccess: () => inv(ghKeys.jobs(org), ghKeys.status(org)),
  });
}

export function useSyncGreenhouse() {
  const org = useOrg();
  const inv = useInvalidate();
  return useMutation({
    mutationFn: () => greenhouseApi.sync(org as number),
    onSettled: () => inv(ghKeys.status(org)),
  });
}

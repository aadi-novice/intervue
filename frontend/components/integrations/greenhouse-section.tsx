"use client";

import * as React from "react";
import { Button, Card, Icon, Select, Switch, TextField, useSnackbar } from "@/components/m3";
import type { GreenhouseJob, GreenhouseStatus } from "@/lib/api-greenhouse";
import {
  CREATE_ROLE,
  NO_ROLE,
  createRoleError,
  credentialsError,
  greenhouseErrorMessage,
  greenhouseHint,
  statsSummary,
  userIdError,
} from "@/lib/greenhouse-logic";
import {
  useConnectGreenhouse,
  useDisconnectGreenhouse,
  useGreenhouse,
  useGreenhouseJobs,
  useGreenhouseSettings,
  useMapGreenhouseJob,
  useSyncGreenhouse,
  useUnmapGreenhouseJob,
} from "@/lib/queries/greenhouse";
import { useRoles } from "@/lib/queries/ranking";
import { ConfirmDialog, SectionError, SectionHeader, SectionSkeleton, StatusPill } from "./shared";

/** Connect form. The secret is never displayed again after saving; the inputs are cleared. */
export function GreenhouseConnectForm({
  saving,
  serverError,
  onConnect,
}: {
  saving: boolean;
  serverError: string | null;
  onConnect: (v: { client_id: string; client_secret: string; sub_user_id: string | null }) => Promise<boolean>;
}) {
  const [clientId, setClientId] = React.useState("");
  const [secret, setSecret] = React.useState("");
  const [sub, setSub] = React.useState("");
  const [touched, setTouched] = React.useState(false);
  const err = touched ? credentialsError(clientId, secret) : null;
  const subErr = userIdError(sub);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setTouched(true);
    if (credentialsError(clientId, secret) || subErr) return;
    const ok = await onConnect({ client_id: clientId.trim(), client_secret: secret.trim(), sub_user_id: sub.trim() || null });
    if (ok) {
      setClientId("");
      setSecret("");
      setSub("");
      setTouched(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      <p className="body-s text-on-surface-variant">
        Create Harvest v3 (OAuth) credentials in Greenhouse under Configure, Dev Center, API credential management. Harvest v1/v2 API keys no
        longer work.
      </p>
      <TextField label="Client id" autoComplete="off" spellCheck={false} value={clientId} onChange={(e) => setClientId(e.target.value)} maxLength={200} />
      <TextField
        label="Client secret"
        type="password"
        autoComplete="off"
        spellCheck={false}
        value={secret}
        onChange={(e) => setSecret(e.target.value)}
        maxLength={500}
        error={err ?? undefined}
        supportingText={!err ? "Stored encrypted and never shown again." : undefined}
      />
      <TextField
        label="Acting user id (optional)"
        inputMode="numeric"
        value={sub}
        onChange={(e) => setSub(e.target.value)}
        maxLength={20}
        error={subErr ?? undefined}
        supportingText={!subErr ? "Numeric Greenhouse user the token acts as. Leave empty for the credential's own service user." : undefined}
      />
      {serverError && (
        <p role="alert" className="body-s text-error">
          {serverError}
        </p>
      )}
      <Button type="submit" loading={saving} icon="link">
        Connect Greenhouse
      </Button>
    </form>
  );
}

export interface RoleOption {
  id: number;
  name: string;
}

/** One Greenhouse job: pick an existing role, create one from the job, or stop importing. */
export function JobMappingRow({
  job,
  roles,
  busy,
  onMap,
  onUnmap,
}: {
  job: GreenhouseJob;
  roles: RoleOption[];
  busy: boolean;
  onMap: (jobId: string, data: { role_id: number } | { create_role: { experience_level: string; experience_required_years: number } }) => void;
  onUnmap: (jobId: string) => void;
}) {
  const [choice, setChoice] = React.useState<string>(job.role_id != null ? String(job.role_id) : NO_ROLE);
  const [level, setLevel] = React.useState("");
  const [years, setYears] = React.useState("");
  const [touched, setTouched] = React.useState(false);
  const createErr = touched ? createRoleError(level, years) : null;

  const pick = (v: string) => {
    setChoice(v);
    if (v === NO_ROLE) {
      if (job.role_id != null) onUnmap(job.id);
    } else if (v !== CREATE_ROLE) {
      onMap(job.id, { role_id: Number(v) });
    }
  };

  return (
    <tr className="border-t border-outline-variant align-top">
      <td className="py-3 pe-3">
        <div className="label-l text-on-surface">{job.name}</div>
        <div className="body-s text-on-surface-variant">#{job.id}</div>
      </td>
      <td className="py-3">
        <Select
          label="Intervue role"
          value={choice}
          disabled={busy}
          onValueChange={pick}
          options={[
            { value: NO_ROLE, label: "Not imported" },
            ...roles.map((r) => ({ value: String(r.id), label: r.name })),
            { value: CREATE_ROLE, label: "Create role from this job..." },
          ]}
        />
        {choice === CREATE_ROLE && (
          <div className="mt-2 space-y-2">
            <p className="body-s text-on-surface-variant">The role takes the job&apos;s name and description. Set the level and years.</p>
            <div className="flex flex-wrap gap-2">
              <TextField label="Level" value={level} onChange={(e) => setLevel(e.target.value)} maxLength={50} containerClassName="w-40" />
              <TextField label="Years" inputMode="numeric" value={years} onChange={(e) => setYears(e.target.value)} maxLength={2} containerClassName="w-28" />
            </div>
            {createErr && (
              <p role="alert" className="body-s text-error">
                {createErr}
              </p>
            )}
            <Button
              size="sm"
              variant="tonal"
              loading={busy}
              onClick={() => {
                setTouched(true);
                if (createRoleError(level, years)) return;
                onMap(job.id, { create_role: { experience_level: level.trim(), experience_required_years: Number(years) } });
              }}
            >
              Create and map
            </Button>
          </div>
        )}
      </td>
    </tr>
  );
}

export function GreenhouseConnected({
  status,
  jobs,
  jobsError,
  roles,
  mapBusy,
  syncing,
  onMap,
  onUnmap,
  onSync,
  onPush,
  onDisconnect,
}: {
  status: GreenhouseStatus;
  jobs: GreenhouseJob[] | undefined;
  jobsError: string | null;
  roles: RoleOption[];
  mapBusy: boolean;
  syncing: boolean;
  onMap: React.ComponentProps<typeof JobMappingRow>["onMap"];
  onUnmap: (jobId: string) => void;
  onSync: () => void;
  onPush: (v: { push_enabled?: boolean; push_user_id?: string | null }) => void;
  onDisconnect: () => void;
}) {
  const [pushUser, setPushUser] = React.useState(status.push_user_id ?? "");
  const pushErr = userIdError(pushUser);
  const running = syncing || status.status === "syncing";
  const lastSync = status.last_sync_at ? new Date(status.last_sync_at).toLocaleString() : null;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center gap-3">
        <StatusPill tone="success">Connected</StatusPill>
        <span className="body-s text-on-surface-variant">{greenhouseHint(status.hint)}</span>
        <Button variant="text" icon="link_off" className="ms-auto text-error" onClick={onDisconnect}>
          Disconnect
        </Button>
      </div>

      <section aria-label="Sync status" className="space-y-2">
        <div className="flex flex-wrap items-center gap-3">
          {running ? (
            <StatusPill tone="warning">Syncing...</StatusPill>
          ) : status.status === "error" ? (
            <StatusPill tone="error">Last sync failed</StatusPill>
          ) : lastSync ? (
            <StatusPill tone="success">Synced</StatusPill>
          ) : (
            <StatusPill tone="neutral">Not synced yet</StatusPill>
          )}
          <span className="body-s text-on-surface-variant" data-testid="gh-last-sync">
            {lastSync ? `Last sync ${lastSync}. ${statsSummary(status.last_stats)}` : "Syncs automatically every 30 minutes once a job is mapped."}
          </span>
          <Button variant="tonal" icon="sync" loading={running} disabled={!status.mapped_jobs} onClick={onSync}>
            Sync now
          </Button>
        </div>
        {status.last_error && (
          <p role="alert" className="flex items-start gap-2 rounded-md bg-error-container p-3 body-m text-on-error-container" data-testid="gh-last-error">
            <Icon name="error" size={20} />
            <span>{status.last_error}</span>
          </p>
        )}
      </section>

      <section aria-label="Job mapping" className="space-y-2">
        <h3 className="title-s text-on-surface">Job mapping</h3>
        <p className="body-s text-on-surface-variant">
          Only mapped jobs are imported. Candidates arrive with their latest resume, which is parsed and ranked like an upload. Rejected applications are skipped.
        </p>
        {jobsError ? (
          <p role="alert" className="body-s text-error">
            {jobsError}
          </p>
        ) : jobs === undefined ? (
          <p className="body-s text-on-surface-variant">Loading Greenhouse jobs...</p>
        ) : jobs.length === 0 ? (
          <p className="body-s text-on-surface-variant">No open jobs found in Greenhouse.</p>
        ) : (
          <table className="w-full text-start">
            <thead className="sr-only">
              <tr>
                <th>Greenhouse job</th>
                <th>Intervue role</th>
              </tr>
            </thead>
            <tbody>
              {jobs.map((j) => (
                <JobMappingRow key={`${j.id}:${j.role_id}`} job={j} roles={roles} busy={mapBusy} onMap={onMap} onUnmap={onUnmap} />
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section aria-label="Push-back" className="space-y-2">
        <h3 className="title-s text-on-surface">Post results back to Greenhouse</h3>
        <Switch
          label="Add a private note with the AI score and summary after each analysis"
          checked={status.push_enabled ?? false}
          onCheckedChange={(c) => onPush({ push_enabled: c === true })}
        />
        <p className="body-s text-on-surface-variant">Off by default. The note is admin-only and has no candidate name or email.</p>
        <div className="flex flex-wrap items-start gap-2">
          <TextField
            label="Note author user id (optional)"
            inputMode="numeric"
            value={pushUser}
            onChange={(e) => setPushUser(e.target.value)}
            maxLength={20}
            error={pushErr ?? undefined}
            containerClassName="w-72"
          />
          <Button
            variant="tonal"
            disabled={!!pushErr || pushUser.trim() === (status.push_user_id ?? "")}
            onClick={() => onPush({ push_user_id: pushUser.trim() || null })}
          >
            Save author
          </Button>
        </div>
        {status.last_push_error && (
          <p role="alert" className="body-s text-error" data-testid="gh-push-error">
            Last push failed: {status.last_push_error}
          </p>
        )}
      </section>
    </div>
  );
}

export function GreenhouseSection() {
  const snackbar = useSnackbar();
  const [waiting, setWaiting] = React.useState(false);
  const gh = useGreenhouse(waiting);
  const connected = gh.data?.connected === true;
  const jobs = useGreenhouseJobs(connected);
  const roles = useRoles();
  const connect = useConnectGreenhouse();
  const disconnect = useDisconnectGreenhouse();
  const settings = useGreenhouseSettings();
  const map = useMapGreenhouseJob();
  const unmap = useUnmapGreenhouseJob();
  const sync = useSyncGreenhouse();
  const [serverError, setServerError] = React.useState<string | null>(null);
  const [confirm, setConfirm] = React.useState(false);

  // stop forcing polls once the worker has picked the sync up and finished
  React.useEffect(() => {
    if (waiting && gh.data?.status && gh.data.status !== "syncing" && gh.data.last_sync_at) {
      const t = setTimeout(() => setWaiting(false), 15_000);
      return () => clearTimeout(t);
    }
  }, [waiting, gh.data?.status, gh.data?.last_sync_at]);

  const onConnect = (v: { client_id: string; client_secret: string; sub_user_id: string | null }) =>
    new Promise<boolean>((resolve) => {
      setServerError(null);
      connect.mutate(v, {
        onSuccess: () => {
          snackbar.show("Greenhouse connected");
          resolve(true);
        },
        onError: (e) => {
          setServerError(greenhouseErrorMessage(e));
          resolve(false);
        },
      });
    });

  const fail = (e: unknown) => snackbar.show(greenhouseErrorMessage(e));

  return (
    <section aria-labelledby="int-greenhouse" className="space-y-4">
      <SectionHeader
        id="int-greenhouse"
        title="Greenhouse"
        description="Import candidates and resumes from Greenhouse jobs you map to roles, kept in sync every 30 minutes. One-way: nothing is changed in Greenhouse unless you turn on result notes."
      />
      {gh.isLoading ? (
        <SectionSkeleton label="Loading Greenhouse settings" />
      ) : gh.isError || !gh.data ? (
        <SectionError message={greenhouseErrorMessage(gh.error)} onRetry={() => gh.refetch()} />
      ) : (
        <Card variant="outlined" className="p-4">
          {connected ? (
            <GreenhouseConnected
              status={gh.data}
              jobs={jobs.data}
              jobsError={jobs.isError ? greenhouseErrorMessage(jobs.error) : null}
              roles={(roles.data ?? []).map((r) => ({ id: r.id, name: r.name }))}
              mapBusy={map.isPending || unmap.isPending}
              syncing={sync.isPending}
              onMap={(jobId, data) => map.mutate({ jobId, data }, { onSuccess: () => snackbar.show("Job mapped"), onError: fail })}
              onUnmap={(jobId) => unmap.mutate(jobId, { onSuccess: () => snackbar.show("Job unmapped"), onError: fail })}
              onSync={() =>
                sync.mutate(undefined, {
                  onSuccess: () => {
                    setWaiting(true);
                    snackbar.show("Sync started");
                  },
                  onError: fail,
                })
              }
              onPush={(v) => settings.mutate(v, { onSuccess: () => snackbar.show("Greenhouse settings saved"), onError: fail })}
              onDisconnect={() => setConfirm(true)}
            />
          ) : (
            <GreenhouseConnectForm saving={connect.isPending} serverError={serverError} onConnect={onConnect} />
          )}
        </Card>
      )}
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        icon="link_off"
        title="Disconnect Greenhouse?"
        description="Intervue forgets the credentials and job mappings and stops syncing. Candidates already imported stay."
        confirmLabel="Disconnect"
        busy={disconnect.isPending}
        onConfirm={() =>
          disconnect.mutate(undefined, {
            onSuccess: () => {
              setConfirm(false);
              snackbar.show("Greenhouse disconnected");
            },
            onError: (e) => {
              setConfirm(false);
              fail(e);
            },
          })
        }
      />
    </section>
  );
}

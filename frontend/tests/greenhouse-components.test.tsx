import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SnackbarProvider } from "@/components/m3/snackbar";
import { useAuthStore } from "@/lib/auth-store";
import type { GreenhouseStatus } from "@/lib/api-greenhouse";

vi.stubGlobal(
  "ResizeObserver",
  class {
    observe() {}
    unobserve() {}
    disconnect() {}
  },
);

// Radix Select needs these DOM APIs, which jsdom lacks.
Element.prototype.scrollIntoView = vi.fn();
Element.prototype.hasPointerCapture = vi.fn(() => false);
Element.prototype.releasePointerCapture = vi.fn();

const api = vi.hoisted(() => ({
  status: vi.fn(),
  connect: vi.fn(),
  disconnect: vi.fn(),
  settings: vi.fn(),
  jobs: vi.fn(),
  mapJob: vi.fn(),
  unmapJob: vi.fn(),
  sync: vi.fn(),
}));
vi.mock("@/lib/api-greenhouse", () => ({ greenhouseApi: api }));
vi.mock("@/lib/queries/ranking", () => ({
  useRoles: () => ({ data: [{ id: 7, name: "Backend Engineer" }] }),
}));

import { GreenhouseSection } from "@/components/integrations/greenhouse-section";
import {
  createRoleError,
  credentialsError,
  greenhouseErrorMessage,
  greenhouseHint,
  statsSummary,
  userIdError,
} from "@/lib/greenhouse-logic";

const SECRET = "super-secret-ABCD";

const status = (over: Partial<GreenhouseStatus> = {}): GreenhouseStatus => ({
  connected: true,
  hint: "…ABCD",
  status: "ok",
  mapped_jobs: 1,
  push_enabled: false,
  push_user_id: null,
  last_sync_at: "2026-10-11T10:00:00Z",
  last_error: null,
  last_stats: { created: 3, updated: 1, resumes: 2 },
  ...over,
});

function wrap(ui: React.ReactNode) {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={qc}>
      <SnackbarProvider>{ui}</SnackbarProvider>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  useAuthStore.setState({ currentOrgId: 1, orgs: [{ id: 1, name: "Acme", slug: "acme", role: "admin", settings: {} }] });
  api.jobs.mockResolvedValue({
    jobs: [
      { id: "101", name: "Backend Engineer", status: "open", role_id: 7 },
      { id: "102", name: "Designer", status: "open", role_id: null },
    ],
  });
});

describe("greenhouse logic", () => {
  it("validates credentials and user ids", () => {
    expect(credentialsError("", "x")).toMatch(/client id/);
    expect(credentialsError("a", " ")).toMatch(/client secret/);
    expect(credentialsError("a", "b")).toBeNull();
    expect(userIdError("")).toBeNull();
    expect(userIdError("123")).toBeNull();
    expect(userIdError("12a")).not.toBeNull();
  });
  it("validates the create-role fields", () => {
    expect(createRoleError("", "3")).not.toBeNull();
    expect(createRoleError("Senior", "x")).not.toBeNull();
    expect(createRoleError("Senior", "61")).not.toBeNull();
    expect(createRoleError("Senior", "5")).toBeNull();
  });
  it("maps error codes and formats hints and stats", () => {
    expect(greenhouseErrorMessage({ code: "greenhouse_auth_failed" })).toMatch(/Harvest v3/);
    expect(greenhouseErrorMessage({ code: "no_mapped_jobs" })).toMatch(/Map at least one/);
    expect(greenhouseErrorMessage({ code: "other", detail: "boom" })).toBe("boom");
    expect(greenhouseHint("…ABCD")).toBe("Client secret ending in …ABCD");
    expect(statsSummary({ created: 2, updated: 1, resumes: 2, resume_rejected: 1 })).toBe(
      "2 new, 1 moved, 2 resumes, 1 resumes rejected",
    );
  });
});

describe("GreenhouseSection", () => {
  it("validates before calling the API", async () => {
    api.status.mockResolvedValue({ connected: false });
    wrap(<GreenhouseSection />);
    await screen.findByLabelText("Client id");
    fireEvent.click(screen.getByRole("button", { name: "Connect Greenhouse" }));
    expect(await screen.findByText("Enter the client id.")).toBeInTheDocument();
    expect(api.connect).not.toHaveBeenCalled();
  });

  it("connects, clears the secret and only shows the last 4 characters", async () => {
    api.status.mockResolvedValue({ connected: false });
    api.connect.mockResolvedValue(status());
    wrap(<GreenhouseSection />);
    fireEvent.change(await screen.findByLabelText("Client id"), { target: { value: "cid" } });
    const secret = screen.getByLabelText("Client secret") as HTMLInputElement;
    expect(secret.type).toBe("password");
    fireEvent.change(secret, { target: { value: SECRET } });
    api.status.mockResolvedValue(status());
    fireEvent.click(screen.getByRole("button", { name: "Connect Greenhouse" }));
    await waitFor(() => expect(api.connect).toHaveBeenCalled());
    expect(api.connect.mock.calls[0][1]).toEqual({ client_id: "cid", client_secret: SECRET, sub_user_id: null });
    expect(await screen.findByText(/Client secret ending in …ABCD/)).toBeInTheDocument();
    expect(document.body.innerHTML).not.toContain(SECRET);
  });

  it("shows the server error for rejected credentials", async () => {
    api.status.mockResolvedValue({ connected: false });
    api.connect.mockRejectedValue(Object.assign(new Error("x"), { code: "greenhouse_auth_failed", status: 422 }));
    wrap(<GreenhouseSection />);
    fireEvent.change(await screen.findByLabelText("Client id"), { target: { value: "cid" } });
    fireEvent.change(screen.getByLabelText("Client secret"), { target: { value: "nope" } });
    fireEvent.click(screen.getByRole("button", { name: "Connect Greenhouse" }));
    expect(await screen.findByText(/Greenhouse rejected these credentials/)).toBeInTheDocument();
  });

  it("lists the Greenhouse jobs with their current mapping", async () => {
    api.status.mockResolvedValue(status());
    api.mapJob.mockResolvedValue({ gh_job_id: "102", role_id: 7 });
    wrap(<GreenhouseSection />);
    expect(await screen.findByText("Designer")).toBeInTheDocument();
    expect(screen.getByText("Backend Engineer", { selector: ".label-l" })).toBeInTheDocument();
  });

  it("creates a role from a job after validating level and years", async () => {
    api.status.mockResolvedValue(status());
    api.mapJob.mockResolvedValue({ gh_job_id: "102", role_id: 9 });
    wrap(<GreenhouseSection />);
    await screen.findByText("Designer");
    const triggers = screen.getAllByRole("combobox");
    fireEvent.keyDown(triggers[1], { key: "Enter" });
    fireEvent.click(await screen.findByRole("option", { name: /Create role from this job/ }));
    fireEvent.click(screen.getByRole("button", { name: "Create and map" }));
    expect(await screen.findByText(/Enter a level/)).toBeInTheDocument();
    expect(api.mapJob).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText("Level"), { target: { value: "Senior" } });
    fireEvent.change(screen.getByLabelText("Years"), { target: { value: "5" } });
    fireEvent.click(screen.getByRole("button", { name: "Create and map" }));
    await waitFor(() => expect(api.mapJob).toHaveBeenCalled());
    expect(api.mapJob.mock.calls[0].slice(1)).toEqual([
      "102",
      { create_role: { experience_level: "Senior", experience_required_years: 5 } },
    ]);
  });

  it("shows sync status and last error, and Sync now starts a sync", async () => {
    api.status.mockResolvedValue(status({ status: "error", last_error: "Greenhouse rejected these credentials" }));
    api.sync.mockResolvedValue({ id: 1, status: "queued" });
    wrap(<GreenhouseSection />);
    expect(await screen.findByTestId("gh-last-error")).toHaveTextContent("rejected these credentials");
    expect(screen.getByTestId("gh-last-sync")).toHaveTextContent("3 new, 1 moved, 2 resumes");
    fireEvent.click(screen.getByRole("button", { name: "Sync now" }));
    await waitFor(() => expect(api.sync).toHaveBeenCalledWith(1));
  });

  it("disables Sync now until a job is mapped", async () => {
    api.status.mockResolvedValue(status({ mapped_jobs: 0, last_sync_at: null, last_stats: null }));
    wrap(<GreenhouseSection />);
    expect(await screen.findByRole("button", { name: "Sync now" })).toBeDisabled();
  });

  it("push-back is off by default and the toggle saves", async () => {
    api.status.mockResolvedValue(status());
    api.settings.mockResolvedValue(status({ push_enabled: true }));
    wrap(<GreenhouseSection />);
    const sw = await screen.findByRole("switch");
    expect(sw).not.toBeChecked();
    fireEvent.click(sw);
    await waitFor(() => expect(api.settings).toHaveBeenCalledWith(1, { push_enabled: true }));
  });

  it("rejects a non-numeric note author id", async () => {
    api.status.mockResolvedValue(status());
    wrap(<GreenhouseSection />);
    fireEvent.change(await screen.findByLabelText("Note author user id (optional)"), { target: { value: "abc" } });
    expect(await screen.findByText("Use the numeric Greenhouse user id.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save author" })).toBeDisabled();
  });

  it("disconnects after confirming", async () => {
    api.status.mockResolvedValue(status());
    api.disconnect.mockResolvedValue({ connected: false });
    wrap(<GreenhouseSection />);
    fireEvent.click(await screen.findByRole("button", { name: "Disconnect" }));
    const dlg = await screen.findByRole("dialog");
    fireEvent.click(within(dlg).getByRole("button", { name: "Disconnect" }));
    await waitFor(() => expect(api.disconnect).toHaveBeenCalledWith(1));
  });
});

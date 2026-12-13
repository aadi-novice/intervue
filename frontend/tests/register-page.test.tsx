import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "@/lib/api";
import { errorMessage, registerErrorMessage } from "@/lib/queries/auth";

const registerState: { isError: boolean; error: unknown } = { isError: false, error: null };

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));

vi.mock("@/lib/queries/auth", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/lib/queries/auth")>();
  return {
    ...actual,
    useRegister: () => ({ mutate: vi.fn(), isPending: false, ...registerState }),
  };
});

const { default: RegisterPage } = await import("@/app/(auth)/register/page");

describe("Register page", () => {
  beforeEach(() => {
    registerState.isError = false;
    registerState.error = null;
  });

  it("shows the privacy line as real text", () => {
    render(<RegisterPage />);
    expect(screen.getByText(/We store your name and email to run your account\./)).toBeInTheDocument();
    expect(screen.getByText(/uploaded resumes are only visible to your organization/)).toBeInTheDocument();
  });

  it.each([
    [403, "signup_invite_only", "Sign-up is by invitation only. Ask your team admin for an invite, or try the demo."],
    [403, "signup_closed", "Sign-up is closed on this deployment."],
    [429, "rate_limited", "Too many sign-ups from this network. Please try again in an hour."],
  ])("shows the server's message for %s %s", (status, code, detail) => {
    registerState.isError = true;
    registerState.error = new ApiError(status, code, detail);
    render(<RegisterPage />);
    expect(screen.getByRole("alert")).toHaveTextContent(detail);
  });
});

describe("registerErrorMessage", () => {
  it("falls back to the shared mapping for other errors", () => {
    const taken = new ApiError(409, "email_taken", "Email already registered");
    expect(registerErrorMessage(taken)).toBe(errorMessage(taken));
  });
});

import path from "node:path";
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

// The recruiter's whole job in one run: sign up -> role -> rubric -> resumes -> ranking -> compare
// -> transcript -> analysis. Runs against the stub LLM (docker-compose.e2e.yml), so results are
// deterministic and free; the assertions are about the product working, not about model quality.

const ROOT = path.resolve(__dirname, "..", "..");
const RESUMES = ["priya_nair", "karan_desai", "neha_iyer"].map((n) => path.join(ROOT, "samples", "synthetic-resumes", `${n}.pdf`));
const TRANSCRIPT = path.join(ROOT, "samples", "transcripts", "synthetic-priya-nair-backend.txt");

const run = Date.now().toString(36);
const email = `e2e-${run}@example.com`;
const password = `E2e-${run}-Pass!word`;

/** Fails on serious/critical axe violations, listing them so the report says what to fix. */
async function expectAccessible(page: Page, where: string) {
  // Let page transitions finish: even reduced motion cross-fades, and a half-faded page fails contrast.
  await page.waitForFunction(() => document.getAnimations().every((a) => a.playState !== "running"));
  await page.waitForTimeout(400);
  const { violations } = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  const bad = violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  const report = bad.map((v) => `${v.impact} ${v.id}: ${v.help} (${v.nodes.length}x) e.g. ${v.nodes[0]?.html.slice(0, 160)} ${v.nodes[0]?.any[0]?.message ?? ""}`);
  expect.soft(report, `axe on ${where}`).toEqual([]);
}

test("recruiter golden path", async ({ page }) => {
  await test.step("register and create an organization", async () => {
    await page.goto("/register");
    await page.getByLabel("Full name").fill("E2E Recruiter");
    await page.getByLabel("Work email").fill(email);
    await page.getByLabel("Password", { exact: true }).fill(password);
    await expectAccessible(page, "register");
    await page.getByRole("button", { name: /create account|sign up|register/i }).click();
    await page.waitForURL(/\/onboarding/);
    await page.getByLabel("Organization name").fill("E2E Hiring");
    await page.getByRole("button", { name: /create|continue/i }).click();
    await page.waitForURL((u) => !u.pathname.startsWith("/onboarding"));
  });

  let roleUrl = "";
  await test.step("create a role with a job description", async () => {
    await page.goto("/roles/new");
    await page.getByLabel(/Job Title/).fill("Backend Engineer (Python)");
    await page
      .getByLabel("Job description")
      .fill("Backend engineer building Python FastAPI services on PostgreSQL. Writes pytest tests, ships with Docker on AWS.");
    await expectAccessible(page, "new role");
    await page.getByRole("button", { name: "Create role" }).click();
    await page.waitForURL(/\/roles\/\d+/);
    roleUrl = page.url().split("?")[0];
  });

  await test.step("suggest and save a rubric", async () => {
    await page.getByRole("tab", { name: "Rubric" }).click();
    await page.getByRole("button", { name: "Suggest rubric from JD" }).click();
    await expect(page.getByTestId("criterion-row")).toHaveCount(3, { timeout: 60_000 });
    await expectAccessible(page, "rubric");
    await page.getByRole("button", { name: "Save rubric" }).click();
    await expect(page.getByText("Unsaved changes")).toHaveCount(0);
  });

  await test.step("upload resumes and get them ranked", async () => {
    await page.getByRole("tab", { name: "Ranking" }).click();
    await page.getByLabel("Choose resume files").setInputFiles(RESUMES);
    await expect(page.getByText(`Finished: 3 processed, 0 failed of 3`)).toBeVisible({ timeout: 120_000 });
    const scored = page.getByText("3 scored of 3 candidates");
    try {
      await expect(scored).toBeVisible({ timeout: 60_000 }); // intake queues a ranking on its own
    } catch {
      await page.getByRole("button", { name: "Rank now" }).click();
      await expect(scored).toBeVisible({ timeout: 120_000 });
    }
    await expect(page.getByLabel(/^Rank 1$/)).toBeVisible();
    await expectAccessible(page, "ranking");
  });

  await test.step("compare two candidates", async () => {
    const boxes = page.getByRole("checkbox", { name: /to compare/ });
    await boxes.nth(0).check();
    await boxes.nth(1).check();
    await page.getByRole("link", { name: "Compare (2)" }).click();
    await page.waitForURL(/\/compare\?/);
    await expect(page.getByText("Compare candidates").first()).toBeVisible();
    await expectAccessible(page, "compare");
  });

  await test.step("upload an interview transcript and analyse it", async () => {
    await page.goto(roleUrl);
    await page.getByRole("tab", { name: "Ranking" }).click();
    await page.getByRole("link", { name: "View profile: Priya Nair" }).click();
    await page.waitForURL(/\/candidate\/\d+/);
    await expectAccessible(page, "candidate");
    await page.getByRole("tab", { name: /Interviews/ }).click();
    await page.locator('input[type="file"][accept*=".txt"]').setInputFiles(TRANSCRIPT);
    await page.waitForURL(/\/interviews\/\d+/, { timeout: 60_000 });
    await page.getByRole("tab", { name: "Analysis" }).click();
    // F19: analysis does not start by itself after a transcript upload yet.
    await page.getByRole("button", { name: "Run analysis" }).click();
    await expect(page.getByText("Resume claim checks")).toBeVisible({ timeout: 120_000 });
    await expect(page.getByText("Key moments")).toBeVisible();
    await expectAccessible(page, "interview analysis");
  });

  expect(roleUrl).toMatch(/\/roles\/\d+$/);
});

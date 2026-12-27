import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";

const ADDRESS = "10 Test Street, Manhattan, NY 10001";
const SECTIONS = ["Score", "Map", "Routes", "Assumptions", "Schedules", "Download"];

const calculate = (page: Page) => page.getByRole("button", { name: "Calculate", exact: true });
const score = (page: Page) => page.getByRole("heading", { name: /^Score/ });
const problem = (page: Page) => page.locator("#problem");

async function fill(page: Page, address: string, version = "LEED v5") {
  await page.goto("/");
  await page.getByLabel("New York City address").fill(address);
  await page.getByRole("radio", { name: new RegExp(`^${version} `) }).check();
}

async function results(page: Page) {
  await fill(page, "10 TEST STREET");
  await calculate(page).click();
  await expect(score(page)).toBeFocused();
}

async function accessible(page: Page) {
  const { violations } = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa", "best-practice"])
    .analyze();
  expect(violations.map((v) => [v.id, v.nodes.map((n) => n.target)])).toEqual([]);
}

test("full flow", async ({ page, context }) => {
  const outside: string[] = [];
  const errors: string[] = [];
  page.on("request", (r) => {
    if (!/^(http:\/\/127\.0\.0\.1:8765\/|blob:|data:)/.test(r.url())) outside.push(r.url());
    if (/test/i.test(new URL(r.url()).search + new URL(r.url()).pathname)) outside.push(r.url());
  });
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));

  await page.goto("/");
  await expect(page.getByText("Not affiliated with USGBC")).toBeVisible();
  await expect(page.getByRole("radio")).toHaveCount(3);
  await expect(page.locator("input:checked")).toHaveCount(0);
  await expect(calculate(page)).toBeDisabled();
  await expect(page.getByRole("navigation")).toHaveCount(0);

  await page.getByRole("combobox").pressSequentially("10 test");
  await page.getByRole("option", { name: ADDRESS }).click();
  await expect(page.getByRole("combobox")).toHaveValue(ADDRESS);
  await expect(calculate(page)).toBeDisabled();
  await page.getByRole("radio", { name: /LEED v5/ }).check();
  await calculate(page).click();

  for (const label of ["Finding stops", "Counting trips", "Scoring"])
    await expect(page.locator(".progress .now")).toContainText(label);

  await expect(score(page)).toBeFocused();
  await expect(score(page)).toBeInViewport();
  await expect(score(page)).toHaveText("Score 1 of 4 points");
  await expect(page.getByText("Needs 8 more weekend trips")).toBeVisible();
  await expect(page.locator("main section h2")).toHaveText([
    /^Score/, "Map", "Routes", /^Assumptions/, "Schedules", "Download",
  ]); // prettier-ignore

  const rows = page.locator("#routes ~ table tbody tr");
  await expect(rows).toHaveCount(2);
  await expect(rows.first()).toContainText("B1");
  await expect(rows.first()).toContainText("0.124 mi");
  await expect(rows.first()).toContainText("80");
  await expect(page.getByText(/PATH/).first()).toBeVisible();
  await expect(page.locator(".map canvas")).toBeVisible();
  await expect(page.getByRole("img", { name: "Subway" }).first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Download PDF" })).toBeEnabled();

  expect(outside).toEqual([]);
  expect(errors).toEqual([]);
  expect(new URL(page.url()).pathname + new URL(page.url()).hash).toBe("/");
  expect(await context.cookies()).toEqual([]);
});

test("keyboard only", async ({ page }) => {
  const press = (key: string) => page.keyboard.press(key);
  const tabTo = async (name: RegExp) => {
    for (let i = 0; i < 40; i++) {
      await press("Tab");
      const text = await page.evaluate(() => {
        const e = document.activeElement as HTMLInputElement;
        return `${e.getAttribute("aria-label") ?? ""} ${e.labels?.[0]?.textContent ?? ""} ${e.textContent}`;
      });
      if (name.test(text)) return;
    }
    throw new Error(`Tab never reached ${name}`);
  };
  await page.goto("/");
  await expect(page.getByRole("radio")).toHaveCount(3);
  await tabTo(/New York City address/);
  await page.keyboard.type("10 test");
  await expect(page.getByRole("listbox")).toBeVisible();
  await press("ArrowDown");
  await expect(page.getByRole("option").first()).toHaveAttribute("aria-selected", "true");
  await press("Escape");
  await expect(page.getByRole("listbox")).toBeHidden();
  await press("ArrowDown");
  await press("Enter");
  await expect(page.getByRole("combobox")).toHaveValue(ADDRESS);
  await tabTo(/LEED v4 /);
  await press("ArrowDown");
  await press("ArrowDown");
  await expect(page.getByRole("radio", { name: /LEED v5/ })).toBeChecked();
  await tabTo(/^\s*Calculate/);
  await press("Enter");
  await expect(score(page)).toBeFocused();

  await page.keyboard.press("Shift+Tab");
  await expect(page.getByRole("link", { name: "Download" })).toBeFocused();
  await page.getByRole("link", { name: "Map", exact: true }).focus();
  await press("Enter");
  await expect(page.locator("#map")).toBeFocused();
  await expect(page.locator(".site-pin")).toBeVisible();
  await tabTo(/Building entrance pin/);
  await press("ArrowRight");
  await expect(page.getByText("Pin moved 25 feet east.")).toBeVisible();
  await expect(page.getByText("Out of date.", { exact: true })).toBeVisible();
  await tabTo(/Recalculate from the pin/);
  await press("Enter");
  await expect(score(page)).toBeFocused();
  await expect(page.getByText("Out of date.", { exact: true })).toBeHidden();
  await expect(page.getByText(/pin moved 25 feet/)).toBeVisible();
  await tabTo(/Nearby stops that were not counted/);
  await press("Enter");
  await expect(page.getByText("farther than 0.25 mi")).toBeVisible();
  await tabTo(/B1 from/);
  await press("Enter");
  await expect(page.getByText(/Monday, .*: 80 trips/)).toBeVisible();
});

test("focus is never hidden behind the section links", async ({ page }) => {
  await results(page);
  for (const back of [false, true]) {
    for (let i = 0; i < 22; i++) {
      await page.keyboard.press(back ? "Shift+Tab" : "Tab");
      const covered = await page.evaluate(() => {
        const e = document.activeElement!;
        const bar = document.querySelector(".sticky")!;
        if (e === document.body || bar.contains(e) || e.closest("form, header, footer")) return "";
        const b = bar.getBoundingClientRect();
        const r = e.getBoundingClientRect();
        return r.bottom <= b.bottom && b.top <= 0 ? e.outerHTML.slice(0, 80) : "";
      });
      expect(covered).toBe("");
    }
  }
});

test("section links move to each section without changing the address", async ({ page }) => {
  await results(page);
  for (const name of SECTIONS) {
    await page.getByRole("navigation").getByRole("link", { name }).click();
    const heading = page.locator("main section h2", { hasText: new RegExp(`^${name}`) });
    await expect(heading).toBeFocused();
    await expect(heading).toBeInViewport();
  }
  expect(page.url()).toBe("http://127.0.0.1:8765/");
});

test("changing an input marks results out of date, and changing back clears it", async ({
  page,
}) => {
  await results(page);
  const old = page.getByText("Out of date.", { exact: true });
  const note = page.locator("#download-note");
  await expect(old).toBeHidden();
  await page.getByRole("radio", { name: /LEED v4\.1/ }).check();
  await expect(old).toBeVisible();
  await expect(note).toContainText("out of date");
  await expect(page.getByRole("button", { name: "Download PDF" })).toBeDisabled();
  await page.getByRole("radio", { name: /LEED v5/ }).check();
  await expect(old).toBeHidden();
  await page.getByRole("combobox").fill("99 REMOTE STREET");
  await expect(old).toBeVisible();
  await page.getByRole("button", { name: "Recalculate", exact: true }).click();
  await expect(page.getByText("No transit stop counts for this address.")).toBeVisible();
  await expect(old).toBeHidden();
  await expect(score(page)).toHaveText("Score 0 of 4 points");
});

test("dragging the pin and recalculating changes the walk", async ({ page }) => {
  await results(page);
  await page.getByRole("link", { name: "Map", exact: true }).click();
  const pin = page.locator(".site-pin");
  await expect(pin).toBeInViewport();
  await page.waitForTimeout(500); // the scroll settles
  const box = (await pin.boundingBox())!;
  const [x, y] = [box.x + box.width / 2, box.y + box.height / 2];
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + 30, y, { steps: 5 });
  await page.mouse.up();
  await expect(page.getByText("Pin moved.")).toBeVisible();
  await page.getByRole("button", { name: "Recalculate from the pin" }).click();
  await expect(page.getByText(/with the pin moved \d+ feet/)).toBeVisible();
  await expect(page.locator("#routes ~ table tbody tr").first()).not.toContainText("0.124 mi");
  await page.getByRole("button", { name: "Reset" }).click();
  await expect(page.getByText("Out of date.", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Recalculate from the pin" }).click();
  await expect(page.locator("#routes ~ table tbody tr").first()).toContainText("0.124 mi");
});

test("confirming the entrance is asked for and reaches the results", async ({ page }) => {
  await results(page);
  const missing = page.getByText("Entrance not confirmed.");
  const box = page.getByRole("checkbox", { name: /functional entrance/ });
  await expect(missing).toBeVisible();
  await box.check();
  await expect(page.getByText("Out of date.", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Recalculate from the pin" }).click();
  await expect(score(page)).toBeFocused();
  await expect(missing).toBeHidden();
  await expect(page.getByText("Done: Functional entrance confirmed")).toBeVisible();
  // Moving the pin takes the confirmation back.
  await page.getByRole("button", { name: "East" }).click();
  await expect(box).not.toBeChecked();
});

test("a second entrance can be added, moved, used and removed", async ({ page }) => {
  await results(page);
  const rows = page.locator("#routes ~ table tbody tr");
  await expect(rows).toHaveCount(2);
  await page.getByRole("button", { name: "Add another entrance" }).click();
  await expect(page.locator(".site-pin")).toHaveCount(2);
  await expect(page.getByRole("radio", { name: "Entrance 2" })).toBeChecked();
  await expect(page.getByText("Out of date.", { exact: true })).toBeVisible();
  // It starts 100 feet east. Ten more moves put it 350 feet closer to B2.
  for (let i = 0; i < 10; i++) await page.getByRole("button", { name: "East" }).click();
  await page.getByRole("checkbox", { name: /Every pin is at a functional entrance/ }).check();
  await page.getByRole("button", { name: "Recalculate from the pins" }).click();
  await expect(score(page)).toBeFocused();
  await expect(page.getByText(/measured from 2 entrances/)).toBeVisible();
  await expect(rows).toHaveCount(3);
  await expect(rows.filter({ hasText: "B2" })).toContainText("from entrance 2");
  await expect(page.getByText("Done: Functional entrances confirmed")).toBeVisible();
  await expect(page.locator(".site-pin")).toHaveCount(2);

  await page.getByRole("radio", { name: "Entrance 1" }).check();
  await page.getByRole("button", { name: "Remove entrance 1" }).click();
  await expect(page.locator(".site-pin")).toHaveCount(1);
  await page.getByRole("button", { name: "Reset" }).click();
  await page.getByRole("button", { name: "Recalculate from the pin", exact: true }).click();
  await expect(rows).toHaveCount(2);
});

test("saying that nearby transit was checked reaches the results", async ({ page }) => {
  await results(page);
  const box = page.getByRole("checkbox", { name: /compared nearby transit/ });
  await expect(page.getByText("To do: Nearby transit compared")).toBeVisible();
  await expect(page.getByText(/not LEED-verified/).first()).toBeVisible();
  await box.check();
  await expect(page.getByText("Out of date.", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Recalculate with this answer" }).click();
  await expect(score(page)).toBeFocused();
  await expect(page.getByText("Done: Nearby transit compared")).toBeVisible();
  // A known missing service still makes the result incomplete.
  await expect(page.getByText("Known missing service.")).toBeVisible();
  // The answer was for this place, so moving the pin takes it back.
  await page.getByRole("button", { name: "East" }).click();
  await expect(box).not.toBeChecked();
});

test("LEED v4 shows the weekend average and the share of each route", async ({ page }) => {
  await fill(page, "10 TEST STREET", "LEED v4");
  await calculate(page).click();
  await expect(score(page)).toBeFocused();
  await expect(page.getByText(/averaged as v4 requires/)).toBeVisible();
  await fill(page, "10 TEST STREET");
  await calculate(page).click();
  await expect(page.getByText(/up to 6 points through its other options/)).toBeVisible();
  await page.getByText("Trips by route, day and direction").click();
  await expect(page.locator(".ledger tbody tr").first()).toContainText("50.0%");
});

for (const [address, message] of [
  ["77 NOWHERE STREET", "We couldn't find that address."],
  ["10 TEST STREET, NJ", "That location is outside New York City."],
  ["down", "The city's address search isn't answering."],
] as const) {
  test(`error: ${message}`, async ({ page }) => {
    await fill(page, address);
    await calculate(page).click();
    await expect(page.locator("form").getByRole("alert")).toContainText(message);
    await expect(problem(page).locator("p").last()).not.toBeEmpty();
    await expect(page.getByRole("navigation")).toHaveCount(0);
  });
}

test("several matches can be chosen from", async ({ page }) => {
  await fill(page, "20 TWIN STREET");
  await calculate(page).click();
  await expect(problem(page)).toContainText("more than one place");
  await accessible(page);
  await problem(page)
    .getByRole("button", { name: /Brooklyn/ })
    .click();
  await expect(score(page)).toBeFocused();
  await expect(page.locator("main section").first()).toContainText("Brooklyn, NY 11201");
});

for (const [name, status, body, message] of [
  [
    "rate limit",
    429,
    { code: "rate_limited", message: "Too many requests.", next_step: "Wait." },
    "Too many requests.",
  ],
  ["server down", 502, null, "We couldn't reach the server."],
] as const) {
  test(`error: ${name} keeps the old results`, async ({ page }) => {
    await results(page);
    await page.route("**/api/calculate", (route) =>
      route.fulfill({ status, body: body ? JSON.stringify({ error: body }) : "oops" }),
    );
    await calculate(page).click();
    await expect(page.locator("form").getByRole("alert")).toContainText(message);
    await expect(score(page)).toHaveText("Score 1 of 4 points");
  });
}

test("a broken connection mid-way is reported", async ({ page }) => {
  await fill(page, "10 TEST STREET");
  await page.route("**/api/calculate", (route) => route.fulfill({ body: '{"step":"locating"}\n' }));
  await calculate(page).click();
  await expect(page.locator("form").getByRole("alert")).toContainText(
    "We couldn't reach the server.",
  );
  await expect(calculate(page)).toBeEnabled();
});

test("results still work without a map", async ({ page }) => {
  await page.addInitScript(() => {
    HTMLCanvasElement.prototype.getContext = () => null;
  });
  await results(page);
  await expect(page.getByText("The map can't be drawn in this browser.")).toBeVisible();
  await expect(page.locator("#routes ~ table tbody tr")).toHaveCount(2);
});

for (const colorScheme of ["light", "dark"] as const) {
  test(`accessibility checks, ${colorScheme}`, async ({ page }) => {
    await page.emulateMedia({ colorScheme });
    await page.goto("/");
    await expect(page.getByRole("radio")).toHaveCount(3);
    await accessible(page);
    await page.getByRole("combobox").pressSequentially("20 twin");
    await expect(page.getByRole("listbox")).toBeVisible();
    await page.keyboard.press("ArrowDown");
    await accessible(page);
    await results(page);
    await expect(page.locator(".map canvas")).toBeVisible();
    for (const summary of await page.locator("section > details > summary").all())
      await summary.click();
    await accessible(page);
    await page.getByRole("button", { name: "North" }).click();
    await expect(page.getByText("Out of date.", { exact: true })).toBeVisible();
    await accessible(page);
  });
}

test("theme can be switched by hand", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/");
  await page.getByRole("button", { name: "Use dark theme" }).click();
  await expect(page.locator("body")).toHaveCSS("background-color", "rgb(18, 20, 22)");
  await expect(page.getByRole("button", { name: "Use light theme" })).toBeVisible();
});

test("fits a 320 pixel wide screen, as when zoomed to 400%", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  await results(page);
  for (const summary of await page.locator("section > details > summary").all())
    await summary.click();
  // The page uses the visitor's system font. DejaVu Sans is the widest common one.
  for (const font of ["system-ui", "DejaVu Sans"]) {
    const extra = await page.evaluate((name) => {
      document.documentElement.style.fontFamily = name;
      return document.documentElement.scrollWidth - document.documentElement.clientWidth;
    }, font);
    expect(extra, font).toBe(0);
  }
});

/** The text of a PDF, read by the project's own Python so no extra package is needed. */
const READ_PDF = `
import sys
from pypdf import PdfReader
print(" ".join(" ".join(p.extract_text() for p in PdfReader(sys.argv[1]).pages).split()))
`;

// Text extraction drops some spaces between blocks.
const squash = (text: string) => text.replace(/\s/g, "");

test("the PDF has the same totals as the screen", async ({ page }) => {
  await results(page);
  const numbers = await page.locator(".facts dd:nth-of-type(1)").allTextContents();
  const total = await page.locator("#routes ~ table tfoot td").allTextContents();
  const rows = await page
    .locator("#routes ~ table tbody tr")
    .evaluateAll((all) =>
      all.map((row) => [...row.children].slice(-3).map((cell) => cell.textContent!.trim())),
    );
  const points = (await score(page).textContent())!.replace("Score ", "");

  const waiting = page.waitForEvent("download");
  await page.getByRole("button", { name: "Download PDF" }).click();
  const download = await waiting;
  expect(download.suggestedFilename()).toBe("leed-v5-transit-estimate.pdf");
  await expect(page.getByText("The PDF has been downloaded.")).toBeVisible();

  const text = execFileSync("uv", ["run", "python", "-c", READ_PDF, await download.path()], {
    cwd: "..",
    encoding: "utf8",
  });
  expect(squash(text)).toContain(squash(points));
  expect(squash(text)).toContain(squash(`Weekday trips ${numbers[0]} `));
  expect(squash(text)).toContain(squash(`Weekend trips ${numbers[1]} `));
  expect(squash(text)).toContain(squash(`Margin to next tier ${numbers[2]} `));
  expect(squash(text)).toContain(squash(`Total trips ${total.join(" ")}`));
  expect(rows).toHaveLength(2);
  for (const row of rows) expect(squash(text)).toContain(squash(row.join(" ")));
});

test("an expired result explains what to do", async ({ page }) => {
  await results(page);
  await page.route("**/api/report", (route) =>
    route.fulfill({
      status: 404,
      json: {
        error: {
          code: "result_expired",
          message: "These results have expired.",
          next_step: "Press Calculate again, then download the report.",
        },
      },
    }),
  );
  await page.getByRole("button", { name: "Download PDF" }).click();
  await expect(page.locator("#download ~ [role=alert]")).toContainText("expired");
  await accessible(page);
});

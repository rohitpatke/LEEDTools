import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "e2e",
  fullyParallel: true,
  timeout: 15_000,
  reporter: "list",
  use: { baseURL: "http://127.0.0.1:8765" },
  projects: [
    {
      name: "desktop",
      use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 800 } },
    },
    { name: "mobile", use: { ...devices["Pixel 7"] } },
  ],
  webServer: {
    command: "uv run python tests/serve_fake_city.py",
    cwd: "..",
    url: "http://127.0.0.1:8765/api/health",
  },
});

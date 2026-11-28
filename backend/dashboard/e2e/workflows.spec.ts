import { expect, test } from "@playwright/test";

test("operator signs in, reviews an incident and requests a marshal", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const event = {
    id: 42,
    property_id: 1,
    camera_id: 1,
    event_type: "INTRUSION",
    object_type: "person",
    confidence: 0.94,
    timestamp: "2026-11-28T12:00:00Z",
    severity: "HIGH",
    status: "CONFIRMED",
    reason: "Owner confirmed restricted zone intrusion",
    metadata: {},
  };
  const assignments: unknown[] = [];
  await page.route("**/api/v1/**", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    if (request.headers()["authorization"] !== "Bearer browser-test-token")
      return route.fulfill({
        status: 401,
        json: { error: { message: "Authentication required" } },
      });
    if (url.pathname.endsWith("/cameras"))
      return route.fulfill({
        json: [
          {
            id: 1,
            property_id: 1,
            name: "Front door",
            frigate_camera_name: "front_door",
            enabled: false,
            location: "Main entrance",
          },
        ],
      });
    if (url.pathname.endsWith("/tracks")) return route.fulfill({ json: {} });
    if (url.pathname.endsWith("/events"))
      return route.fulfill({
        json: { items: [event], total: 1, page: 1, page_size: 25 },
      });
    if (url.pathname.endsWith("/history"))
      return route.fulfill({
        json: [
          {
            id: 1,
            new_status: "CONFIRMED",
            actor_subject: "owner",
            reason: "Reviewed recording",
            occurred_at: event.timestamp,
          },
        ],
      });
    if (url.pathname.endsWith("/evidence")) return route.fulfill({ json: [] });
    if (url.pathname.endsWith("/dispatch/assignments"))
      return route.fulfill({ json: assignments });
    if (url.pathname.endsWith("/incidents/42"))
      return route.fulfill({ json: event });
    if (url.pathname.endsWith("/incidents/42/dispatch")) {
      expect(request.postDataJSON().reason).toBe(
        "Owner confirmed the entrance breach",
      );
      const row = {
        id: 7,
        security_event_id: 42,
        marshal_profile_id: 2,
        status: "OFFERED",
        expires_at: "2099-01-01T00:00:00Z",
        version: 1,
      };
      assignments.push(row);
      return route.fulfill({ json: row });
    }
    return route.fulfill({
      status: 404,
      json: { error: { message: "Unexpected test API request" } },
    });
  });
  await page.goto("/");
  await page
    .getByLabel("Access token", { exact: true })
    .fill("browser-test-token");
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  await page.getByRole("button", { name: "Events", exact: true }).click();
  await page.getByRole("button", { name: "Details #42" }).click();
  await expect(
    page.getByRole("heading", { name: "Incident #42 · INTRUSION" }),
  ).toBeVisible();
  await expect(page.getByText("owner: Reviewed recording")).toBeVisible();
  await page
    .getByLabel("Dispatch or cancellation reason")
    .fill("Owner confirmed the entrance breach");
  await page
    .getByRole("button", { name: "Request marshal", exact: true })
    .click();
  await expect(
    page.getByText(/Assignment #7 · Marshal #2 · OFFERED/),
  ).toBeVisible();
  await page.screenshot({
    path: "test-results/operator-incident.png",
    fullPage: true,
  });
  await page.getByRole("button", { name: "Disconnect", exact: true }).click();
  await expect(page.getByLabel("Access token", { exact: true })).toBeVisible();
  expect(errors).toEqual([]);
});

test("responder accepts and resolves an assignment on a narrow screen", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  let status = "OFFERED";
  let version = 1;
  const row = () => ({
    id: 7,
    security_event_id: 42,
    marshal_profile_id: 2,
    status,
    version,
    expires_at: "2099-01-01T00:00:00Z",
  });
  await page.route("**/api/v1/**", async (route) => {
    const url = new URL(route.request().url());
    if (url.pathname.endsWith("/availability"))
      return route.fulfill({ json: route.request().postDataJSON() });
    if (url.pathname.endsWith("/marshal/assignments"))
      return route.fulfill({ json: [row()] });
    if (url.pathname.endsWith("/incident"))
      return route.fulfill({
        json: {
          incident_id: 42,
          event_type: "INTRUSION",
          severity: "HIGH",
          camera_name: "Front door",
          location: "Main entrance",
          description: "Intruder at the entrance",
          category: "intrusion",
        },
      });
    if (url.pathname.endsWith("/commands")) {
      const body = route.request().postDataJSON();
      expect(body.expected_version).toBe(version);
      status = (
        {
          accept: "ACCEPTED",
          en_route: "EN_ROUTE",
          on_scene: "ON_SCENE",
          resolve: "RESOLVED",
        } as Record<string, string>
      )[body.command];
      version++;
      return route.fulfill({ json: row() });
    }
    return route.fulfill({ status: 404 });
  });
  await page.goto("/?mode=marshal");
  await page.getByLabel("Responder access token").fill("test-marshal-token");
  await page.getByRole("button", { name: "Connect", exact: true }).click();
  await page.getByRole("button", { name: "Go on duty" }).click();
  await page
    .getByRole("button", { name: "Incident details", exact: true })
    .click();
  await expect(page.getByText("Front door · Main entrance")).toBeVisible();
  for (const action of ["accept", "en route", "on scene", "resolve"]) {
    await page
      .getByLabel("Response update")
      .fill(`Responder update: ${action}`);
    await page.getByRole("button", { name: action, exact: true }).click();
  }
  await expect(page.getByText("Assignment #7 · RESOLVED")).toBeVisible();
  await page.screenshot({
    path: "test-results/responder-mobile.png",
    fullPage: true,
  });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
});

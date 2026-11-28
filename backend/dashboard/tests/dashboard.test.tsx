import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Dashboard from "../src/components/Dashboard";
import EventBrowser from "../src/components/EventBrowser";
import IncidentDetail from "../src/components/IncidentDetail";
import MarshalPortal from "../src/components/MarshalPortal";
import {
  eventStreamUrl,
  eventStreamProtocols,
  fetchDashboardData,
  isActiveIncident,
  setAccessToken,
} from "../src/api";
import type { SecurityEvent } from "../src/types";

const apiEvent = {
  id: 1,
  property_id: 1,
  camera_id: 1,
  event_type: "INTRUSION",
  object_type: "person",
  confidence: 0.95,
  timestamp: "2026-11-28T12:00:00Z",
  severity: "HIGH",
  status: "OPEN",
  reason: "Zone breach",
  metadata: {},
};
const event: SecurityEvent = {
  id: "1",
  propertyId: 1,
  cameraId: "1",
  type: "INTRUSION",
  timestamp: apiEvent.timestamp,
  severity: "HIGH",
  status: "OPEN",
};
const page = { items: [apiEvent], total: 1, page: 1, page_size: 25 };
const json = (value: unknown, status = 200) =>
  new Response(JSON.stringify(value), {
    status,
    headers: { "Content-Type": "application/json" },
  });

class FakeSocket {
  static instances: FakeSocket[] = [];
  onopen?: () => void;
  onclose?: () => void;
  onmessage?: (message: { data: string }) => void;
  onerror?: () => void;
  close() {}
  constructor(public url: string) {
    FakeSocket.instances.push(this);
  }
}

beforeEach(() => {
  setAccessToken("");
  FakeSocket.instances = [];
  vi.stubGlobal("WebSocket", FakeSocket);
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string) => {
      if (input.includes("/cameras")) return json([]);
      if (input.includes("/tracks")) return json({});
      if (input.includes("/dispatch/assignments")) return json([]);
      if (input.endsWith("/history") || input.endsWith("/evidence"))
        return json([]);
      return json(page);
    }),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("operator dashboard", () => {
  it("adds bearer auth to REST and WebSocket requests without persistent storage", async () => {
    setAccessToken("private-test-token");
    await fetchDashboardData();
    const call = vi.mocked(fetch).mock.calls[0];
    expect(new Headers(call[1]?.headers).get("Authorization")).toBe(
      "Bearer private-test-token",
    );
    expect(new URL(eventStreamUrl()).searchParams.has("access_token")).toBe(
      false,
    );
    expect(eventStreamProtocols()).toEqual(["bearer", "private-test-token"]);
    expect(localStorage.length).toBe(0);
  });

  it("navigates to real event history and clears data on disconnect", async () => {
    const user = userEvent.setup();
    render(<Dashboard />);
    await screen.findByText("No cameras configured for your properties.");
    await user.click(
      screen.getByRole("button", { name: "Events", exact: true }),
    );
    await screen.findByRole("heading", { name: "Event history" });
    await screen.findByRole("button", { name: "Details #1" });
    await user.click(screen.getByRole("button", { name: "Disconnect" }));
    expect(screen.queryByText("INTRUSION")).toBeNull();
    expect(screen.getByLabelText("Access token")).toBeTruthy();
  });

  it("shows sign-in for an expired token", async () => {
    vi.mocked(fetch).mockImplementation(async () =>
      json({ error: { message: "Session expired" } }, 401),
    );
    render(<Dashboard />);
    await screen.findByRole("heading", { name: "SecurePulse operator access" });
    expect(screen.getByRole("alert").textContent).toContain("Session expired");
  });

  it("filters active alerts in the backend before pagination", async () => {
    render(
      <EventBrowser cameras={[]} alertsOnly onSelect={() => {}} revision={0} />,
    );
    await screen.findByRole("button", { name: "Details #1" });
    expect(String(vi.mocked(fetch).mock.calls[0][0])).toContain(
      "active_alerts=true",
    );
    expect(isActiveIncident({ ...event, status: "DISMISSED" })).toBe(false);
    expect(isActiveIncident({ ...event, status: "CLOSED" })).toBe(false);
  });

  it("submits reviewed incident commands with a reason and refreshes after success", async () => {
    const user = userEvent.setup();
    const changed = vi.fn();
    render(
      <IncidentDetail event={event} onClose={() => {}} onChanged={changed} />,
    );
    await user.type(
      screen.getByLabelText("Reason"),
      "Verified the camera footage",
    );
    await user.click(
      screen.getByRole("button", { name: "acknowledge", exact: true }),
    );
    await waitFor(() => expect(changed).toHaveBeenCalledOnce());
    const call = vi
      .mocked(fetch)
      .mock.calls.find(([url]) => String(url).endsWith("/commands"));
    expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({
      command: "acknowledge",
      reason: "Verified the camera footage",
    });
  });

  it("removes closed incidents from live active alerts", async () => {
    render(<Dashboard />);
    await screen.findByText("No cameras configured for your properties.");
    const socket = FakeSocket.instances.at(-1)!;
    vi.mocked(fetch).mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes("/cameras")) return json([]);
      if (url.includes("/tracks")) return json({});
      if (url.includes("active_alerts"))
        return json({ ...page, items: [], total: 0 });
      return json({ ...page, items: [{ ...apiEvent, status: "DISMISSED" }] });
    });
    const { act } = await import("@testing-library/react");
    await act(async () =>
      socket.onmessage?.({
        data: JSON.stringify({
          type: "security_event",
          data: { ...apiEvent, status: "DISMISSED" },
        }),
      }),
    );
    expect(screen.getByText("No active security alerts")).toBeTruthy();
  });
});

it("shows responder offers and sends versioned acceptance", async () => {
  const row = {
    id: 7,
    security_event_id: 1,
    marshal_profile_id: 2,
    status: "OFFERED",
    version: 1,
    expires_at: "2099-01-01T00:00:00Z",
  };
  vi.mocked(fetch).mockImplementation(async (input) =>
    String(input).endsWith("/marshal/assignments")
      ? json([row])
      : json({ ...row, status: "ACCEPTED", version: 2 }),
  );
  const user = userEvent.setup();
  render(<MarshalPortal />);
  await user.type(
    screen.getByLabelText("Responder access token"),
    "marshal-token",
  );
  await user.click(
    screen.getByRole("button", { name: "Connect", exact: true }),
  );
  await screen.findByRole("heading", { name: "Incident #1" });
  await user.type(
    screen.getByLabelText("Response update"),
    "Responding to the incident",
  );
  await user.click(screen.getByRole("button", { name: "accept", exact: true }));
  await waitFor(() =>
    expect(
      vi
        .mocked(fetch)
        .mock.calls.some(([url]) =>
          String(url).includes("/assignments/7/commands"),
        ),
    ).toBe(true),
  );
  const call = vi
    .mocked(fetch)
    .mock.calls.find(([url]) =>
      String(url).includes("/assignments/7/commands"),
    );
  expect(JSON.parse(String(call?.[1]?.body))).toMatchObject({
    command: "accept",
    expected_version: 1,
  });
});

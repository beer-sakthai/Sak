import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import GatewayPlayground from "@/components/GatewayPlayground";

import { streamResponse } from "./streams";

type Reply = () => Response;

/** Serve a healthy probe plus the given routes; an Error reply is a network failure. */
function stubRoutes(routes: Record<string, Reply | Error>) {
  const fetchMock = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(async (url) => {
    if (url === "/api/gateway/health" && !routes[url]) {
      return Response.json({ ok: true, status: "ok" });
    }
    const reply = routes[url];
    if (reply === undefined) throw new Error(`unexpected request: ${url}`);
    if (reply instanceof Error) throw reply;
    return reply();
  });
  vi.stubGlobal("fetch", fetchMock);
  const callsTo = (url: string) => fetchMock.mock.calls.filter(([called]) => called === url);
  return { callsTo, bodyOf: (url: string) => JSON.parse(callsTo(url)[0][1]?.body as string) };
}

const CHAT = "/api/gateway/chat";
const delta = (content: string) => `data: ${JSON.stringify({ choices: [{ delta: { content } }] })}\n\n`;

async function openAndSend(prompt: string, options: { stream?: boolean } = {}) {
  render(<GatewayPlayground />);
  await screen.findByText(/Live :8080/);
  if (options.stream === false) fireEvent.click(screen.getByLabelText("SSE Stream"));
  const input = screen.getByPlaceholderText(/^Message /);
  fireEvent.change(input, { target: { value: prompt } });
  fireEvent.submit(input);
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("GatewayPlayground chat", () => {
  it("streams a reply and sends the selected persona and prompt", async () => {
    const { bodyOf } = stubRoutes({
      [CHAT]: () => streamResponse([delta("Hello"), delta(" world"), "data: [DONE]\n\n"]),
    });
    await openAndSend("  Hi there  ");

    expect(await screen.findByText("Hello world")).toBeInTheDocument();
    expect(screen.getByText("Hi there")).toBeInTheDocument();
    expect(bodyOf(CHAT)).toEqual({
      model: "sakjules",
      stream: true,
      messages: [
        { role: "system", content: "You are sakjules. Respond accurately." },
        { role: "user", content: "Hi there" },
      ],
    });
    await waitFor(() => expect(screen.getByPlaceholderText(/^Message /)).toBeEnabled());
    expect(screen.getByPlaceholderText(/^Message /)).toHaveValue("");
  });

  it("keeps text from an event split across network chunks", async () => {
    const second = delta(" world");
    stubRoutes({
      [CHAT]: () => streamResponse([delta("Hello"), second.slice(0, 25), second.slice(25)]),
    });
    await openAndSend("Hi");
    expect(await screen.findByText("Hello world")).toBeInTheDocument();
  });

  it("keeps the last event when the stream ends without a newline", async () => {
    stubRoutes({ [CHAT]: () => streamResponse([delta("Hello"), delta(" world").trimEnd()]) });
    await openAndSend("Hi");
    expect(await screen.findByText("Hello world")).toBeInTheDocument();
  });

  it("marks an empty stream as completed", async () => {
    stubRoutes({ [CHAT]: () => streamResponse([": keep-alive\n\n", "data: not json\n\n"]) });
    await openAndSend("Hi");
    expect(await screen.findByText("[Completed]")).toBeInTheDocument();
  });

  it("reads a JSON reply when streaming is off", async () => {
    const { bodyOf } = stubRoutes({
      [CHAT]: () => Response.json({ choices: [{ message: { content: "Plain reply" } }] }),
    });
    await openAndSend("Hi", { stream: false });
    expect(await screen.findByText("Plain reply")).toBeInTheDocument();
    expect(bodyOf(CHAT).stream).toBe(false);
  });

  it.each<[string, Reply | Error, string]>([
    [
      "gateway error",
      () => Response.json({ error: "Upstream failed", detail: "timeout" }, { status: 502 }),
      "❌ Error: Upstream failed (timeout)",
    ],
    [
      "non-JSON error",
      () => new Response("<html>", { status: 502, statusText: "Bad Gateway" }),
      "❌ Error: Gateway connection error (Bad Gateway)",
    ],
    ["network failure", new Error("connection refused"), "❌ Network error: connection refused"],
  ])("shows a %s in the conversation and allows another try", async (_name, reply, text) => {
    stubRoutes({ [CHAT]: reply });
    await openAndSend("Hi");
    expect(await screen.findByText(text)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByPlaceholderText(/^Message /)).toBeEnabled());
  });

  it("sends a quick prompt without clearing the draft", async () => {
    const { bodyOf } = stubRoutes({ [CHAT]: () => streamResponse([delta("An answer")]) });
    render(<GatewayPlayground />);
    await screen.findByText(/Live :8080/);
    fireEvent.change(screen.getByPlaceholderText(/^Message /), { target: { value: "my draft" } });
    fireEvent.click(screen.getByRole("button", { name: "Explain concentric guardrails" }));

    expect(await screen.findByText("An answer")).toBeInTheDocument();
    expect(bodyOf(CHAT).messages[1].content).toBe("Explain concentric guardrails");
    expect(screen.getByPlaceholderText(/^Message /)).toHaveValue("my draft");
  });
});

describe("GatewayPlayground panels", () => {
  it("shows a blocked command with its reason", async () => {
    const { bodyOf } = stubRoutes({
      "/api/gateway/tools": () => Response.json({ status: "blocked", reason: "destructive" }),
    });
    render(<GatewayPlayground />);
    await screen.findByText(/Live :8080/);
    fireEvent.click(screen.getByRole("button", { name: /Destructive/ }));

    expect(await screen.findByText("BLOCKED")).toBeInTheDocument();
    expect(screen.getByText("Reason: destructive")).toBeInTheDocument();
    expect(bodyOf("/api/gateway/tools")).toEqual({
      tool: "run_command",
      arguments: { command: "rm -rf /" },
    });
  });

  it("does not show a failed guardrail probe as blocked", async () => {
    stubRoutes({ "/api/gateway/tools": new Error("connection refused") });
    render(<GatewayPlayground />);
    await screen.findByText(/Live :8080/);
    fireEvent.click(screen.getByRole("button", { name: /Safe: echo/ }));
    expect(await screen.findByText("Status: error")).toBeInTheDocument();
    expect(screen.queryByText("BLOCKED")).not.toBeInTheDocument();
  });

  it("inspects the memory of the selected persona", async () => {
    stubRoutes({
      "/api/gateway/memory?persona=saksee": () =>
        Response.json({ facts_count: 12, observations_count: 7 }),
    });
    render(<GatewayPlayground />);
    await screen.findByText(/Live :8080/);
    fireEvent.click(screen.getByRole("button", { name: /SakSee/ }));
    fireEvent.click(screen.getByRole("button", { name: "Inspect Memory" }));
    expect(await screen.findByText("Facts: 12")).toBeInTheDocument();
    expect(screen.getByText("Observations: 7")).toBeInTheDocument();
  });

  it("runs the chosen team pipeline", async () => {
    const { bodyOf } = stubRoutes({
      "/api/gateway/team": () => Response.json({ status: "success", steps_completed: 3 }),
    });
    render(<GatewayPlayground />);
    await screen.findByText(/Live :8080/);
    fireEvent.change(screen.getByLabelText("Select team pipeline"), {
      target: { value: "code-review" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Run Pipeline" }));
    expect(await screen.findByText(/Status: success · Steps: 3/)).toBeInTheDocument();
    expect(bodyOf("/api/gateway/team").pipeline).toBe("code-review");
  });

  it("runs a benchmark for the selected persona", async () => {
    const { bodyOf } = stubRoutes({
      "/api/gateway/bench": () => Response.json({ requests_per_sec: 42, tokens_per_sec: 900 }),
    });
    render(<GatewayPlayground />);
    await screen.findByText(/Live :8080/);
    fireEvent.click(screen.getByRole("button", { name: "Run Benchmark" }));
    expect(await screen.findByText("RPS: 42 req/s")).toBeInTheDocument();
    expect(screen.getByText("TPS: 900 tok/s")).toBeInTheDocument();
    expect(bodyOf("/api/gateway/bench")).toMatchObject({ persona: "sakjules", stream: true });
  });

  describe.each([
    ["memory", "/api/gateway/memory?persona=sakjules", "Inspect Memory", /Facts:/],
    ["team pipeline", "/api/gateway/team", "Run Pipeline", /Steps:/],
    ["benchmark", "/api/gateway/bench", "Run Benchmark", /RPS:/],
  ])("%s panel failures", (_panel, url, button, resultText) => {
    it.each<[string, Reply | Error, string]>([
      ["the network", new Error("connection refused"), "Error: connection refused"],
      [
        "the gateway",
        () =>
          Response.json({
            ok: false,
            status: "failed",
            error: "Gateway returned status 503",
            facts_count: 0,
          }),
        "Error: Gateway returned status 503",
      ],
      ["the auth check", () => Response.json({ error: "Unauthorized" }, { status: 401 }), "Error: Unauthorized"],
      ["an unexplained failure", () => Response.json({ ok: false }), "Error: Request failed."],
    ])("shows an error from %s instead of a result", async (_source, reply, text) => {
      stubRoutes({ [url]: reply });
      render(<GatewayPlayground />);
      await screen.findByText(/Live :8080/);
      fireEvent.click(screen.getByRole("button", { name: button }));

      expect(await screen.findByRole("alert")).toHaveTextContent(text);
      expect(screen.queryByText(resultText)).not.toBeInTheDocument();
      expect(screen.getByRole("button", { name: button })).toBeEnabled();
    });
  });

  it("names the pipeline step that failed", async () => {
    stubRoutes({
      "/api/gateway/team": () =>
        Response.json({
          ok: false,
          status: "failed",
          failed_step: "review",
          steps: [
            { step: "build", status: "completed" },
            { step: "review", status: "failed", error: "model timed out" },
          ],
        }),
    });
    render(<GatewayPlayground />);
    await screen.findByText(/Live :8080/);
    fireEvent.click(screen.getByRole("button", { name: "Run Pipeline" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      'Error: Step "review" failed: model timed out',
    );
  });

  it("keeps benchmark figures when only some requests failed", async () => {
    stubRoutes({
      "/api/gateway/bench": () =>
        Response.json({ ok: false, errors: 2, requests: 12, requests_per_sec: 42, tokens_per_sec: 900 }),
    });
    render(<GatewayPlayground />);
    await screen.findByText(/Live :8080/);
    fireEvent.click(screen.getByRole("button", { name: "Run Benchmark" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("2 of 12 requests failed");
    expect(screen.getByText("RPS: 42 req/s")).toBeInTheDocument();
  });

  it("goes offline when the health probe fails, and recovers on refresh", async () => {
    let up = false;
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        if (!up) throw new Error("down");
        return Response.json({ ok: true, status: "ok" });
      }),
    );
    render(<GatewayPlayground />);
    await screen.findByText("Offline");
    up = true;
    fireEvent.click(screen.getByRole("button", { name: "Probe" }));
    expect(await screen.findByText(/Live :8080/)).toBeInTheDocument();
  });
});

import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import React from "react";

import { RunnerDrawer } from "@/components/RunnerDrawer";

import { streamResponse } from "./streams";

describe("RunnerDrawer Component", () => {
  it("renders null when isOpen is false", () => {
    const { container } = render(
      <RunnerDrawer isOpen={false} onClose={vi.fn()} />
    );
    expect(container.firstChild).toBeNull();
  });

  it("renders drawer elements when isOpen is true", () => {
    render(<RunnerDrawer isOpen={true} onClose={vi.fn()} />);

    expect(screen.getByText("Universal Agent Runner")).toBeInTheDocument();
    expect(screen.getByText("Target Persona")).toBeInTheDocument();
    expect(screen.getByText("Prompt Presets")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Execute/i })).toBeInTheDocument();
  });

  it("switches selected persona when clicking persona badge", () => {
    render(<RunnerDrawer isOpen={true} onClose={vi.fn()} initialPersona="sakthai" />);

    // Click SakKing
    const sakkingBtn = screen.getByRole("button", { name: /SakKing/i });
    fireEvent.click(sakkingBtn);

    // Preset for SakKing should now appear
    expect(screen.getByText("Run fast test suite verification")).toBeInTheDocument();
  });

  it("populates instruction prompt when clicking a preset", () => {
    render(<RunnerDrawer isOpen={true} onClose={vi.fn()} initialPersona="sakjules" />);

    const presetBtn = screen.getByText("Check CI status and verify contracts");
    fireEvent.click(presetBtn);

    const textarea = screen.getByPlaceholderText(/Enter task prompt/i) as HTMLTextAreaElement;
    expect(textarea.value).toBe("Check CI status and verify contracts");
  });

  it("toggles dry-run checkbox state", () => {
    render(<RunnerDrawer isOpen={true} onClose={vi.fn()} />);

    const dryRunCheckbox = screen.getByLabelText(/Dry-run/i) as HTMLInputElement;
    expect(dryRunCheckbox.checked).toBe(true);

    fireEvent.click(dryRunCheckbox);
    expect(dryRunCheckbox.checked).toBe(false);
  });

  it("invokes onClose when close button is clicked", () => {
    const onClose = vi.fn();
    render(<RunnerDrawer isOpen={true} onClose={onClose} />);

    const closeBtn = screen.getByTitle(/Close Runner/i);
    fireEvent.click(closeBtn);
    expect(onClose).toHaveBeenCalledTimes(1);
  });
});

describe("RunnerDrawer execution", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  const sse = (event: unknown) => `data: ${JSON.stringify(event)}\n\n`;

  function stubFetch(result: Response | Error) {
    const fetchMock = vi.fn<(url: string, init: RequestInit) => Promise<Response>>(async () => {
      if (result instanceof Error) throw result;
      return result;
    });
    vi.stubGlobal("fetch", fetchMock);
    return fetchMock;
  }

  function openAndRun(task = "Check CI") {
    render(<RunnerDrawer isOpen onClose={vi.fn()} initialPersona="sakking" initialTask={task} />);
    fireEvent.click(screen.getByRole("button", { name: "Execute" }));
  }

  it("sends a dry run by default", async () => {
    const fetchMock = stubFetch(streamResponse([]));
    openAndRun("  Check CI  ");
    await screen.findByRole("button", { name: "Execute" });

    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toBe("/api/gateway/runner");
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({
      persona: "sakking",
      task: "Check CI",
      dryRun: true,
      fast: false,
    });
    expect(screen.getByText(/DRY-RUN PREFLIGHT for SakKing/)).toBeInTheDocument();
  });

  it("sends a live, fast run once the user opts in", async () => {
    const fetchMock = stubFetch(streamResponse([]));
    render(<RunnerDrawer isOpen onClose={vi.fn()} initialTask="Check CI" />);
    fireEvent.click(screen.getByLabelText("Dry-run"));
    fireEvent.click(screen.getByLabelText("Fast"));
    fireEvent.click(screen.getByRole("button", { name: "Execute" }));

    expect(await screen.findByText(/LIVE RUN for SakJules/)).toBeInTheDocument();
    expect(JSON.parse(fetchMock.mock.calls[0][1].body as string)).toMatchObject({
      dryRun: false,
      fast: true,
    });
  });

  it("runs on Ctrl+Enter, but not on Enter or with a blank task", async () => {
    const fetchMock = stubFetch(streamResponse([]));
    render(<RunnerDrawer isOpen onClose={vi.fn()} />);
    const prompt = screen.getByPlaceholderText(/Enter task prompt/);

    fireEvent.keyDown(prompt, { key: "Enter", ctrlKey: true });
    fireEvent.change(prompt, { target: { value: "Check CI" } });
    fireEvent.keyDown(prompt, { key: "Enter" });
    expect(fetchMock).not.toHaveBeenCalled();

    fireEvent.keyDown(prompt, { key: "Enter", ctrlKey: true });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    await screen.findByRole("button", { name: "Execute" });
  });

  it("logs every event type, including one split across chunks", async () => {
    const stdout = sse({ type: "stdout", text: "collected 3 tests" });
    stubFetch(
      streamResponse([
        sse({ type: "status", status: "started", cmd: "sakthai run" }),
        stdout.slice(0, 20),
        stdout.slice(20),
        "data: not json\n\n",
        sse({ type: "stderr", text: "a warning" }) + sse({ type: "error", error: "tool failed" }),
        sse({ type: "exit", code: 3 }),
      ]),
    );
    openAndRun();

    expect(await screen.findByText("[EXIT] Process finished with exit code 3")).toBeInTheDocument();
    expect(screen.getByText("[STATUS: started] sakthai run")).toBeInTheDocument();
    expect(screen.getByText("collected 3 tests")).toBeInTheDocument();
    expect(screen.getByText("a warning")).toBeInTheDocument();
    expect(screen.getByText("tool failed")).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Execute" })).toBeInTheDocument();
  });

  it.each([
    [{ type: "exit", signal: "SIGTERM" }, "[EXIT: ABORTED] Process terminated by SIGTERM"],
    [{ type: "exit", status: "aborted" }, "[EXIT: ABORTED] Process terminated by user interrupt"],
  ])("reports a terminated process as aborted: %o", async (event, text) => {
    stubFetch(streamResponse([sse(event)]));
    openAndRun();
    expect(await screen.findByText(text)).toBeInTheDocument();
  });

  it.each<[string, Response | Error, string]>([
    ["a JSON error", Response.json({ error: "Unknown persona" }, { status: 400 }), "[HTTP 400] Unknown persona"],
    ["a non-JSON error", new Response("<html>", { status: 502 }), "[HTTP 502] Failed to start runner."],
    ["no body", new Response(null, { status: 200 }), "No readable stream returned by runner."],
    ["a network failure", new Error("connection refused"), "[NETWORK ERROR] connection refused"],
  ])("shows %s and lets the user retry", async (_name, result, text) => {
    stubFetch(result);
    openAndRun();
    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Execute" })).toBeEnabled();
  });

  it("aborts the request without reporting a network error", async () => {
    let signal: AbortSignal | undefined;
    vi.stubGlobal(
      "fetch",
      vi.fn((_url: string, init: RequestInit) => {
        signal = init.signal ?? undefined;
        return new Promise((_resolve, reject) => {
          signal?.addEventListener("abort", () =>
            reject(new DOMException("Aborted", "AbortError")),
          );
        });
      }),
    );
    openAndRun();
    fireEvent.click(await screen.findByRole("button", { name: "Abort" }));

    expect(await screen.findByText("[RUNNER] Process aborted by user.")).toBeInTheDocument();
    expect(await screen.findByRole("button", { name: "Execute" })).toBeInTheDocument();
    expect(signal?.aborted).toBe(true);
    expect(screen.queryByText(/NETWORK ERROR/)).not.toBeInTheDocument();
  });

  it("copies the log text and clears it", async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    stubFetch(streamResponse([sse({ type: "stdout", text: "hello" })]));
    openAndRun();
    await screen.findByText("hello");
    await screen.findByRole("button", { name: "Execute" });

    fireEvent.click(screen.getByTitle("Copy all logs"));
    expect(await screen.findByTitle("Copied to clipboard!")).toBeInTheDocument();
    expect(writeText.mock.calls[0][0]).toMatch(/DRY-RUN[^\n]*\n\[[^\]]+\] hello$/);

    fireEvent.click(screen.getByTitle("Clear logs"));
    expect(screen.getByText(/Ready for task execution/)).toBeInTheDocument();
  });

  it("closes on Escape only while open", () => {
    const onClose = vi.fn();
    const { rerender } = render(<RunnerDrawer isOpen={false} onClose={onClose} />);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).not.toHaveBeenCalled();

    rerender(<RunnerDrawer isOpen onClose={onClose} />);
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("takes a new task and persona from its props", () => {
    const { rerender } = render(<RunnerDrawer isOpen onClose={vi.fn()} />);
    rerender(<RunnerDrawer isOpen onClose={vi.fn()} initialPersona="saksee" initialTask="Audit" />);
    expect(screen.getByPlaceholderText(/for SakSee/)).toHaveValue("Audit");
  });
});

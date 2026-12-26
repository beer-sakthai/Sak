import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import * as streamRoute from "@/app/api/gateway/team/stream/route";
import { TeamPipelineVisualizer } from "@/components/TeamPipelineVisualizer";
import { NextRequest } from "next/server";

const streamPOST = streamRoute.POST;

describe("TeamPipelineVisualizer & Streaming Route", () => {
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
    vi.restoreAllMocks();
  });

  describe("Stream API Route (/api/gateway/team/stream)", () => {
    it("does not expose a state-changing GET handler (SEC-32)", () => {
      expect("GET" in streamRoute).toBe(false);
    });

    it("POST proxies JSON body to upstream gateway stream with request signal", async () => {
      const mockStream = new ReadableStream({
        start(controller) {
          controller.enqueue(new TextEncoder().encode("event: step_token\ndata: {}\n\n"));
          controller.close();
        },
      });

      const fetchMock = vi.fn().mockResolvedValue({
        ok: true,
        body: mockStream,
      });
      global.fetch = fetchMock;

      const req = new NextRequest("http://localhost:3000/api/gateway/team/stream", {
        method: "POST",
        body: JSON.stringify({ pipeline: "code-review", task: "Review PR" }),
      });
      const res = await streamPOST(req);
      expect(res.headers.get("content-type")).toContain("text/event-stream");
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining("/v1/team/pipelines/stream"),
        expect.objectContaining({
          method: "POST",
          signal: req.signal,
        }),
      );
    });

    it("POST cancels upstream response body on non-OK status (QUAL-05)", async () => {
      const cancel = vi.fn().mockResolvedValue(undefined);
      global.fetch = vi.fn().mockResolvedValue({
        ok: false,
        status: 503,
        body: { cancel },
      });

      const req = new NextRequest("http://localhost:3000/api/gateway/team/stream", {
        method: "POST",
        body: JSON.stringify({ pipeline: "code-review", task: "Review PR" }),
      });
      const res = await streamPOST(req);
      expect(cancel).toHaveBeenCalledTimes(1);
      expect(await res.text()).toContain("Upstream error: 503");
    });
  });

  describe("TeamPipelineVisualizer Component", () => {
    it("renders pipeline buttons and initial DAG stage nodes", () => {
      render(<TeamPipelineVisualizer />);

      expect(screen.getByText("Live Multi-Agent Pipeline & DAG Visualizer")).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /code-review/i })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /research-brief/i })).toBeInTheDocument();
      expect(screen.getByRole("button", { name: /incident-response/i })).toBeInTheDocument();

      // Check initial stage cards for code-review
      expect(screen.getByText("code-analysis")).toBeInTheDocument();
      expect(screen.getByText("ci-validation")).toBeInTheDocument();
      expect(screen.getByText("test-synthesis")).toBeInTheDocument();
    });

    it("switches pipeline when clicking a pipeline selector button", () => {
      render(<TeamPipelineVisualizer />);

      const researchBtn = screen.getByRole("button", { name: /research-brief/i });
      fireEvent.click(researchBtn);

      expect(screen.getByText("topic-framing")).toBeInTheDocument();
      expect(screen.getByText("web-recon")).toBeInTheDocument();
      expect(screen.getByText("briefing-synthesis")).toBeInTheDocument();
    });

    it("allows editing task prompt and triggers execution button", async () => {
      render(<TeamPipelineVisualizer />);

      const textarea = screen.getByLabelText(/Execution Task Prompt:/i) as HTMLTextAreaElement;
      fireEvent.change(textarea, { target: { value: "New custom analysis prompt" } });
      expect(textarea.value).toBe("New custom analysis prompt");

      const execBtn = screen.getByText("Execute Live Pipeline");
      expect(execBtn).toBeInTheDocument();
      expect(execBtn).not.toBeDisabled();
    });
  });
});

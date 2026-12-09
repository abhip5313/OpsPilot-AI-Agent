import { describe, expect, it } from "vitest";

import { parseSseBlock, readSse, type SseMessage } from "./sse";

function streamOf(...chunks: string[]): Response {
  const encoder = new TextEncoder();
  return new Response(
    new ReadableStream({
      start(controller) {
        for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
        controller.close();
      },
    }),
  );
}

async function collect(response: Response): Promise<SseMessage[]> {
  const out: SseMessage[] = [];
  for await (const message of readSse(response)) out.push(message);
  return out;
}

describe("parseSseBlock", () => {
  it("reads event and data, and joins several data lines", () => {
    expect(parseSseBlock("event: overview\ndata: a\ndata: b")).toEqual({ event: "overview", data: "a\nb" });
  });
  it("ignores comments and blocks without data", () => {
    expect(parseSseBlock(": keepalive")).toBeNull();
    expect(parseSseBlock("retry: 3000")).toBeNull();
  });
});

describe("readSse", () => {
  it("returns messages, skips keep-alives and handles a message cut in two chunks", async () => {
    const messages = await collect(streamOf("retry: 3000\n\n", ": keepalive\n\nevent: over", 'view\ndata: {"a":1}\n\n', 'event: bye\ndata: {}\n\n'));
    expect(messages).toEqual([
      { event: "overview", data: '{"a":1}' },
      { event: "bye", data: "{}" },
    ]);
  });
  it("understands Windows line ends", async () => {
    expect(await collect(streamOf("event: x\r\ndata: 1\r\n\r\n"))).toEqual([{ event: "x", data: "1" }]);
  });
});
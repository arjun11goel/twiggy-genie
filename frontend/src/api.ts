import type { ChatEvent } from "./types";

export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}

async function errorFrom(response: Response): Promise<ApiError> {
  const body = await response.json().catch(() => null);
  const detail = body?.error?.message ?? body?.detail;
  const text = Array.isArray(detail) ? detail.map((d) => d.msg.replace(/^Value error, /, "")).join(". ") : detail;
  return new ApiError(text ?? `The server answered with status ${response.status}`, response.status);
}

export async function api<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const response = await fetch(`/api${path}`, {
    method,
    headers: body === undefined ? undefined : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!response.ok) throw await errorFrom(response);
  return response.status === 204 ? (undefined as T) : response.json();
}

/** Send a message and hand over each server-sent event as it arrives. */
export async function streamChat(message: string, onEvent: (event: ChatEvent) => void): Promise<void> {
  const response = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message }),
  });
  if (!response.ok) throw await errorFrom(response);
  const reader = response.body!.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    const blocks = (buffer + value).split("\n\n");
    buffer = blocks.pop()!;
    for (const block of blocks) if (block.startsWith("data: ")) onEvent(JSON.parse(block.slice(6)));
  }
}

export const rupees = (amount: number) => `₹${amount.toLocaleString("en-IN")}`;

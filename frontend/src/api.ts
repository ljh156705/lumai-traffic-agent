// 后端 API 封装：普通请求 + SSE 流式解析
export async function api<T = any>(path: string, options: RequestInit = {}): Promise<T> {
  const resp = await fetch(`/api${path}`, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(`${resp.status}: ${text}`);
  }
  return resp.json();
}

export interface SseHandlers {
  onStart?: () => void;
  onDelta?: (content: string) => void;
  onToolStart?: (name: string, args: any) => void;
  onToolResult?: (name: string, ok: boolean, result: string, event?: any) => void;
  onDone?: (payload: any) => void;
  onError?: (message: string) => void;
  /** 未在上面枚举的事件类型，原样交给调用方（工作流大屏用） */
  onEvent?: (evt: any) => void;
}

/** 消费 SSE 流（data: {...}\n\n 格式）。默认 POST，可指定 method/signal（GET 事件流、中途取消）。 */
export async function streamSse(
  path: string,
  body: any,
  h: SseHandlers,
  opts?: { method?: string; signal?: AbortSignal },
): Promise<any> {
  const method = opts?.method ?? "POST";
  const resp = await fetch(`/api${path}`, {
    method,
    headers: { "Content-Type": "application/json" },
    body: method === "GET" ? undefined : JSON.stringify(body),
    signal: opts?.signal,
  });
  if (!resp.ok || !resp.body) throw new Error(`请求失败: ${resp.status}`);

  const reader = resp.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let done: any = null;

  for (;;) {
    const { done: streamDone, value } = await reader.read();
    if (streamDone) break;
    buffer = (buffer + decoder.decode(value, { stream: true })).replace(/\r\n/g, "\n");

    let sep: number;
    while ((sep = buffer.indexOf("\n\n")) >= 0) {
      const rawLine = buffer.slice(0, sep);
      buffer = buffer.slice(sep + 2);
      if (!rawLine.startsWith("data: ")) continue;
      let evt: any;
      try {
        evt = JSON.parse(rawLine.slice(6));
      } catch {
        continue;
      }
      switch (evt.type) {
        case "start": h.onStart?.(); break;
        case "delta": h.onDelta?.(evt.content); break;
        case "tool_start": h.onToolStart?.(evt.name, evt.arguments); break;
        case "tool_result": h.onToolResult?.(evt.name, evt.ok, evt.result, evt); break;
        case "done": done = evt; h.onDone?.(evt); break;
        case "error": h.onError?.(evt.message); break;
        default: h.onEvent?.(evt); break;
      }
    }
  }
  return done;
}

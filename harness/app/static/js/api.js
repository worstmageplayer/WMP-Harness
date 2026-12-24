export function extractErrorDetail(data, fallbackMsg) {
  if (!data) return fallbackMsg;
  if (typeof data.detail === "string") return data.detail;
  if (data.detail && typeof data.detail === "object") {
    if (Array.isArray(data.detail.reasons) && data.detail.reasons.length) {
      return data.detail.reasons.join("; ");
    }
    if (data.detail.message) return data.detail.message;
    return JSON.stringify(data.detail);
  }
  if (data.message) return data.message;
  return fallbackMsg;
}

export function extractPayloadObj(data) {
  if (data && typeof data.detail === "object" && data.detail !== null && !Array.isArray(data.detail)) {
    return data.detail;
  }
  return data || {};
}

export async function undoDelete(token) {
  const res = await postJson(`/api/undo/${token}`, {});
  if (!res.ok) throw new Error(extractErrorDetail(await res.json().catch(() => null), `HTTP ${res.status}`));
}

export function postJson(url, body, options = {}) {
  return fetch(url, {
    method: "POST",
    ...options,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

function parseEvent(block) {
  let name = "message";
  let data = "";
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) name = line.slice(6).trim();
    else if (line.startsWith("data:")) data += line.slice(5).trim();
  }
  if (!data) return null;
  try {
    return { name, data: JSON.parse(data) };
  } catch {
    return null;
  }
}

export async function* readEvents(res) {
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true });
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop();
    for (const block of blocks) {
      const event = parseEvent(block);
      if (event) yield event;
    }
  }
}

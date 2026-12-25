import { showToast } from "./toast.js";
import { extractErrorDetail, postJson } from "./api.js";

const ANSWERS = [
  ["no", "Don't allow", "btn-quiet"],
  ["chat", "Allow in this chat", "btn"],
  ["once", "Allow once", "btn"],
];
const ANSWERED = { no: "Not allowed", chat: "Allowed in this chat", once: "Allowed once" };

function settle(card, text) {
  card.querySelector(".sc-status").textContent = text;
  card.querySelectorAll("button").forEach((button) => button.remove());
}

async function answer(card, convId, id, choice) {
  const buttons = card.querySelectorAll("button");
  buttons.forEach((button) => (button.disabled = true));
  try {
    const res = await postJson(`/api/conversations/${convId}/web-answer`, { id, answer: choice });
    if (!res.ok) throw new Error(extractErrorDetail(await res.json().catch(() => null), `HTTP ${res.status}`));
  } catch (err) {
    showToast(err.message, "err");
    buttons.forEach((button) => (button.disabled = false));
  }
}

export function putWebRequest(wrap, convId, request) {
  const card = document.createElement("div");
  card.className = "settings-card web-request";
  card.dataset.requestId = request.id;
  card.setAttribute("role", "group");
  card.setAttribute("aria-label", "Web request");
  const title = document.createElement("strong");
  title.className = "web-request-title";
  title.textContent = request.name === "web_search" ? "Search the web after reading your files?" : "Open this page after reading your files?";
  const target = document.createElement("div");
  target.className = "sc-text mono";
  target.tabIndex = 0;
  target.textContent = request.target;
  const foot = document.createElement("div");
  foot.className = "sc-foot";
  const status = document.createElement("span");
  status.className = "sc-status";
  status.setAttribute("aria-live", "polite");
  status.textContent = "Waiting for you";
  foot.append(
    status,
    ...ANSWERS.map(([choice, label, className]) => {
      const button = document.createElement("button");
      button.type = "button";
      button.className = className;
      button.textContent = label;
      button.onclick = () => answer(card, convId, request.id, choice);
      return button;
    }),
  );
  card.append(title, target, foot);
  wrap.appendChild(card);
}

export function settleWebRequests(wrap, id, choice) {
  wrap.querySelectorAll(".web-request").forEach((card) => {
    if (card.querySelector("button") && (!id || card.dataset.requestId === id)) settle(card, ANSWERED[choice] || "Stopped");
  });
}

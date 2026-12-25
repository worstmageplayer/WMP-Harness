import { $ } from "./dom.js";

export function fitPrompt() {
  const input = $("#prompt-input");
  input.style.height = "auto";
  if (input.value) input.style.height = `${Math.min(input.scrollHeight, 180)}px`;
}

export function clearPrompt() {
  $("#prompt-input").value = "";
  fitPrompt();
}

export function addToPrompt(text) {
  const input = $("#prompt-input");
  const typed = input.value.trim();
  input.value = typed ? `${typed}\n\n${text}` : text;
  fitPrompt();
  input.focus();
  input.setSelectionRange(input.value.length, input.value.length);
}

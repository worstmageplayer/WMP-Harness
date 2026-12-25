import { escapeHtml, iconSvg } from "./dom.js";
import { extractErrorDetail, postJson } from "./api.js";

function detectCodeLanguage(codeEl) {
  if (!codeEl || !codeEl.className) return "code";
  const match = codeEl.className.match(/language-([a-zA-Z0-9_+-]+)/);
  return match && match[1] !== "undefined" ? match[1] : "code";
}

let markedConfigured = false;

function configureMarked() {
  if (markedConfigured) return;
  window.marked.use({
    breaks: true,
    gfm: true,
    renderer: {
      html(token) {
        const text = escapeHtml(token.text);
        return token.block ? `<p>${text.trim().replaceAll("\n", "<br>")}</p>\n` : text;
      },
    },
  });
  markedConfigured = true;
}

function isSafeLink(link) {
  try {
    return ["http:", "https:", "mailto:"].includes(new URL(link, location.href).protocol);
  } catch {
    return false;
  }
}

function buildCodeBlock(pre) {
  const code = pre.querySelector("code");
  const lang = detectCodeLanguage(code);
  if (window.hljs && window.hljs.getLanguage(lang)) {
    try {
      window.hljs.highlightElement(code);
    } catch {}
  }
  const box = document.createElement("div");
  box.className = "code-block-wrap";

  const header = document.createElement("div");
  header.className = "code-block-header";
  header.innerHTML = `<span class="code-lang-pill">${escapeHtml(lang)}</span>`;

  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "copy-code-btn";
  btn.innerHTML = `${iconSvg("copy")}<span>Copy</span>`;
  btn.onclick = () => {
    navigator.clipboard.writeText(code ? code.textContent : pre.textContent);
    btn.innerHTML = `${iconSvg("check")}<span>Copied</span>`;
    setTimeout(() => {
      btn.innerHTML = `${iconSvg("copy")}<span>Copy</span>`;
    }, 1400);
  };
  header.appendChild(btn);

  pre.replaceWith(box);
  box.append(header, pre);
}

const loadedPictures = new Map();

function showPicture(box, link, alt) {
  const img = document.createElement("img");
  img.className = "web-picture";
  img.alt = alt;
  img.title = link;
  img.src = loadedPictures.get(link);
  box.replaceWith(img);
}

async function loadPicture(box, link, alt) {
  const button = box.querySelector("button");
  const note = box.querySelector(".web-picture-note");
  button.disabled = true;
  button.textContent = "Loading";
  try {
    const res = await postJson("/api/picture", { url: link });
    if (!res.ok) throw new Error(extractErrorDetail(await res.json().catch(() => null), `HTTP ${res.status}`));
    loadedPictures.set(link, URL.createObjectURL(await res.blob()));
    showPicture(box, link, alt);
  } catch (err) {
    button.disabled = false;
    button.textContent = "Try again";
    note.textContent = err.message;
  }
}

function replacePicture(img) {
  const link = img.getAttribute("src") || "";
  const alt = img.getAttribute("alt") || "";
  if (!/^https?:\/\//i.test(link) || !URL.canParse(link)) {
    img.replaceWith(alt);
    return;
  }
  const box = document.createElement("span");
  box.className = "web-picture-box";
  box.title = link;
  const button = document.createElement("button");
  button.type = "button";
  button.className = "btn-link";
  button.textContent = "Show picture";
  button.onclick = (ev) => {
    ev.preventDefault();
    loadPicture(box, link, alt);
  };
  const note = document.createElement("span");
  note.className = "web-picture-note muted";
  note.textContent = [alt, new URL(link).host].filter(Boolean).join(" · ");
  box.append(button, note);
  img.replaceWith(box);
  if (loadedPictures.has(link)) showPicture(box, link, alt);
}

function buildMarkdownNodes(token) {
  const template = document.createElement("template");
  template.innerHTML = window.marked.parser([token]);
  const holder = template.content;
  holder.querySelectorAll("a[href]").forEach((el) => {
    if (!isSafeLink(el.getAttribute("href"))) el.removeAttribute("href");
  });
  holder.querySelectorAll("img").forEach(replacePicture);
  holder.querySelectorAll("pre").forEach(buildCodeBlock);
  return [...holder.childNodes];
}

export function updateMarkdown(wrap, md) {
  if (!window.marked) {
    wrap.style.whiteSpace = "pre-wrap";
    wrap.textContent = md;
    return;
  }
  configureMarked();
  const tokens = window.marked.lexer(md);
  const links = JSON.stringify(tokens.links);
  const old = wrap.markdownLinks === links ? wrap.markdownBlocks : [];
  let kept = 0;
  while (kept < old.length && kept < tokens.length && old[kept].type === tokens[kept].type && old[kept].raw === tokens[kept].raw) kept++;
  const blocks = old.slice(0, kept);
  if (kept) old.slice(kept).forEach((block) => block.nodes.forEach((node) => node.remove()));
  else wrap.replaceChildren();
  tokens.slice(kept).forEach((token) => {
    const nodes = buildMarkdownNodes(token);
    wrap.append(...nodes);
    blocks.push({ type: token.type, raw: token.raw, nodes });
  });
  wrap.markdownLinks = links;
  wrap.markdownBlocks = blocks;
}

export function renderMarkdown(md) {
  if (!md) return document.createDocumentFragment();
  const wrap = document.createElement("div");
  updateMarkdown(wrap, md);
  return wrap;
}

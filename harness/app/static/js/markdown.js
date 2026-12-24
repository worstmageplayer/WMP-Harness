import { escapeHtml, iconSvg } from "./dom.js";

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

function buildMarkdownNodes(token) {
  const holder = document.createElement("div");
  holder.innerHTML = window.marked.parser([token]);
  holder.querySelectorAll("a[href], img[src]").forEach((el) => {
    const attr = el.tagName === "A" ? "href" : "src";
    if (!isSafeLink(el.getAttribute(attr))) el.removeAttribute(attr);
  });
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

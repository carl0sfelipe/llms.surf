/* Oracfit GUI — shell compartilhado (sidebar, fetch, listas com teto de 5).
 * Princípios i-have-adhd aplicados aqui:
 *  - navegação persistente (memória de trabalho fora da cabeça do leitor)
 *  - listas com no máximo 5 itens visíveis + "ver mais N" explícito
 *  - vocabulário sem vergonha: "aberto"/"sem nota ainda", nunca "pendente"/"atrasado"
 */
"use strict";

const GUI_PAGES = [
  { group: "Todo dia", items: [
    { href: "home.html", label: "Agora", id: "home" },
    { href: "vote.html", label: "Votar", id: "vote" },
    { href: "record.html", label: "Gravar sons", id: "record" },
    { href: "media.html", label: "Galeria", id: "media" },
    { href: "fronts.html", label: "Frentes", id: "fronts" },
    { href: "subscriptions.html", label: "Cockpit", id: "subscriptions" },
  ]},
  { group: "Trabalho", items: [
    { href: "delegations.html", label: "Delegações", id: "delegations" },
    { href: "objectives.html", label: "Objetivos", id: "objectives" },
    { href: "passos.html", label: "Passo a passo", id: "passos" },
    { href: "dispatches.html", label: "Despachos", id: "dispatches" },
    { href: "index.html", label: "Execução ao vivo", id: "live" },
  ]},
  { group: "Ajustes", details: true, items: [
    { href: "keys.html", label: "Planos e chaves", id: "keys" },
    { href: "registry.html", label: "Modelos e uso", id: "registry" },
    { href: "freellmapi.html", label: "Modelos grátis", id: "freellmapi" },
    { href: "incidents.html", label: "Incidentes", id: "incidents" },
    { href: "hitl.html", label: "Calibração", id: "hitl" },
    { href: "rings.html", label: "Anéis", id: "rings" },
    { href: "arena.html", label: "Arena", id: "arena" },
    { href: "todo.html", label: "Lista do projeto", id: "todo" },
    { href: "corte.html", label: "Corte público", id: "corte" },
  ]},
];

/* Mobile bottom bar shortcuts (<=768px), in the order the owner ranked them. */
const BOTTOM_NAV_PAGES = [
  { href: "home.html", label: "Agora", id: "home", icon: "home" },
  { href: "vote.html", label: "Votar", id: "vote", icon: "vote" },
  { href: "media.html", label: "Galeria", id: "media", icon: "gallery" },
  { href: "subscriptions.html", label: "Cockpit", id: "subscriptions", icon: "cockpit" },
];

/* Inline SVG icons (stroke = currentColor) so the bottom bar needs no icon font. */
const NAV_ICONS = {
  home: '<path d="M3 11.5 12 4l9 7.5"/><path d="M5.5 10v10h13V10"/>',
  vote: '<rect x="4" y="5" width="16" height="15" rx="2"/><path d="m8.5 12.5 2.5 2.5 5-5.5"/>',
  gallery: '<rect x="3.5" y="5" width="17" height="14" rx="2"/><circle cx="9" cy="10" r="1.6"/><path d="m5.5 17.5 4.5-4.5 3 3 2.5-2.5 3 3"/>',
  cockpit: '<path d="M5 19a8 8 0 1 1 14 0"/><path d="m12 14 4-4"/><circle cx="12" cy="14" r="1.4"/>',
  menu: '<path d="M4 6.5h16"/><path d="M4 12h16"/><path d="M4 17.5h16"/>',
};

function navIconSvg(name) {
  return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ` +
    `stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${NAV_ICONS[name] || ""}</svg>`;
}

function navItemHtml(it, page) {
  const active = it.id === page ? " active" : "";
  const current = it.id === page ? ' aria-current="page"' : "";
  return `<a class="nav-link${active}" href="${it.href}"${current} data-nav="${it.id}">${it.label}` +
    `<span class="nav-count" data-navcount="${it.id}"></span></a>`;
}

function buildSidebar() {
  const host = document.getElementById("sidebar");
  if (!host) return;
  const page = document.body.dataset.page || "";
  const current = GUI_PAGES.flatMap((g) => g.items).find((it) => it.id === page);
  const currentLabel = current ? current.label : "Painel";

  let html = '<div class="sidebar-head"><a class="brand" href="home.html">llms.surf<small>Painel · leitura</small></a>' +
             '<button type="button" class="nav-close" id="nav-close" aria-label="Fechar menu">✕</button></div>';
  for (const g of GUI_PAGES) {
    if (g.details) {
      // Settings live collapsed; they open by themselves when the current page is one of them.
      const open = g.items.some((it) => it.id === page) ? " open" : "";
      html += `<details class="nav-details"${open}><summary class="nav-group-label">${g.group}</summary>`;
      for (const it of g.items) html += navItemHtml(it, page);
      html += "</details>";
    } else {
      html += `<div class="nav-group-label">${g.group}</div>`;
      for (const it of g.items) html += navItemHtml(it, page);
    }
  }
  html += '<div class="sidebar-foot">';
  html += '<button type="button" class="nav-link nav-btn" id="nav-simplify">Modo simples</button>';
  html += '<a class="nav-link nav-logout" href="/logout" data-nav="logout">Sair</a>';
  html += '</div>';
  host.innerHTML = html;

  // Mobile sticky top bar with large touch targets and collapsible menu trigger.
  if (!document.getElementById("mobile-topbar")) {
    const bar = document.createElement("header");
    bar.id = "mobile-topbar";
    bar.className = "mobile-topbar";
    bar.innerHTML =
      `<button type="button" class="menu-btn" id="menu-toggle" aria-label="Abrir menu" aria-controls="sidebar" aria-expanded="false">` +
      `<span class="menu-bars" aria-hidden="true"><span></span><span></span><span></span></span></button>` +
      `<a class="topbar-title" href="home.html">llms.surf <span class="topbar-page">· ${esc(currentLabel)}</span></a>` +
      `<button type="button" class="topbar-action" id="topbar-refresh" aria-label="Atualizar" hidden>↻</button>`;
    host.parentNode.insertBefore(bar, host);
  }
  if (!document.getElementById("nav-backdrop")) {
    const bd = document.createElement("div");
    bd.id = "nav-backdrop";
    bd.className = "nav-backdrop";
    bd.hidden = true;
    document.body.appendChild(bd);
  }
  // Mobile bottom bar with the five shortcuts (<=768px, styled in gui.css).
  if (!document.getElementById("bottom-nav")) {
    const nav = document.createElement("nav");
    nav.id = "bottom-nav";
    nav.className = "bottom-nav";
    nav.setAttribute("aria-label", "Atalhos");
    let itemsHtml = "";
    for (const it of BOTTOM_NAV_PAGES) {
      const currentAttr = it.id === page ? ' aria-current="page"' : "";
      const countAttr = it.id === "vote" ? '<span class="bottom-nav-count" data-votecount hidden></span>' : "";
      itemsHtml += `<a class="bottom-nav-item" href="${it.href}"${currentAttr}>${navIconSvg(it.icon)}` +
        countAttr +
        `<span class="bottom-nav-label">${it.label}</span></a>`;
    }
    itemsHtml += `<button type="button" class="bottom-nav-item" id="bottom-menu" aria-controls="sidebar" aria-expanded="false">` +
      `${navIconSvg("menu")}<span class="bottom-nav-label">Menu</span></button>`;
    nav.innerHTML = itemsHtml;
    document.body.appendChild(nav);
  }

  const toggleBtn = document.getElementById("menu-toggle");
  const bottomMenu = document.getElementById("bottom-menu");
  const closeBtn = document.getElementById("nav-close");
  const backdrop = document.getElementById("nav-backdrop");
  const setOpen = (on, restoreFocus) => {
    document.body.classList.toggle("nav-open", on);
    for (const b of [toggleBtn, bottomMenu]) {
      if (b) b.setAttribute("aria-expanded", on ? "true" : "false");
    }
    if (backdrop) backdrop.hidden = !on;
    // Closing with Esc / outside tap / ✕ hands focus back to the button that opened the menu.
    if (!on && restoreFocus && toggleBtn) toggleBtn.focus();
  };
  const toggle = () => setOpen(!document.body.classList.contains("nav-open"));
  if (toggleBtn) toggleBtn.addEventListener("click", toggle);
  if (bottomMenu) bottomMenu.addEventListener("click", toggle);
  if (closeBtn) closeBtn.addEventListener("click", () => setOpen(false, true));
  if (backdrop) backdrop.addEventListener("click", () => setOpen(false, true));
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && document.body.classList.contains("nav-open")) setOpen(false, true);
  });
  host.addEventListener("click", (ev) => {
    if (ev.target.closest("a.nav-link")) setOpen(false);
  });
  const navSimplify = document.getElementById("nav-simplify");
  if (navSimplify) {
    navSimplify.addEventListener("click", () => {
      const btn = document.getElementById("simplify");
      if (btn) btn.click();
      setOpen(false);
    });
  }

  // B2: contagem de notas vem de /api/gui/home (nunca /api/rings sem alvo — 404).
  // A Galeria mostra quantos arquivos aguardam revisão (mesma resposta, mesma regra).
  // Votar mostra waiting.votes quando o campo existir; sem o campo, nada aparece.
  fetch("/api/gui/home").then((r) => r.json()).then((d) => {
    if (d && d.ok && d.to_score > 0) {
      const el = host.querySelector('[data-navcount="hitl"]');
      if (el) el.textContent = String(d.to_score);
    }
    const waiting = d && d.ok && d.waiting && d.waiting.ok ? d.waiting : null;
    const pending = waiting ? Number(waiting.media) || 0 : 0;
    if (pending > 0) {
      const el = host.querySelector('[data-navcount="media"]');
      if (el) el.textContent = String(pending);
    }
    const votes = waiting ? Number(waiting.votes) || 0 : 0;
    if (votes > 0) {
      const menuBadge = host.querySelector('[data-navcount="vote"]');
      if (menuBadge) menuBadge.textContent = String(votes);
      const barBadge = document.querySelector("[data-votecount]");
      if (barBadge) {
        barBadge.textContent = String(votes);
        barBadge.hidden = false;
      }
    }
  }).catch(() => {});
}

function joinMeta(...parts) {
  return parts.filter((p) => p != null && String(p).trim() !== "" && p !== "—").join(" · ");
}

function applySimple(on) {
  document.body.classList.toggle("simple", on);
  const btn = document.getElementById("simplify");
  if (btn) {
    btn.setAttribute("aria-pressed", on ? "true" : "false");
    btn.textContent = on ? "Mostrar detalhes" : "Simplificar";
  }
  const navBtn = document.getElementById("nav-simplify");
  if (navBtn) navBtn.textContent = on ? "Mostrar detalhes" : "Modo simples";
}

function initSimplify() {
  let btn = document.getElementById("simplify");
  if (!btn) {
    btn = document.createElement("button");
    btn.type = "button";
    btn.id = "simplify";
    btn.className = "btn";
    document.body.appendChild(btn);
  }
  let on = false;
  try {
    const v = localStorage.getItem("oracfit.simple");
    on = v === "1" || v === "true";
  } catch (_) { /* sem storage: default desligado */ }
  applySimple(on);
  btn.addEventListener("click", () => {
    const next = !document.body.classList.contains("simple");
    try { localStorage.setItem("oracfit.simple", next ? "1" : "0"); } catch (_) {}
    applySimple(next);
  });
}

function ensureFavicon() {
  if (document.querySelector('link[rel="icon"]')) return;
  const link = document.createElement("link");
  link.rel = "icon";
  link.href = "favicon.svg";
  link.type = "image/svg+xml";
  document.head.appendChild(link);
}

async function getJSON(url) {
  const res = await fetch(url);
  let body = null;
  try { body = await res.json(); } catch (_) { /* corpo não-JSON vira erro abaixo */ }
  if (!res.ok || !body) {
    const msg = body && body.error ? body.error : `HTTP ${res.status} em ${url}`;
    throw new Error(msg);
  }
  return body;
}

async function postJSON(url, payload) {
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  let body = null;
  try { body = await res.json(); } catch (_) { /* idem */ }
  if (!body) throw new Error(`HTTP ${res.status} em ${url}`);
  return { status: res.status, body };
}

const esc = (s) => String(s == null ? "" : s)
  .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
  .replaceAll('"', "&quot;");

// Every timestamp in the panel is shown in Brasília time (the owner's timezone),
// formatted with Intl.DateTimeFormat so resets read "DD/MM HH:MM" in São Paulo.
const BR_TIME_ZONE = "America/Sao_Paulo";

function fmtTs(ts) {
  if (!ts) return "—";
  try {
    const d = typeof ts === "number" ? new Date(ts * 1000) : new Date(ts);
    if (isNaN(d.getTime())) return String(ts);
    const parts = new Intl.DateTimeFormat("pt-BR", {
      timeZone: BR_TIME_ZONE, day: "2-digit", month: "2-digit",
      hour: "2-digit", minute: "2-digit", hour12: false,
    }).formatToParts(d);
    const pick = (type) => (parts.find((p) => p.type === type) || {}).value || "";
    return `${pick("day")}/${pick("month")} ${pick("hour")}:${pick("minute")}`;
  } catch (_) { return String(ts); }
}

// "atualizado há …" — how long ago a reading happened; empty string when the timestamp is missing.
function fmtAgo(ts, now) {
  if (!ts) return "";
  try {
    const d = typeof ts === "number" ? new Date(ts * 1000) : new Date(ts);
    if (isNaN(d.getTime())) return "";
    const ref = now instanceof Date ? now.getTime() : Date.now();
    let secs = Math.floor((ref - d.getTime()) / 1000);
    if (secs < 0) secs = 0;
    if (secs < 60) return `atualizado há ${secs}s`;
    if (secs < 3600) return `atualizado há ${Math.floor(secs / 60)}min`;
    if (secs < 86400) return `atualizado há ${Math.floor(secs / 3600)}h`;
    return `atualizado há ${Math.floor(secs / 86400)}d`;
  } catch (_) { return ""; }
}

function pluralPt(count, singular, plural) {
  const n = Number(count) || 0;
  return `${n} ${n === 1 ? singular : plural}`;
}

function shortPath(raw) {
  const clean = String(raw || "").trim().replace(/[\\/]+$/, "");
  if (!clean) return "";
  if (clean === "~" || clean === "/") return clean;
  const parts = clean.split(/[\\/]/).filter(Boolean);
  return parts.length ? parts[parts.length - 1] : clean;
}

function fmtDur(s) {
  if (s == null || isNaN(s)) return "—";
  s = Math.max(0, Math.round(Number(s)));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d) return h ? `${d}d ${h}h` : `${d}d`;
  if (h) return m ? `${h}h ${m}min` : `${h}h`;
  if (m) return `${m}min`;
  return `${s}s`;
}

/* Lista com teto de 5 itens + "ver mais N" (regra 9 da skill). */
function renderCapped(container, items, renderItem, cap = 5) {
  container.innerHTML = "";
  if (!items.length) return;
  const list = document.createElement("div");
  list.className = "row-list";
  container.appendChild(list);
  const draw = (n) => {
    list.innerHTML = items.slice(0, n).map(renderItem).join("");
    const old = container.querySelector(".see-more");
    if (old) old.remove();
    if (items.length > n) {
      const btn = document.createElement("button");
      btn.className = "see-more";
      btn.type = "button";
      btn.textContent = `ver mais ${items.length - n}`;
      btn.addEventListener("click", () => draw(items.length));
      container.appendChild(btn);
    }
  };
  draw(cap);
}

function showError(el, err) {
  el.innerHTML = `<div class="alert-banner">Falha ao carregar: ${esc(err.message || err)}</div>`;
}

function fmtBytes(n) {
  n = Number(n);
  if (!isFinite(n) || n < 0) return "—";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1).replace(".", ",")} MB`;
}

/* "Espera por você" — o que só o dono fecha: mídia sem revisão e tarefa que parou numa pergunta.
 * Mesmo bloco no topo da página inicial e das Frentes (payload: waiting de /api/gui/home e /api/gui/fronts). */
const REPLY_SOURCE = { "agy-ponte": "fila", oracfit: "run" };

function waitingHtml(w) {
  if (!w || w.ok === false) {
    return `<section class="wt-box wt-unknown" id="waiting-box"><div class="wt-title">Espera por você</div>
      <div class="empty-note">Não consegui conferir o que espera por você agora. Atualize daqui a pouco.</div></section>`;
  }
  const items = [];
  // /api/gui/home now returns waiting.votes (number) and waiting.votes_href; when the field is
  // missing it counts as zero and this line simply does not appear.
  const votes = Number(w.votes) || 0;
  if (votes > 0) {
    items.push(`<a class="wt-item" href="${esc(w.votes_href || "vote.html")}">
      <span class="wt-num">${esc(votes)}</span>
      <span class="wt-label">${votes === 1 ? "votação esperando" : "votações esperando"} sua nota</span>
      <span class="badge-warning">votar</span></a>`);
  }
  if (w.media > 0) {
    items.push(`<a class="wt-item" href="${esc(w.media_href || "media.html?filter=pending")}">
      <span class="wt-num">${esc(w.media)}</span>
      <span class="wt-label">${w.media === 1 ? "arquivo aguardando" : "arquivos aguardando"} sua revisão</span>
      <span class="badge-warning">mídia</span></a>`);
  }
  for (const r of (w.replies || [])) {
    items.push(`<a class="wt-item" href="${esc(r.href || "#")}" title="${esc(r.title || "")}">
      <span class="wt-label"><strong>${esc(r.title || r.id)}</strong>${r.text ? `<br>${esc(r.text)}` : ""}</span>
      <span class="badge-critical">${esc(REPLY_SOURCE[r.source] || "resposta")}</span></a>`);
  }
  const title = w.total > 0 ? `Espera por você (${w.total})` : "Espera por você";
  if (!items.length) {
    return `<section class="wt-box" id="waiting-box"><div class="wt-title">${title}</div>
      <div class="empty-note">Nada esperando a sua decisão agora.</div></section>`;
  }
  return `<section class="wt-box has-items" id="waiting-box"><div class="wt-title">${title}</div>${items.join("")}
    <div class="wt-note">Conta: mídia que você ainda não revisou, resposta da fila que termina em pergunta
    e run do Oracfit parado com pergunta para você.</div></section>`;
}

function renderWaiting(container, waiting) {
  if (container) container.outerHTML = waitingHtml(waiting);
}

/* Glossário mínimo compartilhado — o jargão do framework em palavras comuns.
 * Renderizado em toda página que tiver <div id="glossary">. */
const GLOSSARY = [
  ["anel", "um bloco de trabalho com começo e fim que um robô entrega de uma vez"],
  ["oráculo", "o teste automático que decide se o trabalho está pronto (verde = pronto)"],
  ["critic / revisor", "um segundo robô que revisa o trabalho do primeiro e dá uma opinião"],
  ["veredito", "a opinião escrita do revisor: aprovado ou devolvido, e qual a maior falha"],
  ["delta", "a diferença entre a nota que o revisor previu e a nota que VOCÊ deu"],
  ["dispatch", "uma tarefa entregue a um robô para fazer sozinho"],
  ["ledger", "o caderno de registro onde cada acontecimento fica anotado, em ordem"],
];

function buildGlossary() {
  const host = document.getElementById("glossary");
  if (!host) return;
  host.innerHTML = `
    <details class="ver-mais panel" style="padding:var(--space-3) var(--space-4)">
      <summary>Dicionário rápido — o que significam as palavras desta tela</summary>
      <dl class="glossary">
        ${GLOSSARY.map(([t, d]) => `<dt>${esc(t)}</dt><dd>${esc(d)}</dd>`).join("")}
      </dl>
    </details>`;
}

document.addEventListener("DOMContentLoaded", () => {
  buildSidebar();
  buildGlossary();
  initSimplify();
  ensureFavicon();
});

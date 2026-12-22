/* Oracfit GUI — shell compartilhado (sidebar, fetch, listas com teto de 5).
 * Princípios i-have-adhd aplicados aqui:
 *  - navegação persistente (memória de trabalho fora da cabeça do leitor)
 *  - listas com no máximo 5 itens visíveis + "ver mais N" explícito
 *  - vocabulário sem vergonha: "aberto"/"sem nota ainda", nunca "pendente"/"atrasado"
 */
"use strict";

const GUI_PAGES = [
  { group: "Agir", items: [
    { href: "passos.html", label: "Passo a passo", id: "passos" },
    { href: "home.html", label: "Agora", id: "home" },
    { href: "hitl.html", label: "Calibração", id: "hitl" },
    { href: "arena.html", label: "Arena", id: "arena" },
  ]},
  { group: "Observar", items: [
    { href: "rings.html", label: "Anéis", id: "rings" },
    { href: "delegations.html", label: "Delegações", id: "delegations" },
    { href: "objectives.html", label: "Objetivos", id: "objectives" },
    { href: "fronts.html", label: "Frentes", id: "fronts" },
    { href: "media.html", label: "Galeria", id: "media" },
    { href: "subscriptions.html", label: "Cockpit de cotas", id: "subscriptions" },
    { href: "keys.html", label: "Planos e chaves", id: "keys" },
    { href: "dispatches.html", label: "Despachos", id: "dispatches" },
    { href: "index.html", label: "Execução ao vivo", id: "live" },
  ]},
  { group: "Manutenção", items: [
    { href: "corte.html", label: "Corte público", id: "corte" },
    { href: "incidents.html", label: "Incidentes", id: "incidents" },
    { href: "registry.html", label: "Modelos & uso", id: "registry" },
    { href: "freellmapi.html", label: "Modelos grátis", id: "freellmapi" },
  ]},
];

function buildSidebar() {
  const host = document.getElementById("sidebar");
  if (!host) return;
  const page = document.body.dataset.page || "";
  const current = GUI_PAGES.flatMap((g) => g.items).find((it) => it.id === page);
  const currentLabel = current ? current.label : "Painel";

  let html = '<div class="sidebar-head"><a class="brand" href="home.html">llms.surf<small>Painel · leitura</small></a>' +
             '<button type="button" class="nav-close" id="nav-close" aria-label="Fechar menu">✕</button></div>';
  for (const g of GUI_PAGES) {
    html += `<div class="nav-group-label">${g.group}</div>`;
    for (const it of g.items) {
      const active = it.id === page ? " active" : "";
      html += `<a class="nav-link${active}" href="${it.href}" data-nav="${it.id}">${it.label}` +
              `<span class="nav-count" data-navcount="${it.id}"></span></a>`;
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

  const toggleBtn = document.getElementById("menu-toggle");
  const closeBtn = document.getElementById("nav-close");
  const backdrop = document.getElementById("nav-backdrop");
  const setOpen = (on) => {
    document.body.classList.toggle("nav-open", on);
    if (toggleBtn) toggleBtn.setAttribute("aria-expanded", on ? "true" : "false");
    if (backdrop) backdrop.hidden = !on;
  };
  if (toggleBtn) toggleBtn.addEventListener("click", () => setOpen(!document.body.classList.contains("nav-open")));
  if (closeBtn) closeBtn.addEventListener("click", () => setOpen(false));
  if (backdrop) backdrop.addEventListener("click", () => setOpen(false));
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape" && document.body.classList.contains("nav-open")) setOpen(false);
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
  fetch("/api/gui/home").then((r) => r.json()).then((d) => {
    if (d && d.ok && d.to_score > 0) {
      const el = host.querySelector('[data-navcount="hitl"]');
      if (el) el.textContent = String(d.to_score);
    }
    const pending = d && d.waiting && d.waiting.ok ? d.waiting.media : 0;
    if (pending > 0) {
      const el = host.querySelector('[data-navcount="media"]');
      if (el) el.textContent = String(pending);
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

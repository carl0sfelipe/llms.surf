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
    { href: "projects.html", label: "Projetos", id: "projects" },
    { href: "board.html", label: "Kanban", id: "board" },
    { href: "dispatches.html", label: "Despachos", id: "dispatches" },
    { href: "pending.html", label: "Espera por você", id: "pending" },
    { href: "vote.html", label: "Votar", id: "vote" },
    { href: "record.html", label: "Gravar sons", id: "record" },
    { href: "media.html", label: "Galeria", id: "media" },
    { href: "fronts.html", label: "Frentes", id: "fronts" },
    { href: "subscriptions.html", label: "Cockpit", id: "subscriptions" },
  ]},
  { group: "Trabalho", items: [
    { href: "objectives.html", label: "Objetivos", id: "objectives" },
    { href: "passos.html", label: "Passo a passo", id: "passos" },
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

/* Mobile bottom bar shortcuts (<=768px): what runs, what comes next and what it costs. What waits for
 * the owner (votes, media, answers) is counted on "Agora" and listed in "Espera por você". */
const BOTTOM_NAV_PAGES = [
  { href: "home.html", label: "Agora", id: "home", icon: "home" },
  { href: "board.html", label: "Kanban", id: "board", icon: "board" },
  { href: "dispatches.html", label: "Despachos", id: "dispatches", icon: "robot" },
  { href: "subscriptions.html", label: "Cockpit", id: "subscriptions", icon: "cockpit" },
];

/* Inline SVG icons (stroke = currentColor) so the bottom bar needs no icon font. */
const NAV_ICONS = {
  home: '<path d="M3 11.5 12 4l9 7.5"/><path d="M5.5 10v10h13V10"/>',
  board: '<rect x="3.5" y="4.5" width="4.6" height="15" rx="1.2"/><rect x="9.7" y="4.5" width="4.6" height="9" rx="1.2"/><rect x="15.9" y="4.5" width="4.6" height="12" rx="1.2"/>',
  robot: '<rect x="4.5" y="8" width="15" height="11" rx="2.5"/><path d="M12 8V4.5"/><circle cx="9.3" cy="13" r="1"/><circle cx="14.7" cy="13" r="1"/>',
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
  const currentLabel = current ? current.label : document.body.dataset.title || "Painel";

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
      const countAttr = it.id === "home" ? '<span class="bottom-nav-count" data-waitcount hidden></span>' : "";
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
  // "Espera por você" (menu e barra de baixo) mostra a soma.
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
    }
    const total = waiting ? Number(waiting.total) || 0 : 0;
    if (total > 0) {
      const text = total > 99 ? "99+" : String(total);
      const menuTotal = host.querySelector('[data-navcount="pending"]');
      if (menuTotal) menuTotal.textContent = text;
      const barBadge = document.querySelector("[data-waitcount]");
      if (barBadge) {
        barBadge.textContent = text;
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
  if (res.ok) panelChanged();
  return { status: res.status, body };
}

/* ── One change, every page ──────────────────────────────────────────────
 * Every write goes through postPanel. After it, every open page of the panel (this tab and the
 * others) hears "panel:changed" and reads again, so nothing done in one page is missing in another. */
let _csrf = null;

async function csrfInfo() {
  if (!_csrf) _csrf = await getJSON("/api/gui/csrf");
  return _csrf;
}

/* ── one project at a time ──
 * The choice is kept on this phone and holds on every page that has the picker. Items carry `project`
 * (bin/lib_projects.py); "none" is what belongs to no project. */
const ProjectPick = {
  list: [], value: "",
  read() {
    const asked = new URLSearchParams(location.search).get("project");
    try { if (asked !== null) localStorage.setItem("llms-surf.project", asked); this.value = asked !== null ? asked : localStorage.getItem("llms-surf.project") || ""; } catch (_) { this.value = asked || ""; }
  },
  has(it) { return !this.value || (this.value === "none" ? !it.project : it.project === this.value); },
  of(it) { return this.list.find((p) => p.id === it.project); },
  async mount(host, onChange) {
    this.read();
    try { this.list = (await getJSON("/api/gui/boards")).projects || []; } catch (_) { this.value = ""; return; }
    if (this.value && this.value !== "none" && !this.list.some((p) => p.id === this.value)) this.value = "";
    if (this.list.length < 2 && !this.value) return;
    const opts = [["", "Todos os projetos"], ...this.list.map((p) => [p.id, p.title]), ["none", "Sem projeto"]];
    host.innerHTML = `<select class="pj-pick" aria-label="Ver um projeto">${opts.map(([v, t]) => `<option value="${esc(v)}"${v === this.value ? " selected" : ""}>${esc(t)}</option>`).join("")}</select>`;
    host.firstChild.onchange = (ev) => {
      this.value = ev.target.value;
      try { localStorage.setItem("llms-surf.project", this.value); } catch (_) { /* no storage */ }
      onChange();
    };
    onChange();
  },
};


async function postPanel(url, payload) {
  const send = async () => fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": (await csrfInfo()).token },
    body: JSON.stringify(payload),
  });
  let res = await send();
  if (res.status === 403) { _csrf = null; res = await send(); }  // the panel restarted: a new token
  const body = await res.json().catch(() => ({}));
  if (!res.ok || !body.ok) throw new Error(body.error || `HTTP ${res.status}`);
  panelChanged();
  return body;
}

const _panelChannel = typeof BroadcastChannel === "function" ? new BroadcastChannel("llms-surf-panel") : null;
if (_panelChannel) _panelChannel.onmessage = () => document.dispatchEvent(new CustomEvent("panel:changed"));

function panelChanged() {
  if (_panelChannel) _panelChannel.postMessage("changed");
  document.dispatchEvent(new CustomEvent("panel:changed"));
}

let _toastTimer = 0;
function panelToast(text, undo) {
  let box = document.getElementById("panel-toast");
  if (!box) {
    box = document.createElement("div");
    box.id = "panel-toast";
    box.className = "panel-toast";
    box.setAttribute("role", "status");
  }
  box.innerHTML = `<span>${esc(text)}</span>${undo ? '<button type="button">Desfazer</button>' : ""}`;
  if (undo) box.querySelector("button").addEventListener("click", () => { box.hidden = true; undo(); });
  box.hidden = false;
  (document.querySelector("dialog[open]") || document.body).appendChild(box);
  clearTimeout(_toastTimer);
  _toastTimer = setTimeout(() => { box.hidden = true; }, 8000);
}

/* "Deixa pra lá": the thing leaves every list of the panel at once. Nothing is deleted, and it can be
 * undone here or later in "Espera por você". */
async function letGo(keys, title) {
  try {
    const out = await postPanel("/api/gui/archive", { op: "archive", keys });
    const what = keys.length > 1 && !title ? `${keys.length} itens guardados.` : `Deixado pra lá${title ? `: ${title.slice(0, 60)}` : ""}.`;
    const left = out.still_queued || [];
    panelToast(what + (left.length ? ` Atenção: ${left.length === 1 ? `"${left[0].slice(0, 50)}" continua na fila e ainda pode` : `${left.length} continuam na fila e ainda podem`} rodar.` : ""), () => bringBack(keys));
    return true;
  } catch (err) {
    panelToast(`Não deu para guardar: ${err.message || err}`);
    return false;
  }
}

async function bringBack(keys) {
  try {
    const out = await postPanel("/api/gui/archive", { op: "restore", keys });
    panelToast(out.notes && out.notes.length ? "Voltou para a lista, mas não consegui devolver à fila." : "Voltou para a lista.");
    return true;
  } catch (err) {
    panelToast(`Não deu para trazer de volta: ${err.message || err}`);
    return false;
  }
}

function letGoButton(keys, title, label = "Deixa pra lá") {
  return `<button type="button" class="btn let-go" data-letgo="${esc(JSON.stringify(keys))}" data-title="${esc(title || "")}">${esc(label)}</button>`;
}

document.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-letgo]");
  if (!b) return;
  ev.preventDefault();
  ev.stopPropagation();
  b.disabled = true;
  if (!await letGo(JSON.parse(b.dataset.letgo), b.dataset.title)) b.disabled = false;
}, true);

/* ── "Too fast here": what each plan's pace asks for now ───────────────── */
function fmtHour(iso) {
  const [day, hour] = fmtTs(iso).split(" ");
  return day === fmtTs(Date.now() / 1000).split(" ")[0] ? hour : `${day} às ${hour}`;
}

const PACE_KIND = {
  brake: ["segure", "badge-critical"], paused: ["parado", "badge-warning"],
  save: ["economize", "badge-warning"], accelerate: ["pode usar", "badge-nominal"],
};

function paceText(a) {
  const back = fmtHour(a.until);
  const resets = a.long_extra_resets === 1 ? "1 reset guardado" : `${a.long_extra_resets} resets guardados`;
  const spare = () => `a semana tem ${a.long_left_pct}% sobrando${a.long_extra_resets ? ` e você tem ${resets}` : ""}`;
  const save = () => `sobram ${a.long_left_pct}% da semana até ${fmtHour(a.long_reset_at)}, cabem uns ${String(a.long_fits_pct_per_day).replace(".", ",")}% por dia`;
  const then = a.after === "accelerate" ? ` Depois, use bem: ${spare()}.` : a.after === "save" ? ` Quando voltar, economize: ${save()}.` : "";
  if (a.kind === "brake") {
    return [`Rápido demais. Restam ${a.left_pct}% até ${back}, e nesse ritmo acaba às ${fmtHour(a.dry_at)}.`,
      `Segure agora: até lá cabem uns ${String(a.fits_pct_per_hour).replace(".", ",")}% por hora.${then}`];
  }
  if (a.kind === "paused") return [`Sem cota até ${back}.`, `Nada roda nele até lá.${then}`];
  if (a.kind === "save") return ["A semana é que pesa.", `${save()[0].toUpperCase()}${save().slice(1)}. Guarde para o que só ele faz.`];
  return ["Boa hora para usar.", `A janela curta está com ${a.left_pct}% até ${back}, e ${spare()}.`];
}

function paceAlertHtml(a, full) {
  const [badge, cls] = PACE_KIND[a.kind] || PACE_KIND.save;
  const [lead, rest] = paceText(a);
  return `<div class="pace-alert pace-${esc(a.kind)}" data-pace="${esc(a.key)}">
    <div class="pace-top"><span class="${cls}">${badge}</span><a href="subscriptions.html"><strong>${esc(a.label)}</strong></a>
      <button type="button" class="pace-ok" data-pace-ok="${esc(a.key)}" aria-label="Já vi o aviso de ${esc(a.label)}">ok</button></div>
    <div><strong>${esc(lead)}</strong> ${full ? esc(rest) : ""}${full && a.estimated ? ' <span class="pace-est">(ritmo estimado)</span>' : ""}</div></div>`;
}

const PACE_SEEN = "llms-surf.pace-seen";
function paceSeen() {
  try { return JSON.parse(localStorage.getItem(PACE_SEEN) || "[]"); } catch (_) { return []; }
}

/* On every page: only what asks to hold back. "Pode usar" shows where the owner looks at the plans. */
async function renderPace() {
  const page = document.body.dataset.page || "";
  const main = document.querySelector("main.content");
  if (!main || page === "vote" || page === "record" || page === "board") return;  // full attention there; the board says it on its own line
  let alerts;
  try { alerts = (await getJSON("/api/gui/pace")).alerts || []; } catch (_) { return; }
  const full = page === "subscriptions" || page === "home";
  const seen = paceSeen();
  const show = alerts.filter((a) => !seen.includes(a.key) && (full || a.kind === "brake"));
  let host = document.getElementById("pace-alerts");
  if (!host) {
    host = document.createElement("section");
    host.id = "pace-alerts";
    host.setAttribute("aria-label", "Avisos de ritmo de gasto");
    main.insertBefore(host, main.firstChild);
    host.addEventListener("click", (ev) => {
      const ok = ev.target.closest("[data-pace-ok]");
      if (!ok) return;
      try { localStorage.setItem(PACE_SEEN, JSON.stringify([...paceSeen(), ok.dataset.paceOk].slice(-60))); } catch (_) { /* no storage */ }
      ok.closest(".pace-alert").remove();
      window.dispatchEvent(new Event("resize"));
    });
  }
  const html = show.map((a) => paceAlertHtml(a, full)).join("");
  if (host.dataset.sig !== html) { host.dataset.sig = html; host.innerHTML = html; window.dispatchEvent(new Event("resize")); }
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
  const cards = Number(w.cards) || 0;
  if (cards > 0) {
    items.push(`<a class="wt-item" href="${esc(w.cards_href || "board.html")}">
      <span class="wt-num">${esc(cards)}</span>
      <span class="wt-label">${cards === 1 ? "decisão sua" : "decisões suas"} no Kanban</span>
      <span class="badge-warning">decidir</span></a>`);
  }
  if (w.media > 0) {
    items.push(`<a class="wt-item" href="${esc(w.media_href || "media.html?filter=pending")}">
      <span class="wt-num">${esc(w.media)}</span>
      <span class="wt-label">${w.media === 1 ? "arquivo aguardando" : "arquivos aguardando"} sua revisão</span>
      <span class="badge-warning">mídia</span></a>`);
  }
  for (const r of (w.replies || [])) {
    const key = `dispatch:${r.source === "oracfit" ? "run:" : ""}${r.id}`;
    items.push(`<div class="wt-pair"><a class="wt-item" href="${esc(r.href || "#")}" title="${esc(r.title || "")}">
      <span class="wt-label"><strong>${esc(r.title || r.id)}</strong>${r.text ? `<br>${esc(r.text)}` : ""}</span>
      <span class="badge-critical">${esc(REPLY_SOURCE[r.source] || "resposta")}</span></a>${letGoButton([key], r.title || r.id)}</div>`);
  }
  const title = w.total > 0 ? `Espera por você (${w.total})` : "Espera por você";
  if (!items.length) {
    return `<section class="wt-box" id="waiting-box"><div class="wt-title">${title}</div>
      <div class="empty-note">Nada esperando a sua decisão agora.</div></section>`;
  }
  return `<section class="wt-box has-items" id="waiting-box"><div class="wt-title">${title}</div>${items.join("")}
    <a class="btn" href="pending.html">Ver tudo e limpar</a></section>`;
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
  renderPace();
  setInterval(renderPace, 60000);
});

/* board.js — the Kanban page. Data: /api/gui/board (bin/lib_board.py). Depends on gui.js.
 *
 * A card's column comes from the server: `doing` only while a dispatch of the card is alive. So the
 * page never writes `doing`; dropping a card there opens "Entregar a um agente".
 * Address: board.html?id=<board>&card=<card id> opens a card. id=all is every board in one: the ids are
 * then <board>/<card>, and each write goes to the card's own board. */
"use strict";
{
const $ = (i) => document.getElementById(i);
const POLL_MS = 4000;
const ALL = "all";
const S = new Map(), els = new Map(), pend = {}, queue = {}, dec = new Map();
let meta = null, boardId = "", rev = "", agentStates = {}, handOff = { enabled: false, machines: [], executors: [] };
let projects = [], boardList = [], ownColumns = {};
let failed = false, sheetSig = "", view = "status", active = "queue", drag = null, dirty = false, openId = null, mode = "", mute = 0, loaded = false, decTimer = 0;
const params = new URLSearchParams(location.search);
let wantCard = params.get("card") || "";
const uiKey = () => "llms-surf.board." + boardId;
const keep = () => { try { localStorage.setItem(uiKey(), JSON.stringify({ view, active })); } catch (_) { /* no storage */ } };

const every = () => boardId === ALL;
const ref = (id) => (every() ? { board: id.slice(0, id.indexOf("/")), id: id.slice(id.indexOf("/") + 1) } : { board: boardId, id });
const flat = (k) => k.flat(9).filter((x) => x != null && x !== false);
const h = (t, p = {}, ...k) => {
  const e = document.createElement(t);
  for (const [a, v] of Object.entries(p)) {
    if (v == null || v === false) continue;
    if (a.startsWith("on")) e.addEventListener(a.slice(2), v);
    else if (a === "value") e.value = v;
    else e.setAttribute(a, v === true ? "" : v);
  }
  e.append(...flat(k));
  return e;
};
const opts = (l, cur) => l.map(([v, t]) => h("option", { value: v, selected: v === cur }, t));
const str = (v) => (v == null ? "" : String(v));
const name = (l, k) => (l.find((x) => x[0] === k) || [0, k || ""])[1];

const STATUS = () => meta.columns, STAGE = () => meta.stages || [];
const lastCol = () => STATUS()[STATUS().length - 1][0];
const cols = () => (view === "status" ? STATUS() : STAGE());
const isLive = (c) => c.status === lastCol();
const liveStage = () => meta.live_stage || "";
const group = (c) => (view === "status" ? c.status : isLive(c) && liveStage() ? liveStage() : c.stage);
const byOrder = (a, b) => (every() && isLive(a) ? str(b.status_at).localeCompare(str(a.status_at)) : 0) || a.order - b.order || (a.id < b.id ? -1 : 1);
const projectOf = (c) => projects.find((p) => p.id === c.project);
const cards = () => [...S.values()].filter((c) => !c.archived);
const inCol = (k) => cards().filter((c) => group(c) === k).sort(byOrder);
const label = (c) => c.num || c.short || c.title.slice(0, 26);
const agents = () => [...new Set([...Object.keys(meta.agents || {}), ...cards().map((c) => c.doer).filter(Boolean)])];
const late = (c, d) => c.status === "queue" && d.status === "queue" && d.order > c.order;
const waits = (c) => c.status === "decide" || (!!c.recommendation && !c.decided_at && !isLive(c));
const changed = (c) => !!c.base && ["doer", "support", "status", "stage", "order"].some((k) => c.base[k] !== undefined && c.base[k] !== (k === "status" ? c.chosen_status || c.status : c[k]));
const RUN = { running: "rodando", queued: "na fila do robô", ready: "pronta na reserva", failed: "falhou", done: "terminou" };
const WHY = { failed: "A última tentativa falhou.", silent: "Estava rodando e parou de dar sinal.", idle: "Marcado como Fazendo, mas sem nenhum robô nele." };

function agentNote(agent) {
  const s = agentStates[agent];
  if (!s) return "";
  if (s.kind === "paused") return `sem cota até ${fmtHour(s.until)}`;
  if (s.kind === "brake") return `gastando rápido, segure até ${fmtHour(s.until)}`;
  if (s.kind === "save") return `economize: ${s.long_left_pct}% da semana`;
  return "";
}

/* ── writes ── */
function write(id, fn) {
  pend[id] = (pend[id] || 0) + 1; failed = false; status();
  queue[id] = (queue[id] || Promise.resolve()).then(fn).then(() => true)
    .catch((err) => { failed = true; panelToast(`Não consegui salvar: ${err.message || err}`); return false; })
    .finally(() => { if (!--pend[id]) delete pend[id]; status(); if (!Object.keys(pend).length) load(true); });
  return queue[id];
}
function status() {
  const e = $("bd-st"); if (!e) return;
  const n = Object.keys(pend).length;
  e.textContent = n ? "Salvando…" : failed ? "Não salvou" : "✓ Tudo salvo"; e.className = !n && failed ? "bad" : "";
}
const send = (op, id, extra = {}) => {
  const own = (p) => {
    if (!every() || !p) return p;
    const keys = ownColumns[ref(id).board], o = { ...p };
    if (p.depends) o.depends = p.depends.map((d) => ref(d).id);
    if (keys && p.status && !keys.includes(p.status)) o.status = p.status === lastCol() ? keys[keys.length - 1] : keys[0];
    return o;
  };
  return postPanel("/api/gui/board", { op, ...ref(id), ...extra, ...(extra.set ? { set: own(extra.set) } : {}) });
};
const undoOf = (c, p) => { const cur = S.get(c.id) || c, o = {}; for (const k in p) o[k] = k === "status" ? cur.chosen_status || cur.status : cur[k] === undefined ? "" : cur[k]; return o; };
function patch(c, p, msg) {
  const cur = S.get(c.id) || c, old = undoOf(c, p);
  S.set(c.id, { ...cur, ...p, ...(p.status ? { chosen_status: p.status, alert: "" } : {}) }); render();
  const w = write(c.id, () => send("update", c.id, { set: p }));
  if (msg) panelToast(msg, () => patch(S.get(c.id) || c, old));
  return w;
}
function setAgent(c, v) {
  const p = { doer: v }; let m = `${label(c)}: ${v} faz`;
  if (c.support && c.support.includes(v)) { p.support = ""; m += ", agora sem apoio"; }
  const note = agentNote(v); if (note) m += ` (${note})`;
  patch(c, p, m);
}
function orderFor(id, k, before) {
  const l = inCol(k).filter((x) => x.id !== id), i = before ? l.findIndex((x) => x.id === before) : -1, j = i < 0 ? l.length : i, a = l[j - 1], b = l[j];
  return a && b ? (a.order + b.order) / 2 : a ? a.order + 100 : b ? b.order - 100 : 100;
}
function colPatch(c, k) {
  if (view === "status") return k === c.status ? {} : { status: k };
  if (k === group(c)) return {};
  return k === liveStage() ? { status: lastCol() } : { stage: k, ...(isLive(c) ? { status: "queue" } : {}) };
}
function place(c, k, before) {
  if (view === "status" && k === "doing" && c.status !== "doing") { handSheet(c.id); return false; }
  if (view === "status" && c.status === "doing" && k !== "doing") {
    panelToast("Tem um robô trabalhando neste cartão. Ele sai de Fazendo quando o robô terminar."); return false;
  }
  if (every()) {  // the order between projects is not anyone's: only the column changes here
    const p = colPatch(c, k), keys = ownColumns[c.board];
    if (keys && p.status && p.status !== lastCol() && p.status !== "queue" && !keys.includes(p.status)) { panelToast(`O Kanban de ${(projectOf(c) || {}).title || c.board} não tem a coluna ${name(cols(), k)}.`); return false; }
    if (!Object.keys(p).length) { panelToast("A ordem se muda no Kanban do projeto. Aqui só muda a coluna."); return false; }
    patch(c, p, `${label(c)}: ${name(cols(), k)}`); return true;
  }
  const l = inCol(k), i = l.findIndex((x) => x.id === c.id);
  if (i >= 0 && (l[i + 1]?.id || null) === (before || null)) return false;
  const rest = inCol(k).filter((x) => x.id !== c.id);
  patch(c, { ...colPatch(c, k), order: orderFor(c.id, k, before) }, `${label(c)}: ${name(cols(), k)}, ${before ? rest.findIndex((x) => x.id === before) + 1 : rest.length + 1}º`);
  return true;
}

/* ── cards ── */
const gripIcon = () => { const t = document.createElement("template"); t.innerHTML = '<svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" aria-hidden="true"><path d="M5 8h14M5 12h14M5 16h14"/></svg>'; return t.content.firstChild; };
const dot = (v) => h("i", { style: "background:" + ((meta.agents[v] || {}).color || "#4aa39a").replace(/[^#\w(),.% -]/g, "") });
function depChips(c, max) {
  const d = c.depends || []; if (!d.length) return null;
  return h("p", { class: "bd-deps" }, "Depende de", d.slice(0, max).map((i) => {
    const x = S.get(i);
    return h("span", { class: x ? (isLive(x) ? "ok" : late(c, x) ? "late" : null) : null }, x ? label(x) + (!isLive(x) && late(c, x) ? ", que está depois" : "") : str(i));
  }), d.length > max ? `e mais ${d.length - max}` : null);
}
const runLink = (d) => h("a", { class: "bd-run", href: "task.html?id=" + encodeURIComponent(d.id) }, h("i", { class: "bd-dot " + (d.stale ? "" : d.state) }),
  h("span", {}, [d.stale ? "sem sinal" : RUN[d.state] || d.state, str(d.model).split("/").pop() || d.executor, d.machine].filter(Boolean).join(" · ")));
function whoLine(c) {
  const note = agentNote(c.doer);
  return h("div", { class: "bd-who" }, h("span", { class: "bd-pill" }, dot(c.doer),
    h("select", { "aria-label": "Quem faz " + label(c), onchange: (e) => setAgent(S.get(c.id), e.target.value) }, c.doer ? null : h("option", { value: "" }, "Sem agente"), opts(agents().map((a) => [a, a]), c.doer))),
  note && !isLive(c) ? h("small", { class: "off" }, note) : null, c.support ? h("small", {}, c.support) : null,
  waits(c) ? h("button", { class: "bd-b go open-dec", type: "button" }, "Decidir") : null);
}
/* a card the owner tests: a link that opens the thing, and what came of it */
const playWord = (c) => c.play_label || meta.play_label || "Testar";
const playLink = (c, t, cls = "") => (/^https:\/\//.test(c.play || "") ? h("a", { class: "bd-b go " + cls, href: c.play, target: "_blank", rel: "noopener", draggable: "false" }, t) : null);
const projectTag = (c) => { const p = projectOf(c); return p ? h("span", { class: "bd-proj" }, h("i", { style: "background:" + p.color.replace(/[^#\w]/g, "") }), p.title) : null; };
function cardEl(c, pos) {
  const run = (c.dispatches || [])[0];
  const show = run && (run.state === "running" || run.state === "queued" || run.state === "ready" || !isLive(c));
  return h("article", { class: "bd-card" + (c.status === "doing" ? " live" : ""), "data-id": c.id },
    every() ? projectTag(c) : null,
    h("div", { class: "bd-top" }, every() ? null : `${pos}º`, h("b", {}, c.num), h("span", { class: "bd-tag" }, [c.status === "decide" && c.note || null,
      every() ? (isLive(c) ? null : c.stage_label) : view === "status" ? (isLive(c) ? null : name(STAGE(), c.stage)) : isLive(c) ? null : name(STATUS(), c.status), c.play && c.result ? (c.result === "ok" ? "deu certo" : "deu problema") : null, changed(c) ? "mudado" : null].filter(Boolean).join(", ")),
      h("button", { class: "bd-ic bd-grip", type: "button", "aria-label": "Arrastar " + label(c) }, gripIcon())),
    h("button", { class: "bd-open", type: "button" }, c.title),
    show ? runLink(run) : null, c.alert && !isLive(c) ? h("p", { class: "bd-why" }, WHY[c.alert] || "") : null,
    depChips(c, 5), isLive(c) && !c.doer ? null : whoLine(c), c.play && !isLive(c) ? h("div", { class: "bd-row" }, playLink(c, playWord(c))) : null);
}
const match = (c) => {
  const a = $("bd-agent").value, q = $("bd-q").value.trim().toLowerCase();
  if (a === "*changed" ? !changed(c) : a === "*wait" ? !waits(c) : a && c.doer !== a && !str(c.support).includes(a)) return false;
  return !q || [c.num, c.title, c.doer, c.support, c.detail].join(" ").toLowerCase().includes(q);
};
let builtFor = "";
function build() {
  builtFor = view + JSON.stringify(cols()); els.clear();
  $("board").replaceChildren(...cols().map(([k, t]) => h("section", { class: "bd-col", "data-k": k, "aria-label": t }, h("h3", {}, t, h("span", {})), h("p", { class: "bd-hint", hidden: true }), h("div", { class: "bd-list" }))));
  $("bd-tabs").replaceChildren(...cols().map(([k]) => h("button", { type: "button", "data-k": k, onclick: () => go(k) })));
  if (!cols().some((x) => x[0] === active)) active = cols()[view === "status" ? Math.min(1, cols().length - 1) : 0][0];
  requestAnimationFrame(() => go(active, true));
}
function go(k, now) {
  const s = $("board").querySelector(`[data-k="${CSS.escape(k)}"]`); if (!s) return;
  const b = $("board"); b.scrollTo({ left: s.offsetLeft - b.offsetLeft, behavior: now ? "instant" : undefined }); mark(k);
}
function mark(k) {
  active = k; keep();
  for (const t of $("bd-tabs").children) {
    const on = t.dataset.k === k; t.setAttribute("aria-current", on);
    if (on) { const r = $("bd-tabs"); r.scrollLeft = t.offsetLeft - r.offsetLeft - r.clientWidth / 2 + t.offsetWidth / 2; }
  }
}
const HINT = { doing: "Só aparece aqui o que um robô está fazendo agora. Solte um cartão aqui para entregar a um agente." };
function render() {
  if (!loaded) return;
  if (drag) { dirty = true; return; }
  if (builtFor !== view + JSON.stringify(cols())) build();
  const seen = new Set(), filtering = $("bd-agent").value || $("bd-q").value.trim();
  $("v-status").setAttribute("aria-pressed", view === "status"); $("v-stage").setAttribute("aria-pressed", view === "stage");
  for (const [k, t] of cols()) {
    const sec = $("board").querySelector(`[data-k="${CSS.escape(k)}"]`), list = sec.lastElementChild, all = inCol(k), show = [];
    all.forEach((c, i) => {
      if (!match(c)) return; seen.add(c.id);
      const sig = JSON.stringify([c, i, view, agentStates, (c.depends || []).map((d) => { const x = S.get(d); return x && [label(x), x.status, late(c, x)]; }), agents().length]), old = els.get(c.id);
      if (old?.sig !== sig) {
        const e = cardEl(c, i + 1), focused = old?.e.contains(document.activeElement) && document.activeElement.tagName;
        if (old?.e.isConnected) old.e.replaceWith(e);
        els.set(c.id, { e, sig });
        if (focused) e.querySelector(focused === "SELECT" ? "select" : ".bd-open")?.focus();
      }
      show.push(els.get(c.id).e);
    });
    sec.querySelector("h3 span").textContent = filtering ? `${show.length} de ${all.length}` : all.length;
    const hint = sec.querySelector(".bd-hint"), ht = str((meta.notes || {})[view + "-" + k]) || (view === "status" ? HINT[k] || "" : ""); hint.textContent = ht; hint.hidden = !ht;
    $("bd-tabs").querySelector(`[data-k="${CSS.escape(k)}"]`).textContent = `${t} ${filtering ? show.length : all.length}`;
    if (!show.length) show.push(h("div", { class: "empty-note" }, filtering ? "Nada aqui com esse filtro." : k === "doing" ? "Nenhum robô trabalhando agora." : "Nenhum cartão aqui. Arraste um pra cá."));
    show.forEach((e, i) => { if (list.children[i] !== e) list.insertBefore(e, list.children[i] || null); });
    while (list.children.length > show.length) list.lastElementChild.remove();
  }
  for (const id of els.keys()) if (!seen.has(id)) els.delete(id);
  const a = $("bd-agent"), cur = a.value, want = [["", "Todos os agentes"], ["*wait", "Falta decidir"], ...agents().map((x) => [x, x]), ["*changed", "Só o que mudou"]];
  if (a.options.length !== want.length) a.replaceChildren(...opts(want, cur));
  const off = Object.entries(agentStates).filter(([, s]) => s.kind === "paused" || s.kind === "brake" || s.kind === "save").map(([n]) => `${n}: ${agentNote(n)}`);
  $("bd-quota").textContent = off.join(" · "); $("bd-quota").hidden = !off.length;
  if (openId && mode === "view" && !$("bd-in").contains(document.activeElement?.closest?.("input,textarea")) && sigOf(openId) !== sheetSig) sheet(openId);
}

/* ── drag ── */
const board = $("board");
let press = null;
board.addEventListener("pointerdown", (e) => {
  if (e.button || drag || press) return;
  const card = e.target.closest(".bd-card"); if (!card || e.target.closest("select,a")) return;
  const grip = !!e.target.closest(".bd-grip");
  press = { id: card.dataset.id, card, x: e.clientX, y: e.clientY, pid: e.pointerId, touch: e.pointerType !== "mouse", grip };
  if (grip && press.touch) start(e.clientX, e.clientY);
  else if (press.touch) press.t = setTimeout(() => { if (press && !drag) { navigator.vibrate?.(15); start(press.x, press.y); } }, 320);
});
function start(x, y) {
  const r = press.card.getBoundingClientRect(), g = press.card.cloneNode(true); clearTimeout(press.t);
  g.classList.add("bd-ghost"); g.style.width = r.width + "px"; g.removeAttribute("data-id");
  drag = { ...press, g, dx: x - r.left, dy: y - r.top, x, y, slot: h("div", { class: "bd-slot" }), moved: false };
  document.body.append(g); press.card.classList.add("src"); board.classList.add("drag");
  aim(); tick();
}
function aim() {
  const { x, y, g, dx, dy } = drag; g.style.transform = `translate(${x - dx}px,${y - dy}px) rotate(1.5deg)`;
  let best = board.children[0], bd = 1e9;
  for (const c of board.children) { const r = c.getBoundingClientRect(), d = x < r.left ? r.left - x : x > r.right ? x - r.right : 0; if (d < bd) { bd = d; best = c; } }
  const list = best.lastElementChild, next = [...list.querySelectorAll(".bd-card:not(.src)")].find((c) => { const r = c.getBoundingClientRect(); return y < r.top + r.height / 2; }) || null;
  if (drag.col !== best || drag.next !== next || !drag.slot.isConnected) {
    drag.col?.classList.remove("over"); best.classList.add("over");
    list.insertBefore(drag.slot, next); drag.col = best; drag.next = next;
    if (best.dataset.k !== active) mark(best.dataset.k);
  }
}
function tick() {
  if (!drag) return;
  const { x, y } = drag, b = board.getBoundingClientRect(), l = drag.col.lastElementChild, r = l.getBoundingClientRect();
  if (drag.moved) {
    const E = 44, v = x < b.left + E ? -1 : x > b.right - E ? 1 : 0; if (v) board.scrollLeft += v * 9;
    if (y < r.top + 60) l.scrollTop -= 9; else if (y > r.bottom - 70) l.scrollTop += 9;
    aim();
  }
  drag.raf = requestAnimationFrame(tick);
}
document.addEventListener("pointermove", (e) => {
  if (drag) { if (e.pointerId !== drag.pid) return; if (Math.hypot(e.clientX - drag.x, e.clientY - drag.y) > 2) drag.moved = true; drag.x = e.clientX; drag.y = e.clientY; aim(); return; }
  if (!press || e.pointerId !== press.pid) return;
  const d = Math.hypot(e.clientX - press.x, e.clientY - press.y);
  if (press.touch) { if (d > 9) { clearTimeout(press.t); press = null; } } else if (d > 5) { start(press.x, press.y); drag.moved = true; }
});
document.addEventListener("touchmove", (e) => { if (drag && e.cancelable) e.preventDefault(); }, { passive: false });
function end(ok) {
  clearTimeout(press?.t); press = null; if (!drag) return;
  const d = drag; cancelAnimationFrame(d.raf); d.g.remove(); d.slot.remove(); d.card.classList.remove("src"); d.col?.classList.remove("over"); board.classList.remove("drag");
  const next = d.next?.dataset.id || null; drag = null; mute = Date.now() + 350;
  const c = S.get(d.id);
  if (!(ok && d.moved && c && place(c, d.col.dataset.k, next)) && dirty) render();
  dirty = false; go(d.col.dataset.k);
}
document.addEventListener("pointerup", (e) => { if ((drag || press)?.pid === e.pointerId) end(true); });
document.addEventListener("pointercancel", (e) => { if ((drag || press)?.pid === e.pointerId) end(false); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && drag) end(false); });
board.addEventListener("contextmenu", (e) => { if (e.target.closest(".bd-card")) e.preventDefault(); });
board.addEventListener("click", (e) => {
  if (Date.now() < mute) { e.preventDefault(); return; }
  const id = e.target.closest(".bd-open,.bd-grip,.open-dec")?.closest(".bd-card")?.dataset.id; if (id) sheet(id);
});
let scrollTimer = 0;
board.addEventListener("scroll", () => {
  if (drag) return; clearTimeout(scrollTimer);
  scrollTimer = setTimeout(() => {
    if (board.scrollWidth <= board.clientWidth + 4) return;
    let k = active, d = 1e9;
    for (const c of board.children) { const v = Math.abs(c.offsetLeft - board.offsetLeft - board.scrollLeft); if (v < d) { d = v; k = c.dataset.k; } }
    const act = board.querySelector(`[data-k="${CSS.escape(active)}"]`)?.getBoundingClientRect(), br = board.getBoundingClientRect();
    if (board.scrollLeft + board.clientWidth >= board.scrollWidth - 4 && act && act.left >= br.left - 4 && act.right <= br.right + 4) return;
    if (k !== active) mark(k);
  }, 90);
}, { passive: true });

/* ── the card sheet ── */
const dlg = $("bd-dlg"), inn = $("bd-in");
function show(foot, ...k) {
  const t = inn.scrollTop; inn.replaceChildren(...flat(k)); $("bd-ft").replaceChildren(...flat(foot)); status();
  if (!dlg.open) { dlg.showModal(); inn.scrollTop = 0; } else inn.scrollTop = t;
}
const btn = (t, onclick, cls = "", p = {}) => h("button", { class: "bd-b " + cls, type: "button", onclick, ...p }, t);
const doneFoot = () => [h("span", { id: "bd-st", role: "status" }), btn("Pronto", () => dlg.close(), "go")];
const bar = (t) => h("div", { class: "bd-bar" }, h("span", {}, t), h("button", { class: "bd-ic", type: "button", "aria-label": "Fechar", onclick: () => dlg.close() }, "✕"));
const field = (t, e) => h("label", { class: "bd-f" }, t, e);
function sigOf(id) {
  const c = S.get(id); if (!c) return "";
  const { decision, updated_at, by, ...x } = c;
  return JSON.stringify([x, view, agentStates, inCol(group(c)).map((y) => y.id), cards().filter((y) => x.depends.includes(y.id) || y.depends.includes(id)).map((y) => [y.id, y.title, y.status])]);
}
function rich(t) {
  const out = []; let ul = null;
  for (const l of str(t).split("\n")) {
    if (!l.trim()) { ul = null; continue; }
    if (l.startsWith("- ")) { if (!ul) out.push(ul = h("ul")); const m = l.slice(2).match(/^([^:.]{2,70}:)(.*)$/); ul.append(h("li", {}, m ? [h("b", {}, m[1]), m[2]] : l.slice(2))); }
    else { ul = null; out.push(h("p", {}, l)); }
  }
  return out;
}
function banner(id, t, undo) {
  if (openId !== id || mode !== "view") return;
  $("bd-ban")?.remove();
  inn.querySelector(".bd-bar").after(h("div", { class: "bd-ban", id: "bd-ban", role: "status" }, h("span", {}, t), undo ? h("button", { type: "button", onclick: () => { undo(); $("bd-ban")?.remove(); } }, "Desfazer") : null));
}
function saveDraft(id) {
  clearTimeout(decTimer); if (!dec.has(id)) return;
  const v = dec.get(id).trim(), c = S.get(id); dec.delete(id); if (c && v !== c.decision) patch(c, { decision: v });
}
function decide(id, accept) {
  const c = S.get(id), v = (dec.get(id) ?? c.decision).trim();
  if (!accept && !v && (c.recommendation || !c.detail)) { $("d-err").textContent = "Escreva a decisão primeiro."; $("d-txt").focus(); return; }
  clearTimeout(decTimer); dec.delete(id);
  const move = c.status === "decide";
  const p = { ...(move ? { status: "queue" } : {}), decision: accept ? "Recomendação aceita:\n" + c.recommendation : v || "Vale o texto do cartão.", decided_at: new Date().toISOString() };
  const old = { ...undoOf(c, p), decision: v };
  document.activeElement?.blur?.();
  const w = patch(c, p); inn.scrollTop = 0;
  w.then((ok) => { if (ok) banner(id, (accept ? "Recomendação aceita e salva." : "Decisão salva.") + (move ? " O cartão foi para Na fila." : ""), () => patch(S.get(id), old)); });
}
const said = new Map();
function played(id, result) {
  const c = S.get(id), report = (said.get(id) ?? str(c.report)).trim();
  if (result === "problem" && !report) { $("m-err").textContent = "Conte em poucas palavras o que deu errado."; $("m-txt").focus(); return; }
  said.delete(id); document.activeElement?.blur?.();
  const to = result === "ok" ? lastCol() : result === "problem" && STATUS().some((s) => s[0] === "review") ? "review" : "queue";
  patch(c, { result, report, played_at: new Date().toISOString(), status: to }, !result ? `${label(c)}: de volta para testar` : result === "ok" ? `${label(c)}: deu certo` : `${label(c)}: problema anotado, foi para ${name(STATUS(), to)}`);
  sheet(id);
}
function playBlock(c) {
  if (!c.play) return null;
  if (c.result) return h("section", { class: "bd-dec" }, h("h3", {}, c.result === "ok" ? "✓ Deu certo" : "Deu problema"), rich(c.report), btn("Testar de novo", () => played(c.id, ""), "wide"));
  return h("section", { class: "bd-dec" }, playLink(c, playWord(c) + " agora", "wide"), h("h3", { style: "margin-top:16px" }, "Já testou? Conte como foi"),
    h("label", { class: "bd-f" }, h("textarea", { id: "m-txt", rows: 2, placeholder: "O que você sentiu ou o que deu errado", "aria-label": "Como foi o teste", value: said.get(c.id) ?? str(c.report), oninput: (e) => { said.set(c.id, e.target.value); $("m-err").textContent = ""; } })),
    h("p", { class: "bd-err", id: "m-err", role: "alert" }), h("div", { class: "bd-row" }, btn("Deu certo", () => played(c.id, "ok"), "go", { id: "m-ok" }), btn("Deu problema", () => played(c.id, "problem"), "", { id: "m-bad" })));
}
function decBlock(c) {
  const rec = c.recommendation;
  if (waits(c)) {
    return h("section", { class: "bd-dec" },
      rec ? [h("h3", {}, "O que eu recomendo"), rich(rec), btn("Aceitar a recomendação", () => decide(c.id, true), "go wide", { id: "d-rec" }), h("h3", { style: "margin-top:18px" }, "Ou decida diferente")]
        : [h("h3", {}, "Sua decisão"), h("p", {}, "Ainda não há recomendação para este." + (c.detail ? " Se deixar em branco, vale o texto acima." : ""))],
      h("label", { class: "bd-f" }, h("textarea", { id: "d-txt", rows: 3, placeholder: "Escreva o que você decidiu", "aria-label": "Sua decisão", value: dec.get(c.id) ?? c.decision, oninput: (e) => {
        const v = e.target.value; dec.set(c.id, v); $("d-err").textContent = ""; clearTimeout(decTimer);
        decTimer = setTimeout(() => { const x = S.get(c.id); if (x && v.trim() !== x.decision) patch(x, { decision: v.trim() }); }, 1200);
      } })), h("p", { class: "bd-err", id: "d-err", role: "alert" }),
      btn(rec ? "Salvar a minha decisão" : "Está decidido", () => decide(c.id), rec ? "wide" : "go wide", { id: "d-ok" }));
  }
  if (c.decided_at) {
    return h("section", { class: "bd-dec done" }, h("h3", {}, "✓ Decidido"), rich(c.decision),
      btn("Reabrir a decisão", () => patch(S.get(c.id), { status: "decide", decided_at: "" }, `${label(c)}: de volta para Decidir`), "wide"));
  }
  return null;
}
dlg.addEventListener("close", () => { if (openId) saveDraft(openId); openId = null; mode = ""; const t = $("panel-toast"); if (t) document.body.append(t); });
dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });
const link = (c) => h("button", { class: "bd-lk", type: "button", onclick: () => { if (openId) saveDraft(openId); inn.scrollTop = 0; sheet(c.id); } }, h("b", {}, label(c)), h("span", {}, c.title), h("small", {}, name(STATUS(), c.status)));

function sheet(id) {
  const c = S.get(id); if (!c) { dlg.close(); return; }
  openId = id; mode = "view"; sheetSig = sigOf(id);
  const k = group(c), l = inCol(k), i = l.findIndex((x) => x.id === id), opens = cards().filter((x) => x.depends.includes(id)).sort(byOrder);
  const mv = (t, before, off) => btn(t, () => place(S.get(id), k, before), "", { disabled: off });
  const doer = h("select", { onchange: (e) => { if (e.target.value === "*") other(); else setAgent(S.get(id), e.target.value); } }, c.doer ? null : h("option", { value: "" }, "Sem agente"), opts([...agents().map((a) => [a, a]), ["*", "Outro…"]], c.doer));
  const other = () => { const n = h("input", { placeholder: "Nome do agente", onkeydown: (e) => { if (e.key === "Enter") n.blur(); }, onblur: () => { const v = n.value.trim(); n.remove(); if (v) setAgent(S.get(id), v); else sheet(id); } }); doer.replaceWith(n); n.focus(); };
  const sups = [...new Set([c.support, c.base?.support, ...(meta.supports || [])].filter(Boolean))];
  const sug = c.suggestion && c.base && c.base.doer !== undefined && (c.doer !== c.base.doer || str(c.support) !== str(c.base.support));
  const note = agentNote(c.doer), runs = c.dispatches || [];
  show(doneFoot(), bar(`Cartão ${c.num}` + (c.note && c.status === "decide" ? `, ${c.note.toLowerCase()}` : "")), every() ? projectTag(c) : null, h("h2", {}, c.title), rich(c.detail),
    btn(c.detail ? "Editar texto" : "Escrever detalhes", () => { saveDraft(id); edit(id); }), playBlock(c), decBlock(c),
    h("h3", {}, "Trabalho dos robôs"), c.alert ? h("p", { class: "bd-why" }, WHY[c.alert] || "") : null,
    runs.length ? runs.slice(0, 5).map(runLink) : h("p", { style: "color:var(--fg-secondary)" }, "Nenhum despacho deste cartão ainda."),
    h("div", { class: "bd-row" }, btn("Entregar a um agente", () => handSheet(id), runs.some((r) => r.state === "running" && !r.stale) ? "" : "go"), btn("Ligar a um despacho", () => linkSheet(id))),
    h("div", { class: "bd-two" }, field("Quem faz", doer),
      field("Apoio", h("select", { onchange: (e) => patch(S.get(id), { support: e.target.value }, `${label(c)}: ${e.target.value || "sem apoio"}`) }, opts([["", "Sem apoio"], ...sups.map((a) => [a, a])], c.support))),
      field("Situação", h("select", { disabled: c.status === "doing", onchange: (e) => patch(S.get(id), { status: e.target.value }, `${label(c)}: ${name(STATUS(), e.target.value)}`) }, opts(STATUS().filter((x) => x[0] !== "doing" || c.status === "doing"), c.status))),
      STAGE().length ? field("Etapa", h("select", { onchange: (e) => patch(S.get(id), { stage: e.target.value }, `${label(c)}: ${name(STAGE(), e.target.value)}`) }, opts(STAGE().filter((x) => x[0] !== liveStage() || c.stage === liveStage()), c.stage))) : null),
    note ? h("p", { class: "bd-why", style: "margin-top:10px" }, `${c.doer}: ${note}.`) : null,
    sug ? h("p", { style: "margin-top:10px" }, `A sugestão era: ${c.suggestion}. `, btn("Voltar à sugestão", () => patch(S.get(id), { doer: c.base.doer, support: str(c.base.support) }, `${label(c)}: de volta à sugestão`))) : null,
    every() ? h("div", { class: "bd-row", style: "margin-top:14px" }, h("a", { class: "bd-b wide", href: `board.html?id=${encodeURIComponent(ref(id).board)}&card=${encodeURIComponent(ref(id).id)}` }, `Abrir no Kanban de ${(projectOf(c) || {}).title || ref(id).board}`)) : null,
    every() ? null : h("h3", {}, `Ordem: ${i + 1}º de ${l.length} em ${name(cols(), k)}`),
    every() ? null : h("div", { class: "bd-row" }, mv("Topo", l[0]?.id === id ? l[1]?.id : l[0]?.id, i === 0), mv("Subir", l[i - 1]?.id, i === 0), mv("Descer", l[i + 2]?.id || null, i === l.length - 1), mv("Fim", null, i === l.length - 1)),
    c.depends.length ? [h("h3", {}, "Depende de"), c.depends.map((d) => (S.has(d) ? link(S.get(d)) : h("p", {}, d)))] : null,
    opens.length ? [h("h3", {}, "Libera"), opens.map(link)] : null,
    h("div", { class: "bd-row", style: "margin-top:20px" },
      btn("Deixa pra lá", async () => { dlg.close(); if (await letGo([`card:${ref(id).board}/${ref(id).id}`], c.title)) load(true); }),
      btn("Excluir cartão", () => {
        const { id: _, dispatches, chosen_status, status: st, auto, alert, archived, created_at, updated_at, status_at, by, board: _b, project: _p, stage_label: _s, play_label: _l, ...data } = S.get(id);
        S.delete(id); dlg.close(); render(); write(id, () => send("delete", id));
        panelToast(`${label(c)} excluído`, () => write(id, async () => {
          await send("create", id, { set: { ...data, status: chosen_status || st } });
          for (const d of dispatches || []) await send("link", id, { dispatch: d.id });
        }));
      }, "del")));
}

/* ── hand a card to an agent: writes a task in the queue, tied to the card ── */
function handSheet(id) {
  const c = S.get(id); if (!c) return;
  openId = id; mode = "hand";
  const back = () => { sheet(id); inn.scrollTop = 0; };
  if (!handOff.enabled) {
    show([h("span"), btn("Voltar", back, "go")], bar("Entregar a um agente"), h("h2", {}, c.title),
      h("p", {}, "Este painel está só para leitura: ele ainda não pode pôr tarefas na fila."),
      h("p", {}, "Para ligar, o serviço do painel precisa de ORACFIT_AGY_ACTIONS=1. Enquanto isso, um despacho feito por fora aparece aqui sozinho se levar a linha “Cartão: " + boardId + "/" + id + "”."));
    return;
  }
  const last = (() => { try { return JSON.parse(localStorage.getItem("llms-surf.hand") || "{}"); } catch (_) { return {}; } })();
  // an agent the queue cannot start yet must not turn silently into another one
  const own = (meta.agents[c.doer] || {}).executor, want = !c.doer ? last.executor || "" : handOff.executors.some((e) => e.id === own) ? own : "";
  const places = meta.dispatch || {};
  const text = [c.detail, c.decision ? "Decisão do dono: " + c.decision : ""].filter(Boolean).join("\n\n");
  const exe = h("select", { id: "h-exe" }, want ? null : h("option", { value: "" }, "Escolha"), opts(handOff.executors.map((e) => [e.id, e.model ? `${e.id} (${e.model})` : e.id]), want));
  const mac = h("select", { id: "h-mac" }, opts(handOff.machines.map((m) => [m, m]), last.machine || places.machine));
  const dir = h("input", { id: "h-dir", value: last.folder || places.folder || "", placeholder: "~/Projects/meu-projeto", autocapitalize: "off", spellcheck: "false" });
  const txt = h("textarea", { id: "h-txt", rows: 10, value: text });
  const err = h("p", { class: "bd-err", role: "alert" });
  const start = (park) => async (e) => {
    if (!exe.value) { err.textContent = "Escolha o agente."; return; }
    if (!dir.value.trim() || !txt.value.trim()) { err.textContent = !txt.value.trim() ? "Escreva o que o agente deve fazer." : "Diga em qual pasta o agente trabalha."; return; }
    e.target.disabled = true; err.textContent = "";
    try {
      await postPanel("/api/gui/board/dispatch", { ...ref(id), machine: mac.value, executor: exe.value, folder: dir.value.trim(), text: txt.value, park });
      try { localStorage.setItem("llms-surf.hand", JSON.stringify({ machine: mac.value, executor: exe.value, folder: dir.value.trim() })); } catch (_) { /* no storage */ }
      panelToast(park ? "Guardado na reserva. Só roda quando você mandar." : "Na fila. O agente pega em até um minuto."); await load(true); back();
    } catch (ex) { err.textContent = "Não deu: " + (ex.message || ex); e.target.disabled = false; }
  };
  const note = agentNote(c.doer);
  show([btn("Cancelar", back), h("span"), btn("Só guardar", start(true)), btn("Começar", start(false), "go")], bar("Entregar a um agente"), h("h2", {}, `${c.num} ${c.title}`.trim()),
    note ? h("p", { class: "bd-why" }, `${c.doer}: ${note}.`) : null,
    c.doer && !want ? h("p", { class: "bd-why" }, `A fila ainda não sabe começar ${c.doer}. Escolha outro agente ou entregue por fora.`) : null,
    h("div", { class: "bd-two", style: "margin:0 0 10px" }, field("Agente", exe), field("Máquina", mac)), field("Pasta do projeto", dir), field("O que ele deve fazer", txt), err,
    h("p", { style: "color:var(--fg-secondary)" }, "Começar põe na fila, e o agente gasta a cota dele. Só guardar deixa pronto, sem rodar."));
}
async function linkSheet(id) {
  const c = S.get(id); if (!c) return;
  openId = id; mode = "link";
  const back = () => { sheet(id); inn.scrollTop = 0; };
  const q = h("input", { type: "search", placeholder: "Nome do despacho", oninput: () => fill() }), list = h("div", {}, h("div", { class: "empty-note" }, "Carregando…"));
  show([h("span"), btn("Voltar", back, "go")], bar("Ligar a um despacho"), h("h2", {}, `${c.num} ${c.title}`.trim()), field("Buscar", q), list);
  let items = [];
  const mine = new Set((c.dispatches || []).map((d) => d.id));
  const fill = () => {
    const s = q.value.trim().toLowerCase(), found = items.filter((x) => !s || (x.title + x.id).toLowerCase().includes(s)).slice(0, 20);
    list.replaceChildren(...(found.length ? found.map((x) => h("button", { class: "bd-lk", type: "button", onclick: async () => {
      const op = mine.has(x.id) ? "unlink" : "link";
      await write(id, () => send(op, id, { dispatch: x.id })); await load(true); back();
      panelToast(op === "link" ? "Despacho ligado ao cartão." : "Despacho desligado do cartão.");
    } }, h("i", { class: "bd-dot " + x.state }), h("span", {}, x.title), h("small", {}, mine.has(x.id) ? "desligar" : [RUN[x.state], fmtTs(x.updated_at)].join(" · ")))) : [h("div", { class: "empty-note" }, "Nenhum despacho com esse nome.")]));
  };
  try { items = (await getJSON("/api/gui/delegations")).items || []; fill(); } catch (_) { list.replaceChildren(h("p", { class: "bd-err" }, "Não deu para ler os despachos agora.")); }
}

function edit(id) {
  const c = id ? S.get(id) : { num: "", title: "", detail: "", depends: [], doer: agents()[0] || "" }; if (!c) return;
  const targets = projects.flatMap((p) => p.boards.map((b) => [b, p.boards.length > 1 ? `${p.title}: ${(boardList.find((x) => x.id === b) || {}).title || b}` : p.title]));
  openId = id; mode = id ? "edit" : "new";
  const f = (i, v, t = "input", p = {}) => h(t, { id: i, value: v, ...p }), err = h("p", { class: "bd-err", role: "alert" });
  const form = h("form", { id: "e-form", onsubmit: (e) => {
    e.preventDefault();
    const title = $("e-title").value.trim(); if (!title) { err.textContent = "Falta o título."; $("e-title").focus(); return; }
    const bad = [], deps = [];
    for (const t of $("e-dep").value.split(",").map((x) => x.trim()).filter(Boolean)) { const x = [...S.values()].find((y) => y.id !== id && (y.id === t || y.num === t || label(y).toLowerCase() === t.toLowerCase())); if (x) deps.push(x.id); else bad.push(t); }
    if (bad.length) { err.textContent = "Não achei este cartão: " + bad.join(", "); $("e-dep").focus(); return; }
    const p = { title, num: $("e-num").value.trim(), depends: [...new Set(deps)], detail: $("e-det").value.trim() };
    if (every() && deps.some((d) => ref(d).board !== (id ? ref(id).board : $("e-board").value))) { err.textContent = "Um cartão só depende de outro do mesmo projeto."; $("e-dep").focus(); return; }
    if (id) { const old = undoOf(c, p), w = patch(c, p); sheet(id); inn.scrollTop = 0; w.then((ok) => { if (ok) banner(id, "Texto salvo.", () => patch(S.get(id), old)); }); return; }
    const k = active === "doing" ? "queue" : active, nid = (every() ? $("e-board").value + "/" : "") + "n-" + Date.now().toString(36);
    const st = view === "status" ? k : k === liveStage() ? lastCol() : "queue", stage = view === "stage" ? k : (STAGE()[0] || [""])[0];
    const data = { ...p, doer: $("e-doer").value, status: st, stage, order: orderFor(nid, k, null) };
    if (every()) delete data.stage;
    S.set(nid, { ...data, id: nid, ...(every() ? { board: ref(nid).board, project: (projects.find((x) => x.boards.includes(ref(nid).board)) || {}).id } : {}), support: "", dispatches: [], base: {}, chosen_status: st }); dlg.close(); render(); write(nid, () => send("create", nid, { set: data }));
    panelToast(`Criado no fim de ${name(cols(), k)}`); go(k);
    const l = board.querySelector(`[data-k="${CSS.escape(k)}"] .bd-list`); if (l) l.scrollTop = l.scrollHeight;
  } }, id || !every() ? null : field("Projeto", h("select", { id: "e-board" }, opts(targets, targets[0] && targets[0][0]))), field("Título", f("e-title", c.title, "textarea", { rows: 3 })),
  h("div", { class: "bd-two", style: "margin:0 0 10px" }, field("Número", f("e-num", c.num)), field("Depende de", f("e-dep", c.depends.map((x) => (S.has(x) ? label(S.get(x)) : x)).join(", "), "input", { placeholder: "103, 9.2" }))),
  id ? null : field("Quem faz", h("select", { id: "e-doer" }, opts(agents().map((a) => [a, a]), c.doer))), field("Como deve funcionar", f("e-det", c.detail, "textarea", { rows: 8 })), err);
  show([h("span"), btn("Cancelar", () => { if (id) { sheet(id); inn.scrollTop = 0; } else dlg.close(); }), h("button", { class: "bd-b go", type: "submit", form: "e-form" }, id ? "Salvar" : "Criar")], bar(id ? "Editar cartão " + c.num : "Novo cartão"), form);
  inn.scrollTop = 0;
}
$("bd-new").onclick = () => edit(null);
$("bd-about").onclick = () => {
  openId = null; mode = "about";
  show([h("span"), btn("Pronto", () => dlg.close(), "go")], bar("Sobre este quadro"), h("h2", {}, "O quadro e os despachos andam juntos"), rich(meta?.about || ""),
    h("ul", {}, ["Segure um cartão, ou puxe pelas três linhas, e arraste. Na borda da tela ele troca de coluna.", "Fazendo mostra só o que um robô está fazendo agora. Quando ele termina, o cartão vai sozinho para Revisar.",
      "Se o robô falha, o cartão volta para Na fila e diz o motivo.", "Toque no nome do agente para trocar quem faz. Se ele estiver sem cota, aparece quando volta.",
      "“Deixa pra lá” tira o cartão de todas as telas, sem apagar. Dá para trazer de volta em Espera por você."].map((t) => h("li", {}, t))));
};
$("v-status").onclick = () => { view = "status"; active = "queue"; keep(); render(); };
$("v-stage").onclick = () => { view = "stage"; active = (STAGE()[0] || [""])[0]; keep(); render(); };
$("bd-agent").onchange = render; $("bd-q").oninput = render;
$("bd-find").onclick = () => { const r = $("bd-qrow"); r.hidden = !r.hidden; $("bd-find").setAttribute("aria-expanded", !r.hidden); if (r.hidden) { $("bd-q").value = ""; render(); } else $("bd-q").focus(); };
$("bd-pick").onchange = () => { const v = $("bd-pick").value; location.href = v === "*projects" ? "projects.html" : "board.html?id=" + encodeURIComponent(v); };

/* ── data ── */
function take(d) {
  meta = d.meta; projects = d.projects || projects; ownColumns = d.own_columns || {}; agentStates = d.agent_states || {}; handOff = d.dispatch_from_board || handOff; rev = d.rev;
  const ids = new Set();
  for (const c of d.cards) { ids.add(c.id); if (!pend[c.id]) S.set(c.id, c); }
  for (const id of [...S.keys()]) if (!ids.has(id) && !pend[id]) S.delete(id);
  if (!loaded) {
    loaded = true; $("bd-msg").hidden = true; board.hidden = false; $("bd-tools").hidden = false; $("bd-new").hidden = false;
    $("bd-title").textContent = every() ? "Todos os projetos" : meta.title || "Kanban"; $("v-stage").parentNode.hidden = !STAGE().length;
    try { const p = JSON.parse(localStorage.getItem(uiKey()) || "{}"); if (p.view === "stage" && STAGE().length) view = "stage"; if (p.active) active = p.active; } catch (_) { /* no storage */ }
    if (params.get("filter") === "wait") requestAnimationFrame(() => { $("bd-agent").value = "*wait"; render(); });
  }
  render(); fit();
  if (wantCard) { const id = wantCard; wantCard = ""; if (S.has(id)) { const k = group(S.get(id)); go(k, true); sheet(id); } else panelToast("Este cartão não está mais no quadro."); }
}
let loading = null;
function load(force) {
  if (!boardId) return null;
  if (loading) return loading;
  loading = (async () => {
    try {
      const d = await getJSON(`/api/gui/board?id=${encodeURIComponent(boardId)}` + (force ? "" : `&rev=${encodeURIComponent(rev)}`));
      if (!d.unchanged) take(d);
    } catch (err) {
      if (!loaded) sayError(err);
    } finally { loading = null; }
  })();
  return loading;
}
function sayError(err) {
  $("bd-msg").replaceChildren(h("div", { class: "empty-note" }, "Não deu para abrir o quadro agora."), btn("Tentar de novo", boot, "go"),
    h("details", { class: "ver-mais" }, h("summary", {}, "Detalhe técnico"), h("p", {}, String(err.message || err))));
}
async function boot() {
  try {
    const got = await getJSON("/api/gui/boards"), boards = boardList = got.boards || [];
    if (!boards.length) { $("bd-msg").replaceChildren(h("div", { class: "empty-note" }, "Ainda não há nenhum quadro neste painel. Um quadro chega por importação: bin/board-import.py.")); return; }
    let lastBoard = ""; try { lastBoard = localStorage.getItem("llms-surf.board") || ""; } catch (_) { /* no storage */ }
    const many = boards.length > 1, first = many ? ALL : boards[0].id;
    boardId = [params.get("id"), lastBoard, first].find((x) => (x === ALL && many) || boards.some((b) => b.id === x));
    try { localStorage.setItem("llms-surf.board", boardId); } catch (_) { /* no storage */ }
    if (many) {
      const p = $("bd-pick"), n = boards.reduce((a, b) => a + b.decide, 0);
      p.replaceChildren(...opts([[ALL, "Todos os projetos" + (n ? ` (${n})` : "")], ...boards.map((b) => [b.id, b.title + (b.decide ? ` (${b.decide})` : "")]), ["*projects", "Arrumar os projetos…"]], boardId)); p.hidden = false; p.parentNode.classList.add("many");
    }
    await load(true);
  } catch (err) { sayError(err); }
}
/* the page is as tall as what the top and bottom bars leave free */
function fit() {
  const bars = ["mobile-topbar", "bottom-nav"].map((i) => $(i)).filter(Boolean).reduce((n, e) => n + (getComputedStyle(e).display === "none" ? 0 : e.offsetHeight), 0);
  document.body.style.setProperty("--bd-off", bars + "px");
}
window.addEventListener("resize", fit);
document.addEventListener("panel:changed", () => { if (!Object.keys(pend).length) load(false); });
document.addEventListener("DOMContentLoaded", () => { fit(); boot(); });
setInterval(() => { if (!document.hidden && !drag) load(false); }, POLL_MS);
}

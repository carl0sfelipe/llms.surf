"use strict";
/* Votar — the owner scores the rounds of media one at a time, thumb-first.
 * Data: GET /api/gui/votes (blind: no origin before the vote), media: /api/gui/votes/file,
 * save: POST /api/gui/votes with X-CSRF-Token. A half-scored round stays in localStorage,
 * so switching apps does not lose it. Double taps never record two votes. */

/* english-ok-begin: every text the owner reads on this screen is pt-BR on purpose */
const VT = {
  loadFail: "Não consegui carregar as rodadas de voto.",
  retry: "Tentar de novo",
  loading: "Carregando…",
  techSummary: "Detalhes técnicos",
  notConfigured: "Nenhuma votação configurada agora.",
  notConfiguredHow: "Quando uma votação for preparada, as rodadas aparecem aqui: você ouve ou vê cada opção, dá nota de 0 a 10 e escolhe a melhor.",
  notConfiguredTech: "Este painel não tem a pasta de votação configurada (variável ORACFIT_VOTES_DIR). Quem sobe o painel pode apontá-la para a pasta com rodadas.json.",
  noRounds: "Nenhuma rodada pronta para votar agora.",
  noRoundsTech: (n) => `${n} rodada(s) do arquivo de rodadas foram deixadas de fora por estarem incompletas ou apontando para arquivo fora das pastas permitidas.`,
  progress: (i, n) => `${i} de ${n}`,
  kind: { video: "vídeo", audio: "áudio", image: "imagem", media: "mídia" },
  best: "Esta é a melhor",
  comment: "Comentário (opcional)",
  commentPlaceholder: "Algo que vale registrar sobre esta rodada…",
  save: "Salvar e ir para a próxima",
  saving: "Salvando…",
  tryAgainSave: "Tentar salvar de novo",
  missingBest: "Falta escolher a melhor opção.",
  missingScores: (labels) => `Falta nota em: ${labels.join(", ")}.`,
  missingBestAndScores: "Falta escolher a melhor e dar nota a todas as opções.",
  saveFail: "Não deu para salvar agora. Tudo que você escolheu continua aqui na tela.",
  saveFailTech: (m) => `Motivo: ${m}`,
  saved: "Voto salvo.",
  yourChoice: (label) => `Sua escolha: ${label}`,
  originTitle: "De onde veio cada opção",
  originNone: "Sem origem registrada.",
  next: "Ir para a próxima rodada",
  allDone: "Tudo votado",
  allDoneNote: "Você já deu nota em todas as rodadas desta votação.",
  votedOn: (ts) => `votada em ${fmtTs(ts)}`,
  voteAgain: "votar de novo",
  voteAgainNote: "Pode votar de novo em qualquer rodada: vale o último voto.",
  originParts: { modelo: "modelo", executor: "executor", tarefa: "tarefa" },
  scoreGroup: (label) => `Nota de 0 a 10 — ${label}`,
  videoLabel: "Assistir ao vídeo desta opção",
  audioLabel: "Ouvir o áudio desta opção",
  imageAlt: (label) => `Imagem da opção ${label}`,
  captionTitle: "Fala certa (toque numa palavra para ouvir dali)",
  captionWeak: "sublinhado: a máquina não reconheceu a palavra no áudio",
  heard: "A máquina ouviu:",
  seeMore: (n) => `ver mais ${n}`,
  draftNote: "O que você já tocou fica salvo neste navegador se você sair daqui.",
};
/* english-ok-end */

const byId = (id) => document.getElementById(id);
const stage = byId("stage");
let data = null;          // last payload of GET /api/gui/votes
let current = null;       // the round on the screen right now
let bestLabel = null;     // label of the option chosen in the vote just saved
let bestRoundId = null;   // id of the round saved last, to walk to the next pending one
const drafts = new Map(); // round id -> {best, scores:{}, comment}
let csrf = null;
let announced = false;
let saving = false;

function draftKey(id) { return "oracfit.vote.draft." + id; }

function draftOf(id) {
  if (!drafts.has(id)) {
    let stored = null;
    try { stored = JSON.parse(localStorage.getItem(draftKey(id)) || "null"); } catch (_) { /* no storage */ }
    drafts.set(id, stored && typeof stored === "object"
      ? { best: stored.best || null, scores: stored.scores || {}, comment: stored.comment || "" }
      : { best: null, scores: {}, comment: "" });
  }
  return drafts.get(id);
}

function keepDraft() {
  if (!current) return;
  try { localStorage.setItem(draftKey(current.id), JSON.stringify(draftOf(current.id))); } catch (_) { /* best effort */ }
}

function dropDraft(id) {
  drafts.delete(id);
  try { localStorage.removeItem(draftKey(id)); } catch (_) { /* best effort */ }
}

function optionOf(id) {
  return (current ? current.options : []).find((o) => o.id === id) || null;
}

function roundIndex(round) {
  return data ? data.rounds.findIndex((r) => r.id === round.id) : -1;
}

/* ── rendering ──────────────────────────────────────────────────────────── */

function mediaHtml(opt) {
  const src = esc(opt.media_url);
  if (opt.kind === "video") {
    return `<video controls playsinline preload="metadata" src="${src}" aria-label="${esc(VT.videoLabel)}"></video>`;
  }
  if (opt.kind === "image") {
    return `<img src="${src}" alt="${esc(VT.imageAlt(opt.label))}" />`;
  }
  return `<audio controls preload="metadata" src="${src}" aria-label="${esc(VT.audioLabel)}"></audio>`;
}

/* the script under the media: the word being said lights up, so a wrong sound is easy to catch */
function captionHtml(opt) {
  const cap = opt.caption;
  if (!cap) return "";
  const weak = cap.words.some((w) => w.weak);
  return `<div class="vt-cap">
    <div class="vt-cap-title">${esc(VT.captionTitle)}</div>
    <p class="vt-cap-words">${cap.words.map((w) =>
      `<span class="vt-word${w.weak ? " is-weak" : ""}" data-t0="${w.t0}" data-t1="${w.t1}">${esc(w.w)}</span>`).join(" ")}</p>
    ${cap.heard ? `<p class="vt-cap-heard"><strong>${esc(VT.heard)}</strong> ${esc(cap.heard)}</p>` : ""}
    ${weak ? `<p class="vt-cap-heard">${esc(VT.captionWeak)}</p>` : ""}
  </div>`;
}

function followCaption(media) {
  const card = media.closest(".vt-option");
  const words = card ? [...card.querySelectorAll(".vt-word")] : [];
  if (!words.length) return;
  const tick = () => {
    if (!media.isConnected) return;
    const t = media.currentTime;
    words.forEach((el) => el.classList.toggle("is-now", !media.ended && t >= Number(el.dataset.t0) && t < Number(el.dataset.t1)));
    if (!media.paused && !media.ended) requestAnimationFrame(tick);
  };
  tick();
}

function originText(origem) {
  if (!origem) return VT.originNone;
  const parts = Object.entries(VT.originParts)
    .filter(([key]) => origem[key] != null && String(origem[key]) !== "")
    .map(([key, label]) => `${label}: ${esc(String(origem[key]))}`);
  return parts.length ? parts.join(" · ") : VT.originNone;
}

function optionHtml(opt) {
  const draft = draftOf(current.id);
  const scored = draft.scores[opt.id] != null;
  const isBest = draft.best === opt.id;
  const buttons = [];
  for (let n = 0; n <= 10; n++) {
    const on = scored && draft.scores[opt.id] === n;
    buttons.push(`<button type="button" class="vt-score" data-score="${n}" data-option="${esc(opt.id)}"
      aria-pressed="${on ? "true" : "false"}" aria-label="${n}">${n}</button>`);
  }
  return `<article class="vt-option${isBest ? " is-best" : ""}" data-option-card="${esc(opt.id)}">
    <div class="vt-option-head">
      <span class="vt-label">${esc(opt.label)}</span>
      ${isBest ? `<span class="vt-best-chip">${esc(VT.best)}</span>` : ""}
    </div>
    <div class="vt-media">${mediaHtml(opt)}</div>
    ${captionHtml(opt)}
    <button type="button" class="vt-best" data-best="${esc(opt.id)}" aria-pressed="${isBest ? "true" : "false"}">${esc(VT.best)}</button>
    <div class="vt-scores" role="group" aria-label="${esc(VT.scoreGroup(opt.label))}">${buttons.join("")}</div>
  </article>`;
}

function missingState() {
  const draft = draftOf(current.id);
  const noScores = current.options.filter((o) => draft.scores[o.id] == null).map((o) => o.label);
  if (!draft.best && noScores.length) {
    return { ready: false, text: noScores.length === current.options.length
      ? VT.missingBestAndScores : `${VT.missingBest} ${VT.missingScores(noScores)}` };
  }
  if (!draft.best) return { ready: false, text: VT.missingBest };
  if (noScores.length) return { ready: false, text: VT.missingScores(noScores) };
  return { ready: true, text: "" };
}

function updateSaveBar(mode, err) {
  const bar = byId("vt-savebar");
  if (!bar) return;
  const hint = byId("vt-hint");
  const btn = byId("vt-save");
  if (mode === "saving") {
    hint.className = "vt-hint";
    hint.textContent = VT.saving;
    btn.textContent = VT.saving;
    btn.disabled = true;
    return;
  }
  if (mode === "error") {
    hint.className = "vt-hint is-error";
    hint.textContent = VT.saveFail;
    btn.textContent = VT.tryAgainSave;
    btn.disabled = false;
    const detail = byId("vt-save-detail");
    if (detail) detail.textContent = VT.saveFailTech((err && err.message) || err);
    return;
  }
  const missing = missingState();
  hint.className = "vt-hint";
  hint.textContent = missing.ready ? VT.draftNote : missing.text;
  btn.textContent = VT.save;
  btn.disabled = !missing.ready;
}

function renderRound(round) {
  current = round;
  const index = roundIndex(round);
  const total = data ? data.rounds.length : 1;
  const twoUp = round.options.length === 2 ? " vt-options-two" : "";
  stage.innerHTML = `
    <div class="vt-progress"><strong>${esc(VT.progress(index + 1, total))}</strong>
      <span class="vt-kind">${esc(VT.kind[round.kind] || VT.kind.media)}</span></div>
    <h3 class="vt-question">${esc(round.question)}</h3>
    <div class="vt-options${twoUp}">${round.options.map(optionHtml).join("")}</div>
    <details class="vt-comment">
      <summary>${esc(VT.comment)}</summary>
      <textarea id="vt-comment" maxlength="1000"
        placeholder="${esc(VT.commentPlaceholder)}">${esc(draftOf(round.id).comment || "")}</textarea>
    </details>
    <div class="vt-savebar" id="vt-savebar">
      <p class="vt-hint" id="vt-hint"></p>
      <button type="button" class="vt-btn primary" id="vt-save">${esc(VT.save)}</button>
      <details class="vt-details" id="vt-save-wrap"><summary style="display:none"></summary>
        <div id="vt-save-detail"></div></details>
    </div>
    ${round.voted ? "" : `<div style="margin-top:var(--space-3); text-align:right">${letGoButton([`vote:${round.id}`], round.question)}</div>`}`;
  updateSaveBar();
}

function renderSaved(round) {
  current = null;
  const originRows = round.options.map((o) =>
    `<div class="vt-origin-item"><span>${esc(o.label)}</span>
      <span class="vt-origin-meta">${originText(o.origem)}</span></div>`).join("");
  stage.innerHTML = `
    <div class="plain-box action-lead calm" style="display:block">
      <p style="margin:0 0 var(--space-2); font-size:15px; font-weight:600">${esc(VT.saved)}</p>
      <p style="margin:0; font-size:14px">${esc(round.question)}</p>
      ${bestLabel ? `<p style="margin:var(--space-2) 0 0; font-size:14px">${esc(VT.yourChoice(bestLabel))}</p>` : ""}
    </div>
    <section class="panel">
      <h4 style="margin:0 0 var(--space-2); font-size:14px">${esc(VT.originTitle)}</h4>
      <div class="vt-origin-list">${originRows}</div>
    </section>
    <button type="button" class="vt-btn primary" id="vt-next">${esc(VT.next)}</button>`;
  byId("vt-next").addEventListener("click", advance);
}

function renderAllDone() {
  current = null;
  const voted = data ? data.rounds.filter((r) => r.voted) : [];
  const draw = (n) => {
    const host = byId("vt-done-list");
    host.innerHTML = voted.slice(0, n).map((r) => {
      const origins = r.options.map((o) =>
        `<div class="vt-origin-item"><span>${esc(o.label)}</span>
          <span class="vt-origin-meta">${originText(o.origem)}</span></div>`).join("");
      return `<div class="vt-done-item">
        <div class="vt-done-question">${esc(r.question)}</div>
        <div class="vt-done-meta">${esc(VT.votedOn(r.last_vote))}</div>
        <details class="vt-details"><summary>${esc(VT.originTitle)}</summary>${origins}</details>
        <div class="vt-done-foot">
          <button type="button" class="vt-btn" data-again="${esc(r.id)}">${esc(VT.voteAgain)}</button>
        </div>
      </div>`;
    }).join("");
    const more = byId("vt-done-more");
    if (voted.length > n) {
      more.hidden = false;
      more.textContent = VT.seeMore(voted.length - n);
    } else {
      more.hidden = true;
    }
  };
  stage.innerHTML = `
    <div class="plain-box action-lead calm" style="display:block">
      <p style="margin:0 0 var(--space-2); font-size:15px; font-weight:600">${esc(VT.allDone)}</p>
      <p style="margin:0; font-size:14px">${esc(VT.allDoneNote)}</p>
    </div>
    <div class="vt-done-list" id="vt-done-list"></div>
    <button type="button" class="vt-btn" id="vt-done-more" hidden></button>
    <p class="vt-done-meta" style="margin-top:var(--space-3)">${esc(VT.voteAgainNote)}</p>`;
  draw(5);
  byId("vt-done-more").addEventListener("click", () => draw(voted.length));
}

function renderNotConfigured() {
  stage.innerHTML = `
    <div class="plain-box">
      <p style="margin:0 0 var(--space-2); font-size:15px; font-weight:600">${esc(VT.notConfigured)}</p>
      <p style="margin:0">${esc(VT.notConfiguredHow)}</p>
    </div>
    <details class="vt-details"><summary>${esc(VT.techSummary)}</summary>
      ${esc(VT.notConfiguredTech)}</details>`;
}

function renderEmpty() {
  const tech = data && data.skipped ? VT.noRoundsTech(data.skipped) : "";
  stage.innerHTML = `
    <div class="plain-box">
      <p style="margin:0; font-size:15px; font-weight:600">${esc(VT.noRounds)}</p>
    </div>
    ${tech ? `<details class="vt-details"><summary>${esc(VT.techSummary)}</summary>${esc(tech)}</details>` : ""}`;
}

function showErrorState() {
  stage.innerHTML = `
    <div class="alert-banner">${esc(VT.loadFail)}</div>
    <button type="button" class="vt-btn" id="vt-retry">${esc(VT.retry)}</button>`;
  byId("vt-retry").addEventListener("click", load);
}

/* ── actions ────────────────────────────────────────────────────────────── */

function openRound(round, fresh) {
  if (fresh) dropDraft(round.id);
  draftOf(round.id);
  renderRound(round);
}

const isOpen = (r) => !r.voted && !r.archived;

function openFirstPending() {
  const round = (data ? data.rounds : []).find(isOpen);
  if (round) { openRound(round, false); return; }
  renderAllDone();
}

function advance() {
  if (!data || !bestRoundId) { openFirstPending(); return; }
  const after = data.rounds.findIndex((r) => r.id === bestRoundId);
  const next = data.rounds.slice(after + 1).find(isOpen)
    || data.rounds.find(isOpen);
  if (next) { openRound(next, false); return; }
  renderAllDone();
}

function applyScore(optionId, value) {
  const draft = draftOf(current.id);
  if (draft.scores[optionId] === value) return; // same note again: nothing changes
  draft.scores[optionId] = value;
  keepDraft();
  const group = stage.querySelector(`[data-option-card="${CSS.escape(optionId)}"]`);
  if (group) {
    group.querySelectorAll(".vt-score").forEach((b) => {
      b.setAttribute("aria-pressed", Number(b.dataset.score) === value ? "true" : "false");
    });
  }
  updateSaveBar();
}

function applyBest(optionId) {
  const draft = draftOf(current.id);
  if (draft.best === optionId) return;
  draft.best = optionId;
  keepDraft();
  stage.querySelectorAll(".vt-option").forEach((card) => {
    const id = card.getAttribute("data-option-card");
    const on = id === optionId;
    card.classList.toggle("is-best", on);
    const best = card.querySelector(".vt-best");
    if (best) best.setAttribute("aria-pressed", on ? "true" : "false");
    const chip = card.querySelector(".vt-best-chip");
    const head = card.querySelector(".vt-option-head");
    if (on && !chip && head) {
      head.insertAdjacentHTML("beforeend", `<span class="vt-best-chip">${esc(VT.best)}</span>`);
    } else if (!on && chip) {
      chip.remove();
    }
  });
  updateSaveBar();
}

async function saveVote() {
  if (saving || !current) return; // a second tap while the first is running is ignored
  const missing = missingState();
  if (!missing.ready) { updateSaveBar(); return; }
  const draft = draftOf(current.id);
  const chosen = optionOf(draft.best);
  bestLabel = chosen ? chosen.label : null;
  bestRoundId = current.id;
  saving = true;
  updateSaveBar("saving");
  try {
    if (!csrf) csrf = await getJSON("/api/gui/csrf");
    const res = await fetch("/api/gui/votes", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf.token },
      body: JSON.stringify({
        round: current.id, choice: draft.best,
        scores: draft.scores, comment: draft.comment || "",
      }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok || !body.ok) throw new Error(body.error || `HTTP ${res.status}`);
    const savedRound = body.round || current;
    savedRound.voted = true;
    savedRound.last_vote = body.ts || savedRound.last_vote;
    if (data) {
      const at = data.rounds.findIndex((r) => r.id === savedRound.id);
      if (at >= 0) data.rounds[at] = savedRound;
    }
    dropDraft(savedRound.id);
    renderSaved(savedRound);
    announced = true;
    panelChanged();  // the other pages count what waits
  } catch (err) {
    updateSaveBar("error", err); // everything stays on the screen; the button offers a retry
  } finally {
    saving = false;
  }
}

async function load() {
  stage.innerHTML = `<div class="empty-note">${esc(VT.loading)}</div>`;
  const guard = setTimeout(() => {
    if (stage.querySelector(".empty-note")) showErrorState();
  }, 6000); // the loading note may never sit on the screen for more than 6s
  try {
    data = await getJSON("/api/gui/votes");
    if (!data || data.ok === false) throw new Error(data && data.error ? data.error : "bad payload");
    if (!data.configured) { renderNotConfigured(); return; }
    if (!data.rounds.length) { renderEmpty(); return; }
    openFirstPending();
  } catch (err) {
    showErrorState();
  } finally {
    clearTimeout(guard);
  }
}

/* ── events ─────────────────────────────────────────────────────────────── */

stage.addEventListener("click", (ev) => {
  const word = ev.target.closest(".vt-word");
  if (word) {
    const media = word.closest(".vt-option").querySelector("video, audio");
    if (media) { media.currentTime = Number(word.dataset.t0) + 0.01; media.play().catch(() => {}); }
    return;
  }
  const score = ev.target.closest(".vt-score");
  if (score && current) { applyScore(score.dataset.option, Number(score.dataset.score)); return; }
  const best = ev.target.closest(".vt-best");
  if (best && current) { applyBest(best.dataset.best); return; }
  if (ev.target.closest("#vt-save")) { saveVote(); return; }
  const again = ev.target.closest("[data-again]");
  if (again && data) {
    const round = data.rounds.find((r) => r.id === again.dataset.again);
    if (round) openRound(round, true);
  }
});

stage.addEventListener("input", (ev) => {
  if (ev.target.id === "vt-comment" && current) {
    draftOf(current.id).comment = ev.target.value.slice(0, 1000);
    keepDraft();
  }
});

// one media playing at a time: starting one pauses the others
stage.addEventListener("play", (ev) => {
  const target = ev.target;
  if (!(target instanceof HTMLMediaElement)) return;
  stage.querySelectorAll("video, audio").forEach((m) => { if (m !== target) m.pause(); });
  followCaption(target);
}, true);

// The round on screen was let go or brought back, here or on another page.
document.addEventListener("panel:changed", async () => {
  if (announced) { announced = false; return; }
  if (saving) return;
  const showing = current && current.id;
  let next;
  try { next = await getJSON("/api/gui/votes"); } catch (_) { return; }
  if (!next || next.ok === false || !next.configured) return;
  data = next;
  const round = showing && data.rounds.find((r) => r.id === showing);
  if (!showing || !round || !isOpen(round)) openFirstPending();
});

load();

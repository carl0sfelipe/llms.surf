"use strict";
/* Record sounds the AI voice says badly. GET /api/gui/sounds, POST the raw audio to
 * /api/gui/sounds?id=. A take is only sent after the owner hears it and accepts it. */

/* english-ok-begin: every text the owner reads on this screen is pt-BR on purpose */
const RT = {
  notConfigured: "Nenhum som para gravar agora.",
  loadFail: "Não consegui carregar a lista de sons.",
  retry: "Tentar de novo",
  progress: (done, all) => `${done} de ${all} gravados`,
  used: "Onde entra: ",
  example: "▶ Como a IA fala hoje",
  mine: "▶ Ouvir a minha gravação",
  record: "Gravar",
  again: "Gravar de novo",
  stop: (s) => `Parar · ${s.toFixed(1)}s`,
  listen: "▶ Ouvir",
  keep: "Ficou boa",
  saving: "Salvando…",
  savedNext: "Salvo. Vamos para o próximo.",
  savedAll: "Salvo. Você gravou todos os sons!",
  micFail: "O navegador não liberou o microfone. Toque no cadeado ao lado do endereço, permita o microfone e tente de novo.",
  noMic: "Este navegador não grava áudio. Abra o painel no Chrome ou no Safari, pelo endereço com https.",
  silent: "Não ouvi nada nessa gravação. Chegue mais perto e tente de novo.",
  saveFail: "Não deu para salvar. A gravação continua aqui, toque em “Ficou boa” de novo.",
  warn: {
    clipped: "Salvo, mas estourou o volume. Se puder, grave de novo um pouco mais longe.",
    quiet: "Salvo, mas ficou bem baixo. Se puder, grave de novo mais perto.",
    noisy: "Salvo, mas tem barulho de fundo. Se puder, grave de novo num lugar mais quieto.",
  },
  done: "gravado",
  todo: "falta",
};
/* english-ok-end */

const MAX_MS = 15000;
const $ = (id) => document.getElementById(id);
const player = new Audio();
let sounds = [];
let current = null;
let take = null;      // {blob, url} waiting for the owner's yes
let live = null;      // {rec, stream, ctx, startedAt, peak}
let note = null;      // {text, bad}
let busy = false;
let csrf = null;

function play(url) {
  player.src = url;
  player.play().catch(() => {});
}

function dropTake() {
  if (take) URL.revokeObjectURL(take.url);
  take = null;
}

function draw() {
  const s = current;
  const done = sounds.filter((x) => x.ready_url).length;
  $("stage").innerHTML = `<div class="rc-card">
    <div class="rc-top">${esc(RT.progress(done, sounds.length))}</div>
    <div class="rc-say">${esc(s.say)}</div>
    ${s.hint ? `<p class="rc-hint">${esc(s.hint)}</p>` : ""}
    ${s.used_in ? `<p class="rc-used">${esc(RT.used + s.used_in)}</p>` : ""}
    ${live ? `<div class="rc-meter"><i id="rc-level"></i></div>` : ""}
    ${take
      ? `<div class="rc-pair"><button class="rc-btn" data-act="listen">${esc(RT.listen)}</button>
          <button class="rc-btn" data-act="record">${esc(RT.again)}</button></div>
         <button class="rc-btn main" data-act="keep" ${busy ? "disabled" : ""}>${esc(busy ? RT.saving : RT.keep)}</button>`
      : `<button class="rc-btn main${live ? " is-live" : ""}" data-act="${live ? "stop" : "record"}" id="rc-main">${
          esc(live ? RT.stop(0) : s.ready_url ? RT.again : RT.record)}</button>`}
    ${note ? `<p class="rc-note${note.bad ? " is-bad" : ""}">${esc(note.text)}</p>` : ""}
    ${!live && !take && s.example_url ? `<button class="rc-btn" data-act="example">${esc(RT.example)}</button>` : ""}
    ${!live && !take && s.ready_url ? `<button class="rc-btn" data-act="mine">${esc(RT.mine)}</button>` : ""}
  </div>`;
  $("list").innerHTML = sounds.map((x) =>
    `<button type="button" class="rc-row${x.ready_url ? " is-done" : ""}" data-id="${esc(x.id)}" aria-current="${x === s}">
      <span>${esc(x.say)}</span><small>${esc(x.ready_url ? RT.done : RT.todo)}</small></button>`).join("");
}

function meter() {
  if (!live) return;
  const buf = new Float32Array(live.probe.fftSize);
  live.probe.getFloatTimeDomainData(buf);
  let top = 0;
  for (const v of buf) top = Math.max(top, Math.abs(v));
  live.peak = Math.max(live.peak, top);
  const ms = performance.now() - live.startedAt;
  if ($("rc-level")) $("rc-level").style.width = `${Math.min(100, top * 130)}%`;
  if ($("rc-main")) $("rc-main").textContent = RT.stop(ms / 1000);
  if (ms > MAX_MS) { stopTake(); return; }
  requestAnimationFrame(meter);
}

async function startTake() {
  if (busy || live) return;
  if (!navigator.mediaDevices || !window.MediaRecorder) { note = { text: RT.noMic, bad: true }; draw(); return; }
  busy = true;
  player.pause();
  dropTake();
  let stream;
  try {
    // the phone's own noise filters are made for speech and eat engine and laugh sounds
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false, channelCount: 1 },
    });
  } catch (_) {
    busy = false; note = { text: RT.micFail, bad: true }; draw(); return;
  }
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  const probe = ctx.createAnalyser();
  ctx.createMediaStreamSource(stream).connect(probe);
  const type = ["audio/webm;codecs=opus", "audio/mp4", "audio/ogg"].find((t) => MediaRecorder.isTypeSupported(t));
  const rec = new MediaRecorder(stream, { ...(type ? { mimeType: type } : {}), audioBitsPerSecond: 192000 });
  const chunks = [];
  rec.ondataavailable = (ev) => { if (ev.data.size) chunks.push(ev.data); };
  const mine = { rec, probe, startedAt: performance.now(), peak: 0 };
  rec.onstop = () => {
    stream.getTracks().forEach((t) => t.stop());
    ctx.close();
    live = null;
    const blob = new Blob(chunks, { type: rec.mimeType });
    if (!blob.size || mine.peak < 0.01) note = { text: RT.silent, bad: true };
    else { take = { blob, url: URL.createObjectURL(blob) }; note = null; play(take.url); }
    draw();
  };
  live = mine;
  note = null;
  busy = false;
  rec.start();
  draw();
  meter();
}

function stopTake() {
  if (live && live.rec.state !== "inactive") live.rec.stop();
}

async function keepTake() {
  if (busy || !take) return;
  busy = true; note = null; draw();
  try {
    if (!csrf) csrf = await getJSON("/api/gui/csrf");
    const res = await fetch(`/api/gui/sounds?id=${encodeURIComponent(current.id)}`, {
      method: "POST", headers: { "Content-Type": take.blob.type || "audio/webm", "X-CSRF-Token": csrf.token }, body: take.blob,
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok || !body.ok) throw new Error(body.error || `HTTP ${res.status}`);
    sounds[sounds.indexOf(current)] = body.sound;
    current = body.sound;
    player.pause();
    dropTake();
    const warn = body.warnings.map((w) => RT.warn[w]).find(Boolean);
    const next = sounds.find((x) => !x.ready_url);
    if (warn) note = { text: warn, bad: true }; // stay here: the owner may want another take
    else { note = { text: next ? RT.savedNext : RT.savedAll }; if (next) current = next; }
  } catch (_) {
    note = { text: RT.saveFail, bad: true };
  } finally {
    busy = false; draw();
  }
}

$("stage").addEventListener("click", (ev) => {
  const btn = ev.target.closest("[data-act]");
  if (!btn) return;
  const act = btn.dataset.act;
  if (act === "record") startTake();
  else if (act === "stop") stopTake();
  else if (act === "keep") keepTake();
  else if (act === "listen") play(take.url);
  else if (act === "example") play(current.example_url);
  else if (act === "mine") play(current.ready_url);
  else if (act === "reload") load();
});
$("list").addEventListener("click", (ev) => {
  const row = ev.target.closest("[data-id]");
  if (!row || live || busy) return;
  dropTake(); note = null; player.pause();
  current = sounds.find((x) => x.id === row.dataset.id);
  draw();
  window.scrollTo({ top: 0, behavior: "smooth" });
});

async function load() {
  try {
    const d = await getJSON("/api/gui/sounds");
    sounds = d.sounds || [];
    if (!sounds.length) { $("stage").innerHTML = `<div class="plain-box">${esc(RT.notConfigured)}</div>`; return; }
    current = sounds.find((x) => !x.ready_url) || sounds[0];
    draw();
  } catch (_) {
    $("stage").innerHTML = `<div class="alert-banner">${esc(RT.loadFail)}</div>
      <button class="rc-btn" data-act="reload">${esc(RT.retry)}</button>`;
  }
}
load();

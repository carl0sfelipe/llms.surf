/* task-list.js — how a dispatch looks in a list, the same on every page. Depends on gui.js.
 *   DispatchList.card(item, opts)     one dispatch: state, what it does now, its card, its actions
 *   DispatchList.act(id, action, …)   retry / start / discard / message, then every page reads again */
"use strict";

window.DispatchList = (() => {
  const LABEL = { running: "rodando", queued: "na fila", ready: "guardada", failed: "falhou", done: "terminou" };
  const ICON = { thinking: "💭", call: "🔧", text: "💬", error: "⚠", step: "•", request: "→" };

  const modelOf = (it) => String(it.model || "").split("/").pop() || it.executor || it.agent || "";

  function when(it) {
    if (it.state === "running") {
      const t = Date.parse(it.started_at || it.created_at || "");
      const last = fmtAgo(it.last_sign_at || it.updated_at).replace("atualizado", "último sinal");
      return joinMeta(isNaN(t) ? "" : `há ${fmtDur((Date.now() - t) / 1000)}`, last);
    }
    if (it.state === "ready") return "só roda quando você mandar";
    return it.updated_at ? fmtTs(it.updated_at) : "";
  }

  // The last thing the agent thought, said or called, on two lines at most.
  function nowLines(it) {
    const now = it.now || it;
    const rows = [];
    const thought = now.last_thought && !now.last_thought.count_only ? now.last_thought : now.last_text;
    if (thought && thought.text) rows.push(`<span class="dp-line">${ICON[thought.kind] || "💭"} ${esc(String(thought.text).trim().slice(0, 160))}</span>`);
    if (now.last_call) rows.push(`<span class="dp-line mono">🔧 ${esc([now.last_call.tool, now.last_call.text].filter(Boolean).join(" ").slice(0, 120))}</span>`);
    return rows.join("");
  }

  function doneLine(it) {
    const now = it.now || {};
    const plan = now.plan || [];
    const steps = plan.filter((p) => p.status === "done").length;
    return joinMeta(plan.length ? `${steps} de ${plan.length} passos feitos` : "",
      now.calls_done ? pluralPt(now.calls_done, "chamada", "chamadas") : "",
      now.files && now.files.length ? pluralPt(now.files.length, "arquivo mexido", "arquivos mexidos") : "");
  }

  function card(it, opts = {}) {
    const state = it.state === "running" && it.stale ? "stale" : it.state;
    const label = state === "stale" ? "sem sinal" : LABEL[it.state] || it.state;
    const project = ProjectPick.of(it);
    const who = joinMeta(ProjectPick.value ? "" : (project || {}).title, modelOf(it), it.machine);
    const cardRef = it.card ? `<a class="dp-card" href="board.html?id=${encodeURIComponent(it.card.board)}&card=${encodeURIComponent(it.card.id)}">Cartão ${esc(it.card.num || it.card.title)}</a>` : "";
    const buttons = [];
    if (opts.actions !== false) {
      if (it.state === "ready") buttons.push(`<button type="button" class="btn primary" data-dp-act="start" data-id="${esc(it.id)}">Começar agora</button>`);
      if (it.state === "failed" && it.source === "agy-ponte") buttons.push(`<button type="button" class="btn" data-dp-act="retry" data-id="${esc(it.id)}">Tentar de novo</button>`);
      if (it.state !== "running" && it.state !== "done" && !it.archived) buttons.push(letGoButton([`dispatch:${it.id}`], it.title));
      if (it.archived) buttons.push(`<button type="button" class="btn" data-dp-back="${esc(it.id)}">Trazer de volta</button>`);
    }
    const fail = it.state === "failed" && it.summary ? `<span class="dp-line">${esc(String(it.summary).trim().split("\n")[0].slice(0, 160))}</span>` : "";
    return `<article class="dp-item dp-${esc(state)}">
      <a class="dp-main" href="task.html?id=${encodeURIComponent(it.id)}">
        <span class="dp-top"><span class="dp-state">${esc(label)}</span><span>${esc(when(it))}</span></span>
        <span class="dp-name">${esc(it.title || it.id)}</span>
        ${who ? `<span class="dp-who">${esc(who)}</span>` : ""}
        ${it.state === "running" ? nowLines(it) + (doneLine(it) ? `<span class="dp-done">${esc(doneLine(it))}</span>` : "") : fail}
      </a>${cardRef || buttons.length ? `<div class="dp-foot">${cardRef}${buttons.join("")}</div>` : ""}</article>`;
  }

  const DONE = {
    start: "Começando: entrou na fila e roda em até um minuto.", retry: "Vai rodar de novo na próxima volta da fila (até um minuto).",
    discard: "Descartada. Não foi apagada.", message: "Mensagem enviada como nova tarefa.",
  };
  async function act(id, action, extra = {}) {
    const out = await postPanel("/api/gui/delegations/action", { id, action, ...extra });
    panelToast(DONE[action] + (out.pushed === false ? " O envio fica para a próxima volta da fila." : ""));
    return out;
  }

  document.addEventListener("click", async (ev) => {
    const b = ev.target.closest("[data-dp-act],[data-dp-back]");
    if (!b) return;
    b.disabled = true;
    try {
      if (b.dataset.dpBack) await bringBack([`dispatch:${b.dataset.dpBack}`]);
      else await act(b.dataset.id, b.dataset.dpAct);
    } catch (err) {
      panelToast(/actions are off/.test(err.message) ? "Este painel está só para leitura. Para agir daqui, ligue ORACFIT_AGY_ACTIONS=1 no serviço." : `Não deu: ${err.message || err}`);
      b.disabled = false;
    }
  });

  return { card, act, LABEL, ICON, modelOf, doneLine };
})();

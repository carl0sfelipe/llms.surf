/* task-tools.js — ações do dono e fluxo ao vivo de uma tarefa do Antigravity.
 * Usado pela tela da tarefa (task.html) e pela folha de detalhes da home.
 *   TaskTools.mount(container, item, onChanged)  acrescenta os blocos "Ao vivo" e "Ações"
 *   TaskTools.unmount()                           para o polling
 * Depende de gui.js (getJSON, esc, fmtTs).
 */
"use strict";

window.TaskTools = (() => {
  const POLL_MS = 2500;
  const KIND = {
    thinking: { icon: "💭", label: "pensando" },
    tool: { icon: "🔧", label: "ferramenta" },
    command: { icon: "›_", label: "comando" },
    file: { icon: "📄", label: "arquivo" },
    text: { icon: "💬", label: "texto" },
    error: { icon: "⚠", label: "erro" },
    result: { icon: "↳", label: "resultado" },
    plan: { icon: "☰", label: "plano" },
    start: { icon: "▶", label: "início" },
    end: { icon: "■", label: "fim" },
  };
  let timer = null;
  let offset = 0;
  let current = null;
  let csrf = null;

  function injectStyle() {
    if (document.getElementById("task-tools-style")) return;
    const st = document.createElement("style");
    st.id = "task-tools-style";
    st.textContent = `
      .tt-feed { max-height: 55vh; overflow-y: auto; display: flex; flex-direction: column; gap: 4px;
                 border: 1px solid var(--border-default); border-radius: 8px; padding: 8px; }
      .tt-ev { display: flex; gap: 8px; align-items: baseline; font-size: 13px; line-height: 1.4;
               word-break: break-word; }
      .tt-ev .tt-ts { font-family: var(--font-mono); font-size: 13px; color: var(--fg-secondary);
                      flex: none; min-width: 42px; }
      .tt-ev .tt-ic { flex: none; width: 18px; text-align: center; }
      .tt-ev.thinking { background: var(--bg-surface-hover); border-left: 3px solid var(--data-alert-warning);
                        padding: 6px 8px; border-radius: 4px; font-style: italic; color: var(--fg-primary); }
      .tt-ev.tool, .tt-ev.command, .tt-ev.file { font-family: var(--font-mono); font-size: 13px;
                        color: var(--fg-secondary); white-space: pre-wrap; }
      .tt-ev.error { color: var(--data-alert-critical); }
      .tt-ev.result { font-family: var(--font-mono); font-size: 13px; color: var(--fg-secondary);
                      white-space: pre-wrap; max-height: 7em; overflow: hidden; padding-left: 26px; }
      .tt-ev.plan { white-space: pre-wrap; font-size: 13px; color: var(--fg-secondary); }
      .tt-ev.start, .tt-ev.end { font-size: 13px; color: var(--fg-secondary); }
      .tt-live-dot { display: inline-block; width: 8px; height: 8px; border-radius: 50%;
                     background: var(--data-success); margin-right: 6px; animation: tt-pulse 1.2s infinite; }
      @keyframes tt-pulse { 50% { opacity: .3; } }
      .tt-actions { display: flex; flex-wrap: wrap; gap: 8px; }
      .tt-actions button, .tt-msg button { font: inherit; padding: 10px 14px; border-radius: 8px; cursor: pointer;
                     border: 1px solid var(--border-default); background: transparent; color: var(--fg-primary);
                     min-height: 44px; }
      .tt-actions button.danger { border-color: var(--data-alert-critical); color: var(--data-alert-critical); }
      .tt-msg { display: flex; flex-direction: column; gap: 8px; margin-top: 10px; }
      .tt-msg textarea { font: inherit; min-height: 90px; padding: 10px; border-radius: 8px; width: 100%;
                     box-sizing: border-box; border: 1px solid var(--border-default);
                     background: var(--bg-default); color: var(--fg-primary); }
      .tt-note { font-size: 13px; color: var(--fg-secondary); margin-top: 6px; }
      .tt-result { font-size: 13px; margin-top: 8px; }
      .tt-details > summary { min-height: 44px; display: flex; align-items: center; cursor: pointer;
                     font-size: 13px; color: var(--data-secondary); }
      .tt-retry { font: inherit; font-size: 14px; min-height: 44px; padding: 8px 14px; margin-top: 8px;
                     border-radius: 8px; cursor: pointer; border: 1px solid var(--data-secondary);
                     background: transparent; color: var(--data-secondary); }`;
    document.head.appendChild(st);
  }

  function shortTs(ts) {
    if (!ts) return "";
    const d = new Date(ts);
    if (isNaN(d)) return "";
    return d.toLocaleTimeString("pt-BR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }

  function evHtml(ev) {
    const k = KIND[ev.kind] || KIND.text;
    return `<div class="tt-ev ${esc(ev.kind)}" title="${esc(k.label)}">` +
      `<span class="tt-ts">${esc(shortTs(ev.ts))}</span><span class="tt-ic">${k.icon}</span>` +
      `<span>${esc(ev.text)}</span></div>`;
  }

  async function poll(feed, status) {
    if (!current) return;
    const id = current.id;
    let d;
    try {
      d = await getJSON("/api/gui/live?id=" + encodeURIComponent(id) + "&offset=" + offset);
    } catch (err) {
      status.textContent = "Não deu para ler o fluxo ao vivo agora.";
      feed.innerHTML = '<div class="empty-note">Não deu para ler o fluxo ao vivo agora.</div>' +
        '<button type="button" class="tt-retry" data-tt="retry">Tentar de novo</button>';
      return;
    }
    if (!current || current.id !== id) return;
    if (!d.present) {
      feed.innerHTML = '<div class="empty-note">Sem registro ao vivo para esta tarefa ainda.</div>';
    } else if (d.events.length) {
      const nearBottom = feed.scrollHeight - feed.scrollTop - feed.clientHeight < 80;
      if (offset === 0) feed.innerHTML = "";
      feed.insertAdjacentHTML("beforeend", d.events.map(evHtml).join(""));
      if (nearBottom || offset === 0) feed.scrollTop = feed.scrollHeight;
    } else if (offset === 0) {
      feed.innerHTML = '<div class="empty-note">Nenhum evento ainda.</div>';
    }
    offset = d.offset || 0;
    const live = d.state === "running" || d.state === "queued";
    status.innerHTML = live ? '<span class="tt-live-dot"></span>ao vivo' : "registro salvo (tarefa encerrada)";
    if (!live && timer) {
      clearInterval(timer);
      timer = null;
    }
  }

  async function token() {
    if (!csrf) csrf = await getJSON("/api/gui/csrf");
    return csrf;
  }

  async function act(action, extra, resultEl, onChanged) {
    const t = await token();
    resultEl.textContent = "Enviando…";
    const res = await fetch("/api/gui/delegations/action", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": t.token },
      body: JSON.stringify({ id: current.id, action, ...extra }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      resultEl.textContent = "Não deu: " + (data.error || res.status);
      return;
    }
    const msg = {
      discard: "Descartada. O arquivo foi para descartadas/ no repositório da fila.",
      retry: "Vai rodar de novo na próxima volta da fila (até 1 minuto).",
      message: "Mensagem enviada como nova tarefa: " + (data.new_task || ""),
    }[action];
    resultEl.textContent = msg + (data.pushed === false ? " (o envio ao GitHub fica para a próxima volta da fila)" : "");
    if (onChanged) onChanged(data);
  }

  async function mount(container, item, onChanged) {
    unmount();
    if (!item || !String(item.id || "").startsWith("agy:")) return;
    injectStyle();
    current = item;
    offset = 0;

    const live = document.createElement("div");
    live.className = "mc-sheet-block";
    live.innerHTML = `<h4>Ao vivo <span class="tt-note" data-tt="status"></span></h4>` +
      `<div class="tt-feed" data-tt="feed"><div class="empty-note">Carregando…</div></div>`;
    container.appendChild(live);
    const feed = live.querySelector('[data-tt="feed"]');
    const status = live.querySelector('[data-tt="status"]');
    feed.addEventListener("click", (ev) => {
      if (ev.target.closest('[data-tt="retry"]')) poll(feed, status);
    });
    poll(feed, status);
    if (item.state === "running" || item.state === "queued") {
      timer = setInterval(() => poll(feed, status), POLL_MS);
    }

    const box = document.createElement("div");
    box.className = "mc-sheet-block";
    box.innerHTML = "<h4>Ações</h4><div data-tt=\"body\"><div class=\"empty-note\">…</div></div>";
    container.appendChild(box);
    const body = box.querySelector('[data-tt="body"]');
    let t;
    try { t = await token(); } catch (err) { body.textContent = "Ações indisponíveis: " + (err.message || err); return; }
    if (!current || current.id !== item.id) return;
    if (!t.actions_enabled) {
      body.innerHTML = '<div class="tt-note">Ações desligadas neste painel: dá para ler, mas não agir daqui.</div>' +
        '<details class="tt-details"><summary>Como ligar as ações</summary>' +
        '<div class="tt-note">Suba o painel com a opção de ações ligada (ORACFIT_AGY_ACTIONS=1 no serviço).</div></details>';
      return;
    }
    const canDiscard = item.state !== "running";
    body.innerHTML = `
      <div class="tt-actions">
        ${item.state === "failed" ? '<button type="button" data-a="retry">Tentar de novo</button>' : ""}
        <button type="button" data-a="msg">Mandar mensagem</button>
        ${canDiscard ? '<button type="button" class="danger" data-a="discard">Descartar</button>' : ""}
      </div>
      <form class="tt-msg" data-tt="msg" hidden>
        <textarea name="text" placeholder="O que o agente deve fazer agora? Ele lê o pedido e a resposta anterior antes." required></textarea>
        <button type="submit">Enviar para a mesma fila</button>
      </form>
      <div class="tt-result" data-tt="result" aria-live="polite"></div>
      ${canDiscard ? "" : '<div class="tt-note">Descartar fica disponível quando a tarefa terminar.</div>'}`;
    const result = body.querySelector('[data-tt="result"]');
    const form = body.querySelector('[data-tt="msg"]');
    body.addEventListener("click", (ev) => {
      const b = ev.target.closest("button[data-a]");
      if (!b) return;
      if (b.dataset.a === "discard") {
        if (confirm("Descartar esta tarefa? O arquivo vai para descartadas/ (não é apagado).")) {
          act("discard", { confirm: true }, result, onChanged);
        }
      } else if (b.dataset.a === "retry") {
        act("retry", {}, result, onChanged);
      } else if (b.dataset.a === "msg") {
        form.hidden = !form.hidden;
        if (!form.hidden) form.querySelector("textarea").focus();
      }
    });
    form.addEventListener("submit", (ev) => {
      ev.preventDefault();
      const text = form.querySelector("textarea").value.trim();
      if (text) act("message", { text }, result, onChanged);
    });
  }

  function unmount() {
    if (timer) clearInterval(timer);
    timer = null;
    current = null;
    offset = 0;
  }

  return { mount, unmount };
})();

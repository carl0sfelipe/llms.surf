/* cockpit.js — velocímetros do Pacing Governor (funções puras que devolvem SVG/HTML).
 * Escala: PI de 0 a 1.8 em 180°, da esquerda para a direita; PI 0.9 fica no topo (12h),
 * então a zona verde (0.75–1.05) aparece em cima, como pede o PRD.
 * Sem DOM aqui: serve à página (subscriptions.html) e ao gerador de prints (node).
 */
"use strict";

const Cockpit = (() => {
  const PI_MAX = 1.8;
  const ZONES = [
    { from: 0, to: 0.75, cls: "blue", color: "var(--data-secondary, #00D4FF)" },
    { from: 0.75, to: 1.05, cls: "green", color: "var(--data-success, #26DE81)" },
    { from: 1.05, to: 1.25, cls: "yellow", color: "var(--data-primary, #FFB800)" },
    { from: 1.25, to: PI_MAX, cls: "red", color: "var(--data-alert-critical, #FF4757)" },
  ];
  const ZONE_PT = { blue: "frio", green: "sweet spot", yellow: "alerta", red: "redline",
                    nitro: "nitro: queimando", unknown: "sem ritmo", base: "base" };
  const CX = 100, CY = 100, R = 80;

  const escH = (s) => String(s == null ? "" : s).replace(/[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function angle(pi) { // 0 -> 180° (left), PI_MAX -> 0° (right)
    const v = Math.max(0, Math.min(PI_MAX, pi));
    return Math.PI * (1 - v / PI_MAX);
  }
  function point(a, r) { return [CX + r * Math.cos(a), CY - r * Math.sin(a)]; }
  function arc(from, to, r) {
    const [x1, y1] = point(angle(from), r);
    const [x2, y2] = point(angle(to), r);
    return `M${x1.toFixed(2)} ${y1.toFixed(2)} A${r} ${r} 0 0 1 ${x2.toFixed(2)} ${y2.toFixed(2)}`;
  }

  function duration(hours) {
    if (hours == null) return "—";
    if (hours <= 0) return "agora";
    const m = Math.round(hours * 60);
    const d = Math.floor(m / 1440), h = Math.floor((m % 1440) / 60), mm = m % 60;
    if (d) return `${d}d ${h}h`;
    if (h) return `${h}h ${mm}m`;
    return `${mm}m`;
  }

  function gaugeSvg(w, opts = {}) {
    const zone = w.zone || "unknown";
    // the lit band is where the needle is (for "nitro" too, whose label says burning is fine)
    const lit = w.pi == null ? zone : (ZONES.find((z) => Math.min(w.pi, PI_MAX - 1e-9) < z.to) || {}).cls;
    const bands = ZONES.map((z) =>
      `<path d="${arc(z.from, z.to, R)}" stroke="${z.color}" stroke-width="14" fill="none" ` +
      `opacity="${z.cls === lit ? 1 : 0.35}"/>`).join("");
    const ticks = [0.75, 1.05, 1.25].map((t) => {
      const [x1, y1] = point(angle(t), R - 10);
      const [x2, y2] = point(angle(t), R + 10);
      return `<line x1="${x1.toFixed(1)}" y1="${y1.toFixed(1)}" x2="${x2.toFixed(1)}" y2="${y2.toFixed(1)}" stroke="currentColor" stroke-width="1" opacity=".5"/>`;
    }).join("");
    let needle = "";
    if (w.pi != null) {
      const [nx, ny] = point(angle(w.pi), R - 18);
      needle = `<line x1="${CX}" y1="${CY}" x2="${nx.toFixed(1)}" y2="${ny.toFixed(1)}" stroke="currentColor" stroke-width="3" stroke-linecap="round"/>` +
        `<circle cx="${CX}" cy="${CY}" r="5" fill="currentColor"/>`;
    }
    const piText = w.pi == null ? "—" : (w.pi > 9.99 ? "9.9+" : w.pi.toFixed(2));
    const size = opts.small ? "gauge-sm" : "";
    return `<svg class="gauge ${size}" viewBox="0 0 200 125" role="img" aria-label="${escH(w.label)}: PI ${piText}, ${escH(ZONE_PT[zone] || zone)}">` +
      bands + ticks + needle +
      `<text x="${CX}" y="${CY - 22}" text-anchor="middle" font-size="22" font-weight="700" fill="currentColor">${piText}</text>` +
      `<text x="${CX}" y="${CY + 20}" text-anchor="middle" font-size="11" fill="currentColor" opacity=".7">${escH(ZONE_PT[zone] || zone)}</text>` +
      `</svg>`;
  }

  function windowHtml(w, governing, sub) {
    const alarm = w.alarm ? " alarm" : "";
    const usedPct = w.used_pct != null ? Math.round(w.used_pct * 100) : null;
    const eta = w.reset_passed ? "esperando leitura nova" : (w.eta_hours == null ? "não seca" : duration(w.eta_hours));
    return `<div class="ck-window zone-${escH(w.zone)}${governing ? " governing" : ""}">
      <div class="ck-window-head"><span>${escH(w.label)}</span>${governing ? '<span class="ck-gov">governa</span>' : ""}</div>
      ${gaugeSvg(w)}
      <div class="ck-eta${alarm}">
        <div><span class="ck-k">Seca em</span><span class="ck-v">${escH(eta)}</span></div>
        <div><span class="ck-k">Reset em</span><span class="ck-v">${escH(w.reset_passed ? "já passou" : duration(w.hours_to_reset))}</span></div>
      </div>
      <div class="ck-used">${usedPct != null ? `usado ${usedPct}%` : ""}${sub.reserve_pct ? ` · reserva ${Math.round(sub.reserve_pct * 100)}%` : ""}${w.estimated_rate ? ' · <span title="ritmo medido pelo histórico das leituras, não informado pela fonte">ritmo estimado</span>' : ""}</div>
    </div>`;
  }

  const POLICY_PT = { ZERO_DEPLETION: "nunca esgota", PACE_TO_RESET: "ritmo até o reset",
                      BURN_FAST: "queima rápido", UNLIMITED_BASELOAD: "base local" };

  function subscriptionHtml(s) {
    const chips = [
      s.tier ? `<span class="ck-chip">${escH(s.tier.replace(/^TIER_(\d)_/, "T$1 ").toLowerCase())}</span>` : "",
      `<span class="ck-chip">${escH(POLICY_PT[s.policy] || s.policy)}</span>`,
      s.example ? '<span class="ck-chip ck-example">exemplo</span>' : `<span class="ck-chip">${escH(s.source || "")}</span>`,
      s.agent_blocked ? '<span class="ck-chip ck-block">agentes cortados</span>' : "",
    ].join("");
    const body = s.policy === "UNLIMITED_BASELOAD"
      ? '<div class="ck-base">Base local sem reset: válvula de escape quando os pagos apertam.</div>'
      : `<div class="ck-windows">${s.windows.map((w) => windowHtml(w, w.window_id === s.governing_window && s.windows.length > 1, s)).join("")}</div>`;
    const stale = s.stale ? `<div class="ck-stale">Telemetria desatualizada: ${escH(s.stale_reason || "")}</div>` : "";
    return `<section class="ck-sub zone-${escH(s.zone)}">
      <div class="ck-sub-head">
        <h3>${escH(s.label)}</h3>
        <span class="ck-zone">${s.pi_effective != null ? "PI " + s.pi_effective.toFixed(2) + " · " : ""}${escH(ZONE_PT[s.zone] || s.zone)}</span>
      </div>
      <div class="ck-chips">${chips}</div>
      ${stale}
      ${body}
    </section>`;
  }

  function idleText(seconds) {
    if (seconds == null || seconds <= 0) return "ocupada agora";
    const m = Math.floor(seconds / 60);
    const d = Math.floor(m / 1440), h = Math.floor((m % 1440) / 60), mm = m % 60;
    if (d) return `ociosa há ${d} d ${h} h`;
    if (h) return `ociosa há ${h} h ${mm} min`;
    return `ociosa há ${mm} min`;
  }

  function alertsHtml(alerts) {
    if (!alerts || !alerts.length) return "";
    const items = alerts.map((a) => {
      const cls = a.level === "red" ? "alert-banner" : "alert-warning";
      const reset = a.reset_hhmm ? ` — renova às ${escH(a.reset_hhmm)}` : "";
      const pct = a.balance_exhausted ? "sem saldo" : `${escH(a.used_pct)}% usada`;
      return `<div class="${cls}">${escH(a.executor)} · ${escH(a.window)}: ${escH(pct)}${reset}</div>`;
    });
    return `<div id="quota-alerts">${items.join("")}</div>`;
  }

  return { gaugeSvg, windowHtml, subscriptionHtml, duration, idleText, alertsHtml, ZONES, PI_MAX };
})();

if (typeof module !== "undefined") module.exports = Cockpit;

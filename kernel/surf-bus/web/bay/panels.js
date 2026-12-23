// What you read when you walk through a door. Pure functions: atlas in, HTML out.
export const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
export const PAINT = { DeepSeek: ['#173a4c', '#5cc6cf'], GLM: ['#f7f3ea', '#e8823a'], Grok: ['#20303c', '#f7f3ea'], Qwen: ['#7a5cc6', '#f6c667'], Claude: ['#e8823a', '#f7f3ea'], GPT: ['#f7f3ea', '#20303c'], Gemini: ['#4f7fd6', '#f7f3ea'], Other: ['#8ea3ad', '#f7f3ea'] };
export const paintOf = (name) => PAINT[name] || PAINT.Other;
const STATES = ['verified', 'delivered', 'failed', 'abandoned'];
const pct = (v) => `${Math.round(v * 100)}%`;
const good = (r) => r.state === 'verified' || r.state === 'delivered';

// A fall counts as open only while no later run of the same work in the same project ended well.
export const workKey = (r) => `${r.project}/${r.name.replace(/^\d+[a-z]?-/, '').replace(/-\d{8}T\d+$/, '')}`;
export function quests(atlas) {
  const last = new Map();
  for (const r of atlas.runs) last.set(workKey(r), r);
  return [...last.values()].filter((r) => !good(r)).reverse();
}

export function makePanels(atlas, t, lang) {
  const day = (iso) => (iso ? new Date(iso).toLocaleDateString(lang, { day: 'numeric', month: 'short', year: 'numeric' }) : '?');
  const state = (s) => `<span class="state ${s}">${esc(t.state[s])}</span>`;
  const legend = `<div class="legend">${STATES.map((s) => `<span><i class="${s}"></i>${esc(t.state[s])}</span>`).join('')}</div>`;
  const stack = (p) => `<span class="stack">${STATES.map((s) => (p[s] ? `<i class="${s}" style="flex:${p[s]}"></i>` : '')).join('')}</span>`;
  const meter = (name, value, text) => `<div class="meter"><span>${esc(name)}</span><i style="--v:${pct(value ?? 0)}"></i><b>${esc(text)}</b></div>`;
  const boardSvg = ([a, b]) => `<svg viewBox="0 0 40 110" aria-hidden="true"><path d="M20 2C31 22 35 48 34 72c-1 16-5 27-8 34l-6-5-6 5C11 99 7 88 6 72 5 48 9 22 20 2Z" fill="${a}" stroke="${b}" stroke-width="1.6"/><path d="M20 9v90" stroke="${b}" stroke-width="2"/><path d="M13 78v11M27 78v11" stroke="${b}" stroke-width="2.4"/></svg>`;
  const fastest = Math.min(...atlas.boards.filter((b) => b.median_seconds && b.runs >= 5).map((b) => b.median_seconds));
  const boxName = (s) => t.boxTitle[s.id] || s.title;
  return {
    building(run, live) {
      const box = atlas.specs.find((s) => s.id === run.domain);
      const facts = [[t.f.project, run.project], [t.f.model, run.model || t.notMeasured], [t.f.when, day(run.at)], [t.f.time, run.seconds ? t.min(run.seconds) : t.notMeasured], [t.f.attempts, run.attempts], [t.f.tools, run.tools ?? t.notMeasured], ...(box ? [[t.f.box, boxName(box)]] : [])];
      return `<h2>${esc(run.name)}</h2>${state(run.state)}<p>${esc(t.stateLong[run.state])}</p><dl class="facts">${facts.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl>${run.gap ? `<h3>${esc(t.f.gap)}</h3><p>${esc(run.gap)}</p>` : ''}<div class="row">${good(run) ? '' : `<button class="primary" data-order="${esc(run.id)}">${esc(t.take)}</button>`}${live && run.tools !== null ? `<a class="ghost" style="color:inherit" target="_blank" href="xray/${esc(encodeURIComponent(run.id))}">${esc(t.xray)}</a>` : ''}</div>`;
    },
    boards(chosen) {
      return `<h2>${t.boardsH}</h2><p>${esc(t.boardsP)}</p>${atlas.boards.map((b) => `<button class="board ${b.name === chosen ? 'on' : ''}" data-board="${esc(b.name)}">${boardSvg(paintOf(b.name))}<span><strong>${esc(b.name)}</strong><br><span class="n">${esc(t.nRuns(b.runs))} · ${esc(b.runs < 5 ? t.few : b.median_seconds ? t.typical(t.min(b.median_seconds)) : '')}</span></span><span>${meter(t.rate, b.rate, b.rate === null ? '–' : pct(b.rate))}${meter(t.speed, b.median_seconds ? Math.min(1, Math.sqrt(fastest / b.median_seconds)) : 0, b.median_seconds ? t.min(b.median_seconds) : '–')}${meter(t.proof, b.verified / b.runs, `${b.verified}/${b.runs}`)}${meter(t.rescue, b.retried ? b.rescued / b.retried : 0, b.retried ? `${b.rescued}/${b.retried}` : '–')}</span></button>`).join('')}`;
    },
    university(box, found) {
      const s = atlas.specs.find((x) => x.id === box);
      if (s) return `<button class="ghost" data-open="university">← ${esc(t.back)}</button><h2 style="margin-top:16px">${esc(boxName(s))}</h2><p>${esc(t.boxN(s.runs, s.lessons.length))}</p>${s.lessons.length ? s.lessons.map((i) => `<details class="lesson"><summary>${found.has(i.id) ? '★ ' : ''}${esc(i.title)}</summary><small>${esc(day(i.date))}${i.rule ? ` · ${esc(/mecan|mechan/i.test(i.rule) ? t.closed : t.openRule)}` : ''}</small>${[['symptom', i.symptom], ['cause', i.cause], ['fix', i.fix]].filter(([, v]) => v).map(([k, v]) => `<p><strong>${esc(t[k])}:</strong> ${esc(v)}</p>`).join('')}</details>`).join('') : `<p>${esc(t.noLessons)}</p>`}`;
      const n = t.wheelN(atlas);
      return `<h2>${t.uniH}</h2><p>${esc(t.uniP)}</p><h3>${esc(t.boxes)}</h3><div class="spine">${atlas.specs.map((x) => `<button data-box="${esc(x.id)}" class="${x.runs || x.lessons.length ? '' : 'empty'}"><strong>${esc(boxName(x))}</strong><small>${esc(x.runs || x.lessons.length ? t.boxN(x.runs, x.lessons.length) : t.boxEmpty)}</small></button>`).join('')}</div><h3>${esc(t.flywheel)}</h3><ol class="wheel" style="padding:0;margin:0;list-style:none">${t.wheel.map((w, i) => `<li class="${i === 3 ? 'off' : ''}"><span>${esc(w)}</span><b>${esc(n[i])}</b></li>`).join('')}</ol>`;
    },
    operations(shown) {
      return `<h2>${t.opsH}</h2><p>${esc(t.opsP)}</p>${legend}${shown < atlas.runs.length ? `<p>${esc(t.partial(shown, atlas.runs.length))}</p>` : ''}<div class="list" style="margin-top:12px">${atlas.projects.map((p) => `<button data-project="${esc(p.name)}"><strong>${esc(p.name)}</strong><span>${p.runs}</span>${stack(p)}</button>`).join('')}</div>`;
    },
    oracle() {
      const refused = atlas.runs.filter((r) => r.gap).reverse();
      return `<h2>${t.oraH}</h2><p>${esc(t.oraP)}</p><div class="big">${STATES.map((s) => `<div class="${s}"><b>${atlas.totals[s]}</b><span>${esc(t.state[s])}</span></div>`).join('')}</div>${refused.length ? `<h3>${esc(t.oraGaps)}</h3><p>${esc(t.oraGapsP)}</p>${refused.map((r) => `<details class="lesson"><summary>${esc(r.name)}</summary><small>${esc(r.project)} · ${esc(t.state[r.state])}</small><p>${esc(r.gap)}</p></details>`).join('')}` : ''}`;
    },
    port() {
      const start = Date.parse(atlas.runs[0].at), week = 6048e5, n = Math.floor((Date.parse(atlas.runs.at(-1).at) - start) / week) + 1;
      const weeks = Array.from({ length: n }, () => ({ verified: 0, delivered: 0, failed: 0, abandoned: 0, runs: 0 }));
      for (const r of atlas.runs) { const w = weeks[Math.floor((Date.parse(r.at) - start) / week)]; w[r.state]++; w.runs++; }
      const top = Math.max(...weeks.map((w) => w.runs));
      return `<h2>${t.portH}</h2><p>${esc(t.portP)}</p><div class="weeks">${weeks.map((w, i) => `<div title="${esc(day(new Date(start + i * week).toISOString()))}: ${w.runs}">${STATES.map((s) => `<i class="${s}" style="height:${(w[s] / top) * 130}px"></i>`).join('')}</div>`).join('')}</div><div class="axis"><span>${esc(day(atlas.runs[0].at))}</span><span>${esc(day(atlas.runs.at(-1).at))}</span></div>${legend}<div class="row" style="margin-top:20px"><button class="primary" data-replay>${esc(t.replay)}</button></div>`;
    },
    market() {
      const q = quests(atlas);
      return `<h2>${t.marketH}</h2><p>${esc(q.length ? t.marketP(q.length) : t.noQuests)}</p><div class="list">${q.map((r) => `<button data-order="${esc(r.id)}"><strong>${esc(r.name)}</strong><span>${esc(t.take)}</span><small>${esc(r.project)} · ${esc(day(r.at))} · ${esc(t.state[r.state])}</small></button>`).join('')}</div>`;
    },
    creators(live) {
      return `<h2>${t.creH}</h2><p>${esc(t.creP)}</p><div class="list">${t.worlds.map(([n, d, on], i) => `<button data-world="${i}" ${on ? '' : 'disabled style="opacity:.6;cursor:default"'}><strong>${esc(n)}</strong><span class="state ${on ? 'delivered' : 'abandoned'}">${esc(on ? t.exists : t.future)}</span><small>${esc(d)}</small></button>`).join('')}</div>${live ? `<div class="row" style="margin-top:18px"><a class="primary" style="text-decoration:none" href="./">${esc(t.goLive)}</a></div>` : ''}`;
    },
  };
}

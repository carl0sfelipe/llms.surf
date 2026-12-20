const runs = new Map();
let completed = 0;
export function trace({ kind, run_id: id }, output) {
  if (!id) return;
  const stage = runs.get(id) || 0;
  if (kind === 'qa_tag') {
    if (runs.size >= 5000) runs.delete(runs.keys().next().value);
    runs.set(id, 1);
  } else if (kind === 'wave' && stage === 1) runs.set(id, 2);
  else if (kind === 'arrival' && stage === 2) {
    runs.delete(id);
    completed++;
  } else return;
  output.hidden = false;
  output.textContent = completed + ' ✓   ' + ['QA → Wave → Arrival', 'QA', 'QA → Wave'][runs.get(id) || 0] + '   · ' + id.slice(0, 8);
}

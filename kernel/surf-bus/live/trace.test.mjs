import {trace} from '../web/milestones.js';
import assert from 'node:assert/strict';
const view = {};
function emit(kind,run_id='a'){trace({kind,run_id},view);}
emit('wave');
emit('qa_tag');
emit('wave','b');
emit('arrival');
assert.match(view.textContent,/^0 ✓ +QA +·/);
emit('wave');
emit('arrival','b');
assert.match(view.textContent,/^0 ✓ +QA → Wave +·/);
emit('arrival');
emit('arrival');
assert.match(view.textContent,/^1 ✓ +QA → Wave → Arrival/);

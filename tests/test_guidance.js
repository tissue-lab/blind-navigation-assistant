const assert = require('assert');
const GuidanceScheduler = require('../static/js/guidance.js');

function make() {
  const state = { t: 0, spoken: [], cancels: 0, pending: null };
  const s = new GuidanceScheduler({
    now: () => state.t,
    speak: (text, ev, done) => { state.spoken.push(text); state.pending = done; },
    cancel: () => { state.cancels++; state.pending = null; },
  });
  return { s, state };
}
const finish = st => { const d = st.pending; st.pending = null; d && d(); };

// 1. higher priority interrupts, then queue drains in priority order
(() => {
  const { s, state } = make();
  s.enqueue({ id: 1, text: 'busy', priority: 4 });
  s.enqueue({ id: 2, text: 'bg', priority: 5 });
  s.enqueue({ id: 3, text: 'route', priority: 2 });
  finish(state); // route done -> interrupted 'busy' resumes before 'bg'
  finish(state);
  finish(state);
  assert.deepStrictEqual(state.spoken, ['busy', 'route', 'busy', 'bg']);
})();

// 2. safety interrupts, and durable interrupted speech resumes afterwards
(() => {
  const { s, state } = make();
  s.enqueue({ id: 1, text: 'assistant reply', priority: 4 });
  s.enqueue({ id: 2, text: 'DANGER', priority: 0 });
  assert.strictEqual(state.cancels, 1);
  assert.strictEqual(state.spoken[1], 'DANGER');
  finish(state);
  assert.strictEqual(state.spoken[2], 'assistant reply');
})();

// 3. TTL: expired queued speech is dropped
(() => {
  const { s, state } = make();
  s.enqueue({ id: 1, text: 'first', priority: 2 });
  s.enqueue({ id: 2, text: 'short-lived', priority: 1, ttl: 3 });
  // it interrupts 'first' (priority 1 < 2) – but 'first' has no ttl so it is requeued
  state.t = 4000;
  finish(state);
  assert.ok(!state.spoken.includes('never'));
  assert.deepStrictEqual(state.spoken.slice(0, 2), ['first', 'short-lived']);
})();

(() => {
  const { s, state } = make();
  s.enqueue({ id: 1, text: 'long', priority: 0 });
  s.enqueue({ id: 2, text: 'align', priority: 1, ttl: 3 });
  state.t = 3500;           // align waited longer than its TTL
  finish(state);
  assert.deepStrictEqual(state.spoken, ['long']);
})();

// 4. context invalidation drops older alignment/route speech
(() => {
  const { s, state } = make();
  s.enqueue({ id: 1, text: 'blocker', priority: 0 });
  s.enqueue({ id: 2, text: 'old align', priority: 1, context_version: 1 });
  s.setContext(2);
  finish(state);
  assert.deepStrictEqual(state.spoken, ['blocker']);
})();

(() => {
  const { s, state } = make();
  s.setContext(5);
  assert.strictEqual(s.enqueue({ id: 1, text: 'stale', priority: 1, context_version: 3 }), false);
  assert.deepStrictEqual(state.spoken, []);
})();

// 5. a family/assistant message is NOT dropped by a context bump
(() => {
  const { s, state } = make();
  s.enqueue({ id: 1, text: 'blocker', priority: 0 });
  s.enqueue({ id: 2, text: 'family', priority: 3, context_version: 1 });
  s.setContext(9);
  finish(state);
  assert.deepStrictEqual(state.spoken, ['blocker', 'family']);
})();

// 6. replayed event ids are de-duplicated
(() => {
  const { s } = make();
  assert.strictEqual(s.enqueue({ id: 7, text: 'x', priority: 2 }), true);
  assert.strictEqual(s.enqueue({ id: 7, text: 'x', priority: 2 }), false);
})();

// 7. mute blocks non-safety chatter but NEVER suppresses P0 safety alerts
(() => {
  const { s, state } = make();
  s.setMuted(true);
  assert.strictEqual(s.enqueue({ id: 1, text: 'chat', priority: 4 }), false);
  assert.strictEqual(s.enqueue({ id: 2, text: 'STOP CAR', priority: 0 }), true);
  assert.deepStrictEqual(state.spoken, ['STOP CAR']);
  finish(state);
  s.setMuted(false);
  assert.strictEqual(s.repeatLast(), true);
  assert.strictEqual(state.spoken[1], 'STOP CAR');
})();

// Muting during a safety announcement leaves it playing and drops queued chatter.
(() => {
  const { s, state } = make();
  s.enqueue({ text: 'Hazard', priority: 0 });
  s.enqueue({ text: 'Chat', priority: 4 });
  s.setMuted(true);
  assert.strictEqual(state.cancels, 0);
  finish(state);
  s.setMuted(false);
  assert.deepStrictEqual(state.spoken, ['Hazard']);
})();

// A new route can begin at context 1 after the previous route advanced.
(() => {
  const { s, state } = make();
  s.enqueue({ text: 'Old route', priority: 2, context_version: 5 });
  s.resetRoute();
  s.enqueue({ text: 'New route', priority: 2, context_version: 1 });
  assert.deepStrictEqual(state.spoken, ['Old route', 'New route']);
  s.reset();
  assert.strictEqual(s.repeatLast(), false);
})();

(() => {
  const { s, state } = make();
  s.enqueue({ text: 'Old hazard', priority: 0, ttl: 2, age_ms: 3000 });
  assert.deepStrictEqual(state.spoken, []);
})();

console.log('guidance.js: all tests passed');

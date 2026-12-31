/*
 * Unified browser speech scheduler.
 * Owns ordering, interruption, expiry, mute/repeat, and context validity.
 *
 * Priorities (lower = more urgent):
 * 0 safety | 1 alignment | 2 route | 3 family | 4 assistant | 5 background
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.GuidanceScheduler = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  const CONTEXT_BOUND = new Set([1, 2]); // alignment + route events die with their context

  class GuidanceScheduler {
    /**
     * @param {object} o
     * @param {(text:string, ev:object, done:()=>void)=>void} o.speak  start speaking, call done() when finished
     * @param {()=>void} o.cancel  stop current speech immediately
     * @param {()=>number} [o.now]  ms clock (injectable for tests)
     */
    constructor(o) {
      this.speakFn = o.speak;
      this.cancelFn = o.cancel;
      this.now = o.now || Date.now;
      this.queue = [];
      this.current = null;
      this.contextVersion = 0;
      this.seen = new Set();
      this.log = []; // texts that actually started speaking (useful for diagnostics/tests)
      this.muted = false;
      this.lastSpoken = null;
    }

    setMuted(flag) {
      this.muted = Boolean(flag);
      if (this.muted) {
        this.queue = this.queue.filter(e => e.priority === 0);
        if (this.current && this.current.priority > 0) this._cancelCurrent();
      }
      this._pump();
    }

    _cancelCurrent() {
      this.current = null;
      this.cancelFn();
    }

    resetRoute() {
      this.contextVersion = 0;
      this.queue = this.queue.filter(e => !CONTEXT_BOUND.has(e.priority));
      if (this.current && CONTEXT_BOUND.has(this.current.priority)) this._cancelCurrent();
      this._pump();
    }

    reset() {
      this.queue = [];
      this.seen.clear();
      this.log = [];
      this.lastSpoken = null;
      this.contextVersion = 0;
      this.muted = false;
      if (this.current) this._cancelCurrent();
    }

    repeatLast() {
      if (!this.lastSpoken) return false;
      return this.enqueue({ text: this.lastSpoken, priority: 4 });
    }

    setContext(version) {
      if (version > this.contextVersion) {
        this.contextVersion = version;
        // purge queued, context-bound speech tied to older context
        this.queue = this.queue.filter(e => !this._stale(e));
        if (this.current && this._stale(this.current)) {
          this._cancelCurrent();
          this._pump();
        }
      }
    }

    _stale(e) {
      return CONTEXT_BOUND.has(e.priority) &&
        e.context_version !== undefined && e.context_version < this.contextVersion;
    }

    _expired(e) {
      return e.ttl !== undefined && this.now() - e._enqueuedAt > e.ttl * 1000;
    }

    enqueue(ev) {
      if (ev.id !== undefined) {
        if (this.seen.has(ev.id)) return false; // de-dupe replayed events
        this.seen.add(ev.id);
      }
      const e = Object.assign({ priority: 5 }, ev, { _enqueuedAt: this.now() });
      if (Number.isFinite(ev.age_ms)) e._enqueuedAt -= Math.max(0, ev.age_ms);
      if (e.context_version !== undefined && e.context_version > this.contextVersion) {
        this.setContext(e.context_version);
      }
      if (this._stale(e)) return false;
      if (this.muted && e.priority > 0) return false; // never silently drop P0 safety events

      this.queue.push(e);
      this.queue.sort((a, b) => a.priority - b.priority || a._enqueuedAt - b._enqueuedAt);

      if (this.current && e.priority < this.current.priority) {
        // interrupt less urgent speech; keep it only if it is durable
        const interrupted = this.current;
        this._cancelCurrent();
        if (interrupted.ttl === undefined && interrupted.priority <= 4) {
          this.queue.push(interrupted);
          this.queue.sort((a, b) => a.priority - b.priority || a._enqueuedAt - b._enqueuedAt);
        }
      }
      this._pump();
      return true;
    }

    _finish(e) {
      if (this.current !== e) return;
      this.current = null;
      this._pump();
    }

    _pump() {
      if (this.current) return;
      while (this.queue.length) {
        const e = this.queue.shift();
        if (this._expired(e) || this._stale(e)) continue;
        this.current = e;
        this.lastSpoken = e.text;
        this.log.push(e.text);
        let finished = false;
        this.speakFn(e.text, e, () => {
          if (finished) return;
          finished = true;
          this._finish(e);
        });
        return;
      }
    }
  }

  return GuidanceScheduler;
});

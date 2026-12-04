// Regression: the "thinking" bubble used to jump over the user's message when
// the journal insert arrived over SSE while POST /api/chat was still pending.
// It must be one normal answer bubble that is filled in place as the model streams.
import test from 'node:test';
import assert from 'node:assert/strict';

class FakeNode {
  constructor(tag) {
    this.tagName = String(tag || '').toUpperCase();
    this.nodeType = 1;
    this.children = [];
    this.parentNode = null;
    this.className = '';
    this._text = '';
    this.dataset = {};
    this.style = {};
    this.attrs = {};
    this.listeners = {};
    this.value = '';
    this.disabled = false;
    this.scrollTop = 0;
    this.scrollHeight = 0;
    this.clientHeight = 0;
  }

  get classList() {
    const self = this;
    return {
      contains: (name) => self.className.split(/\s+/).includes(name),
      add(name) {
        const set = new Set(self.className.split(/\s+/).filter(Boolean));
        set.add(name);
        self.className = [...set].join(' ');
      },
      remove(name) {
        self.className = self.className.split(/\s+/).filter((c) => c && c !== name).join(' ');
      },
    };
  }

  set textContent(value) {
    this._text = String(value == null ? '' : value);
    this.children = [];
  }

  get textContent() {
    return this._text + this.children.map((c) => c.textContent).join('');
  }

  append(...nodes) {
    for (const n of nodes) {
      if (n == null) continue;
      const child = typeof n === 'string' ? document.createTextNode(n) : n;
      child.parentNode = this;
      this.children.push(child);
    }
  }

  insertBefore(node, ref) {
    const index = this.children.indexOf(ref);
    assert.ok(index >= 0, 'reference node must be a child');
    node.parentNode = this;
    this.children.splice(index, 0, node);
  }

  removeChild(node) {
    const index = this.children.indexOf(node);
    if (index >= 0) this.children.splice(index, 1);
    node.parentNode = null;
  }

  replaceChildren(...nodes) {
    for (const child of this.children) child.parentNode = null;
    this.children = [];
    this.append(...nodes);
  }

  get firstChild() {
    return this.children[0] || null;
  }

  remove() {
    if (this.parentNode) this.parentNode.removeChild(this);
  }

  setAttribute(name, value) {
    this.attrs[name] = String(value);
  }

  getAttribute(name) {
    return this.attrs[name];
  }

  addEventListener(name, fn) {
    (this.listeners[name] ||= []).push(fn);
  }

  focus() {}

  matches(sel) {
    if (!sel.startsWith('.')) return this.tagName === sel.toUpperCase();
    return sel.split('.').filter(Boolean).every((c) => this.classList.contains(c));
  }

  querySelector(sel) {
    for (const child of this.children) {
      if (child.nodeType !== 1) continue;
      if (child.matches(sel)) return child;
      const found = child.querySelector(sel);
      if (found) return found;
    }
    return null;
  }
}

globalThis.document = {
  documentElement: { lang: 'ru' },
  createElement: (tag) => new FakeNode(tag),
  createTextNode: (text) => {
    const node = new FakeNode('#text');
    node.nodeType = 3;
    node.textContent = text;
    return node;
  },
  getElementById: () => null,
};
globalThis.window = { addEventListener() {}, dispatchEvent() {} };

const { render } = await import('../yumi/webui/static/js/pages/chat.js');

test('thinking stays under the user message and becomes the streamed answer', async () => {
  let resolvePost;
  let postStarted;
  const started = new Promise((resolve) => { postStarted = resolve; });
  const response = new Promise((resolve) => { resolvePost = resolve; });

  globalThis.fetch = async (path) => {
    if (path === '/api/chat/history') {
      return {
        ok: true, status: 200, statusText: 'OK',
        headers: { get: () => 'application/json' },
        json: async () => ({ ok: true, rev: 0, messages: [] }),
      };
    }
    if (path === '/api/chat') {
      postStarted();
      return response;
    }
    throw new Error(`unexpected fetch ${path}`);
  };

  const handlers = {};
  const view = new FakeNode('div');
  render(view, {
    lang: 'ru',
    status: { runtime: {}, settings: {} },
    refreshStatus() {},
    onEvent(name, fn) { handlers[name] = fn; return () => {}; },
    onStatus() { return () => {}; },
  });

  await new Promise((resolve) => setImmediate(resolve));

  const log = view.querySelector('.chat-log');
  const input = log.parentNode.querySelector('textarea');
  const form = input.parentNode;
  input.value = 'Доброе утро!';
  form.listeners.submit[0]({ preventDefault() {} });
  await started;

  const classes = () => log.children.map((n) => n.className);
  assert.deepEqual(classes(), ['msg user', 'msg assistant typing']);

  // the real user line arrives while the answer is still pending
  handlers.chat({ rev: 1, ops: [{ op: 'insert', rev: 1, message: {
    id: 'u1', role: 'user', text: 'Доброе утро!', ts: 1 } }] });
  assert.deepEqual(classes(), ['msg user', 'msg assistant typing']);
  assert.equal(log.children[0].dataset.id, 'u1');

  // streaming grows the same bubble, in the same place
  const answer = log.children[1];
  handlers.chat({ rev: 2, ops: [{ op: 'insert', rev: 2, message: {
    id: 'a1', role: 'assistant', text: 'Доб', ts: 2 } }] });
  assert.equal(log.children.length, 2);
  assert.equal(log.children[1], answer);
  assert.equal(log.children[1].dataset.id, 'a1');

  handlers.chat({ rev: 3, ops: [{ op: 'update', rev: 3, id: 'a1', patch: { text: 'Доброе утро!' } }] });
  assert.equal(log.children[1], answer);
  assert.ok(log.children[1].textContent.startsWith('Доброе утро!'));

  resolvePost({
    ok: true, status: 200, statusText: 'OK',
    headers: { get: () => 'application/json' },
    json: async () => ({
      ok: true, rev: 3, reply: 'Доброе утро!',
      ops: [
        { op: 'insert', rev: 2, message: { id: 'a1', role: 'assistant', text: 'Доб', ts: 2 } },
        { op: 'update', rev: 3, id: 'a1', patch: { text: 'Доброе утро!' } },
      ],
    }),
  });
  await new Promise((resolve) => setImmediate(resolve));

  assert.deepEqual(classes(), ['msg user', 'msg assistant']);
  assert.equal(log.children[1], answer, 'the final answer must reuse the bubble');
  assert.ok(log.children[1].textContent.startsWith('Доброе утро!'));
});

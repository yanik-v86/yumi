import { api } from '../api.js';
import {
  el, clear, tr, icon, fmtClock, errToast, toast, confirmDialog, sectionTitle, emptyBox,
} from '../ui.js';

export function render(view, ctx) {
  const lang = () => ctx.lang;
  let sending = false;
  let lastRev = 0;               // the last chat revision this tab has applied
  let syncing = false;
  let pendingOps = [];
  let pendingBubble = null;      // the answer bubble the model is filling
  let pendingBubbleBound = false; // it already carries the server's message id
  let pendingAssistantId = null;
  let pendingUserSeen = false;   // our own user line came back from the journal

  view.append(
    el('h2', { class: 'pagehead', text: lang() === 'ru' ? 'Разговор' : 'Talk' }),
    el('p', { class: 'pagelead', text: lang() === 'ru'
      ? 'Тот же ум и тот же дневник, что у Юми на экране. Здесь можно говорить подолгу — и она запомнит. Команды вроде «включи свет» тоже понимаются здесь, как голосом. Реплики голосом тоже попадают сюда.'
      : 'The same mind and the same diary as the Yumi on your screen. Talk at length — she remembers. Commands such as “lights on” are understood here too, just as if spoken. Spoken turns land here as well.' }),
  );

  const log = el('div', { class: 'chat-log' });
  const input = el('textarea', {
    placeholder: lang() === 'ru'
      ? 'Скажи Юми что-нибудь… или команду: «включи свет»'
      : 'Say something to Yumi… or a command: “lights on”',
    rows: 2,
    spellcheck: 'false',
  });
  const send = el('button', { class: 'btn btn-primary', type: 'submit', text: lang() === 'ru' ? 'Сказать' : 'Send' });
  const form = el('form', { class: 'chat-form' }, input, send);
  // the live speech partial: it is the user's words, never her reply
  const hearing = el('div', { class: 'hearing-line', text: '' });
  const chat = el('div', { class: 'chat pixel-frame' }, log, hearing, form);

  const bubble = el('div', { class: 'bubble', text: lang() === 'ru' ? '…' : '…' });
  const liveCard = el('div', { class: 'card' },
    el('h3', { text: lang() === 'ru' ? 'Её реплика' : 'Her line' }),
    bubble,
    el('p', { class: 'card-hint', style: { marginTop: '12px' }, text: lang() === 'ru'
      ? 'Это то, что она говорит вслух в мире. Голосовые реплики появляются и в журнале слева.'
      : 'This is what she says aloud in the world. Spoken turns also land in the journal on the left.' }));

  // All dialogue knobs live in Settings; this card only reports the live state.
  const convState = el('div', { class: 'bubble', text: '…' });
  const speakerState = el('div', { class: 'card-hint', style: { marginTop: '8px' }, text: '' });
  const threadState = el('div', { class: 'card-hint', style: { marginTop: '8px' }, text: '' });
  const convCard = el('div', { class: 'card' },
    el('h3', { text: lang() === 'ru' ? 'Диалог без имени' : 'Hands-free talk' }),
    convState,
    speakerState,
    threadState,
    el('p', { class: 'card-hint', style: { marginTop: '12px' }, text: lang() === 'ru'
      ? 'Тумблер и параметры — в «Настройках → Диалог без имени». Пауза или «стоп» закроют диалог.'
      : 'The switch and all parameters live in “Settings → Hands-free talk”. A pause or “stop” closes the talk.' }));

  function drawHearing(data) {
    const text = String(data?.text || '').trim();
    hearing.textContent = text
      ? `${lang() === 'ru' ? 'Слышу' : 'Hearing'}: ${text}`
      : '';
    hearing.classList.toggle('final', Boolean(text && data?.final));
  }

  function drawConv() {
    const rt = ctx.status?.runtime || {};
    const conv = rt.conversation || {};
    const on = Boolean(ctx.status?.settings?.conversation_mode);
    if (!on) {
      convState.textContent = lang() === 'ru'
        ? 'Выключен: после каждого ответа имя нужно повторять.'
        : 'Off: say her name again after every answer.';
    } else if (conv.active) {
      const secs = conv.remaining
        ? ` · ${Math.ceil(conv.remaining)} ${lang() === 'ru' ? 'с' : 's'}` : '';
      convState.textContent = `${lang() === 'ru' ? 'Диалог открыт, ждёт вашу реплику' : 'Talk open, waiting for you'} · ${conv.exchanges || 1}${secs}`;
    } else {
      convState.textContent = lang() === 'ru'
        ? 'Включён: после ответа она слушает следующую фразу.'
        : 'On: after an answer she listens for your next phrase.';
    }
    const spk = rt.speaker || {};
    const names = new Map((spk.profiles || []).map((p) => [p.id, p.label || p.id]));
    const label = (id) => names.get(id) || id || '—';
    const parts = (spk.participants || []).map(label).join(', ');
    speakerState.textContent = spk.enabled
      ? `${lang() === 'ru' ? 'Голоса в разговоре' : 'Voices here'}: ${parts || '—'}`
        + (spk.current ? ` · ${lang() === 'ru' ? 'говорит' : 'speaking'}: ${label(spk.current.id)}` : '')
      : (lang() === 'ru' ? 'Различение голосов выключено.' : 'Voice recognition is off.');
    const one = rt.chat?.one_thread ?? ctx.status?.settings?.chat_one_thread ?? true;
    threadState.textContent = one
      ? (lang() === 'ru'
        ? 'Голос и чат — одна нить: реплики голосом попадают сюда и остаются в контексте.'
        : 'Voice and chat are one thread: spoken turns land here and stay in context.')
      : (lang() === 'ru'
        ? 'Голос и чат ведутся отдельно (выключено в настройках).'
        : 'Voice and chat are separate threads (off in settings).');
  }

  const prompts = lang() === 'ru'
    ? ['Как ты?', 'Что ты умеешь?', 'Расскажи что-нибудь', 'Помоги с планом на день']
    : ['How are you?', 'What can you do?', 'Tell me something', 'Help me plan the day'];
  const promptCard = el('div', { class: 'card' },
    el('h3', { text: lang() === 'ru' ? 'Начать' : 'Starters' }),
    el('div', { class: 'stack' }, ...prompts.map((text) => el('button', {
      class: 'btn prompt-chip', type: 'button', text,
      onclick: () => {
        input.value = text;
        input.focus();
      },
    }))));

  const askInput = el('input', {
    type: 'text',
    placeholder: lang() === 'ru' ? 'Например: включи свет' : 'For example: lights on',
    spellcheck: 'false',
  });
  const askRun = el('button', {
    class: 'btn btn-primary btn-small', type: 'submit', text: lang() === 'ru' ? 'Выполнить' : 'Run',
  });
  const askOut = el('div', { class: 'card-hint', text: '' });
  let asking = false;
  async function sendAsk() {
    const text = askInput.value.trim();
    if (!text || asking) return;
    asking = true;
    askRun.disabled = true;
    askOut.textContent = lang() === 'ru' ? 'зову…' : 'calling…';
    try {
      const data = await api.post('/api/ask', { text, speak: true });
      askOut.textContent = data.queued
        ? (lang() === 'ru' ? 'она услышала' : 'she heard it')
        : (data.reason || '…');
      askInput.value = '';
      ctx.refreshStatus();
    } catch (err) {
      askOut.textContent = err.message;
      errToast(err);
    } finally {
      asking = false;
      askRun.disabled = false;
      askInput.focus();
    }
  }
  const askCard = el('div', { class: 'card' },
    el('h3', { text: lang() === 'ru' ? 'Команда текстом' : 'Text command' }),
    el('p', { class: 'card-hint', text: lang() === 'ru'
      ? 'То же, что сказать голосом: Юми проснётся, выполнит команду и ответит вслух. Вопрос к уму попадёт и в журнал.'
      : 'Same as saying it aloud: Yumi wakes, runs the command and answers out loud. A question to her mind lands in the journal too.' }),
    el('form', { class: 'row', onsubmit: (ev) => { ev.preventDefault(); sendAsk(); } },
      askInput, askRun,
      el('button', {
        class: 'btn btn-small btn-ghost', type: 'button', text: lang() === 'ru' ? 'Очистить' : 'Clear',
        onclick: () => { askInput.value = ''; askOut.textContent = ''; askInput.focus(); },
      })),
    askOut);

  const speakInput = el('input', {
    type: 'text', placeholder: lang() === 'ru' ? 'Что ей произнести?' : 'What should she say?',
  });
  const listenSecs = el('input', { type: 'number', min: 2, max: 30, value: 8, style: { maxWidth: '76px' } });
  const voiceOut = el('div', { class: 'card-hint', text: '' });
  const voiceCard = el('div', { class: 'card' },
    el('h3', { text: lang() === 'ru' ? 'Голос и ушки' : 'Voice and ears' }),
    el('div', { class: 'row' },
      speakInput,
      el('button', {
        class: 'btn btn-small', type: 'button', text: lang() === 'ru' ? 'Сказать' : 'Speak',
        onclick: async () => {
          const text = speakInput.value.trim();
          if (!text) return;
          try {
            await api.post('/api/voice/speak', { text });
            voiceOut.textContent = lang() === 'ru' ? 'говорит…' : 'speaking…';
          } catch (err) { voiceOut.textContent = err.message; }
        },
      })),
    el('div', { class: 'row', style: { marginTop: '8px' } },
      el('span', { class: 'card-hint', text: lang() === 'ru' ? 'Слушать' : 'Listen' }),
      listenSecs,
      el('button', {
        class: 'btn btn-small', type: 'button', text: lang() === 'ru' ? 'Слушать' : 'Listen',
        onclick: async () => {
          voiceOut.textContent = lang() === 'ru' ? 'слушаю…' : 'listening…';
          try {
            const data = await api.post('/api/voice/listen', { seconds: Number(listenSecs.value) || 8 });
            voiceOut.textContent = data.heard
              ? `${lang() === 'ru' ? 'услышала' : 'heard'}: «${data.heard}»`
              : (lang() === 'ru' ? 'тишина' : 'silence');
          } catch (err) { voiceOut.textContent = err.message; }
        },
      }),
      el('button', {
        class: 'btn btn-small btn-danger', type: 'button', text: lang() === 'ru' ? 'Стоп' : 'Stop',
        onclick: async () => {
          try {
            await api.post('/api/voice/stop');
            voiceOut.textContent = lang() === 'ru' ? 'остановила' : 'stopped';
          } catch (err) { voiceOut.textContent = err.message; }
        },
      })),
    voiceOut);

  const side = el('div', { class: 'chat-side' }, askCard, liveCard, convCard, promptCard, voiceCard);

  const clearBtn = el('button', {
    class: 'btn btn-small btn-danger', type: 'button', text: lang() === 'ru' ? 'Стереть этот чат' : 'Clear this chat',
    onclick: async () => {
      if (!await confirmDialog({
        title: lang() === 'ru' ? 'Стереть разговор?' : 'Clear the talk?',
        message: lang() === 'ru'
          ? 'Пропадёт только история этой панели. Дневник памяти останется.'
          : 'Only this panel’s history goes. The memory diary stays.',
        confirmLabel: lang() === 'ru' ? 'Стереть' : 'Clear', danger: true,
      })) return;
      try {
        const data = await api.del('/api/chat/history');
        applyOps(data.ops, data.rev);
        if (!data.ops?.length) {
          log.replaceChildren(emptyBox(lang() === 'ru' ? 'Чистый лист' : 'A clean page'));
          lastRev = Number(data.rev) || 0;
        }
      } catch (err) { errToast(err); }
    },
  });

  view.append(el('div', { class: 'chat-shell' }, chat, side));
  view.append(el('div', { class: 'row', style: { marginTop: '12px' } }, clearBtn));

  function nearBottom() {
    return log.scrollHeight - log.scrollTop - log.clientHeight < 120;
  }

  // A spoken line is not the same as a typed one: the badge tells which door
  // the phrase came through.  Panel lines stay unmarked to keep the log calm.
  function sourceBadge(source) {
    if (source !== 'voice' && source !== 'ask') return null;
    const text = source === 'voice'
      ? (lang() === 'ru' ? 'голос' : 'voice')
      : (lang() === 'ru' ? 'команда' : 'command');
    return el('span', { class: `msg-src ${source}`, text });
  }

  function decorate(node) {
    for (const old of [...node.querySelectorAll('.msg-src, .meta')]) old.remove();
    const badge = sourceBadge(node.dataset.source);
    if (badge) node.append(badge);
    const ts = Number(node.dataset.ts) || 0;
    if (ts) node.append(el('span', { class: 'meta', text: fmtClock(ts) }));
  }

  function messageNode(role, text, ts, id, temp, source) {
    const node = el('div', { class: `msg ${role}` });
    node.dataset.text = String(text || '');
    if (id) node.dataset.id = String(id);
    if (temp) node.dataset.temp = '1';
    node.dataset.ts = String(ts || '');
    node.dataset.source = String(source || '');
    setMessageText(node, text);
    return node;
  }

  function setMessageText(node, text) {
    node.textContent = text;
    node.dataset.text = String(text == null ? '' : text);
    decorate(node);
  }

  function setMessageMeta(node, ts) {
    if (!ts) return;
    node.dataset.ts = String(ts);
    decorate(node);
  }

  function addMessage(role, text, ts = Date.now() / 1000, id = null, temp = false, source = '') {
    const stick = nearBottom();
    const node = messageNode(role, text, ts, id, temp, source);
    // The answer bubble marks the end of the talk while the model streams.
    // A late journal insert (the real user line, for one) must land above it,
    // so the bubble never jumps over the user's message.
    const anchor = role !== 'assistant' && pendingBubble && pendingBubble.parentNode === log
      ? pendingBubble : null;
    if (anchor) log.insertBefore(node, anchor);
    else log.append(node);
    if (stick) log.scrollTop = log.scrollHeight;
  }

  function removeTemp(role, text, source = '') {
    // a message without a source is a panel line from before the field existed
    const want = source === 'voice' || source === 'ask' ? source : 'panel';
    let removed = 0;
    for (const node of [...log.children]) {
      // a voice line with the same words is not this tab's optimistic line
      if (node.dataset?.temp === '1' && node.classList.contains(role)
          && node.dataset.source === want
          && node.dataset.text === String(text || '')) {
        node.remove();
        removed += 1;
      }
    }
    return removed;
  }

  // One SSE op, or a batch returned with an HTTP response.  Revisions make
  // replay safe: the response and the event stream often carry the same ops.
  function applyOps(ops, rev) {
    const batch = Array.isArray(ops) ? ops.slice().sort((a, b) => a.rev - b.rev) : [];
    if (syncing) {
      pendingOps.push(...batch);
      if (rev && rev > lastRev) lastRev = rev;
      return;
    }
    if (batch.length && batch[0].rev > lastRev + 1) {
      loadHistory();
      return;
    }
    for (const op of batch) {
      if (!op || !op.rev || op.rev <= lastRev) continue;
      const m = op.message;
      if (op.op === 'insert' && m) {
        if (m.role === 'assistant' && (m.source || 'panel') === 'panel' && pendingBubble
            && pendingUserSeen && !pendingBubbleBound && pendingBubble.parentNode === log) {
          // The model's answer takes over the bubble already on screen instead
          // of adding (and reordering) a second one.  A voice answer from the
          // room is not this tab's bubble: it gets its own line below.
          pendingBubbleBound = true;
          pendingAssistantId = String(m.id);
          pendingBubble.classList.remove('typing');
          pendingBubble.dataset.id = String(m.id);
          pendingBubble.dataset.source = String(m.source || 'panel');
          setMessageText(pendingBubble, m.text);
          setMessageMeta(pendingBubble, m.ts);
        } else {
          const replaced = removeTemp(m.role, m.text, m.source);
          if (m.role === 'user' && replaced) pendingUserSeen = true;
          addMessage(m.role, m.text, m.ts, m.id, false, m.source);
        }
      } else if (op.op === 'update' && op.id) {
        const node = [...log.children].find((n) => n.dataset?.id === String(op.id));
        if (node) {
          node.classList.remove('typing');
          if (typeof op.patch?.text === 'string') setMessageText(node, op.patch.text);
        }
      } else if (op.op === 'remove' && op.id) {
        const node = [...log.children].find((n) => n.dataset?.id === String(op.id));
        if (node) node.remove();
      } else if (op.op === 'clear') {
        clear(log);
        log.append(emptyBox(lang() === 'ru' ? 'Чистый лист' : 'A clean page'));
      }
      lastRev = Math.max(lastRev, op.rev);
    }
    if (rev && rev > lastRev) {
      if (!batch.length) loadHistory();
      else lastRev = rev;
    }
  }

  async function loadHistory() {
    if (syncing) return;
    syncing = true;
    clear(log);
    try {
      const data = await api.get('/api/chat/history');
      lastRev = Number(data.rev) || 0;
      if (!data.messages?.length) {
        log.append(emptyBox(lang() === 'ru'
          ? 'Пока тихо. Напиши первой — она ответит.'
          : 'Quiet so far. Write first — she will answer.'));
      } else {
        for (const m of data.messages) addMessage(m.role, m.text, m.ts, m.id, false, m.source);
        log.scrollTop = log.scrollHeight;
      }
    } catch (err) {
      log.append(emptyBox(err.message));
    } finally {
      syncing = false;
      const queued = pendingOps;
      pendingOps = [];
      if (queued.length) applyOps(queued);
    }
  }

  // Put an answer into the typing bubble (or the real journal node), keeping the
  // old behaviour when the mind stayed silent.
  function settleReply(reply) {
    const live = pendingBubble && pendingBubble.parentNode === log ? pendingBubble : null;
    const byId = pendingAssistantId
      ? [...log.children].find((n) => n.dataset?.id === pendingAssistantId) : null;
    if (byId && live && live !== byId) live.remove();
    const answer = byId || live;
    if (reply) {
      if (answer) {
        answer.classList.remove('typing');
        setMessageText(answer, reply);
      } else if (![...log.children].some((n) => n.classList.contains('assistant')
          && String(n.dataset?.text || '').trim())) {
        addMessage('assistant', reply, Date.now() / 1000, null, false, 'panel');
      }
    } else {
      const hasAnswer = [...log.children].some((n) => n.classList.contains('assistant')
        && !n.classList.contains('typing') && String(n.dataset?.text || '').trim());
      if (!hasAnswer) {
        if (answer) {
          answer.classList.remove('typing');
          setMessageText(answer, '…');
        } else addMessage('assistant', '…', Date.now() / 1000, null, false, 'panel');
      }
    }
  }

  async function submit() {
    // the server collapses whitespace too; keep the optimistic line identical
    // so the insert op can replace it instead of drawing the message twice
    const text = input.value.trim().replace(/\s+/g, ' ');
    if (!text || sending) return;
    sending = true;
    send.disabled = true;
    input.value = '';
    input.style.height = '';
    const empty = log.querySelector('.empty');
    if (empty) empty.remove();
    // optimistic line; the insert op replaces it by its real id/timestamp
    addMessage('user', text, Date.now() / 1000, null, true, 'panel');
    // A normal answer bubble from the start: it stays in one place while the
    // model's streaming reply is written into it.
    pendingBubble = messageNode('assistant', lang() === 'ru' ? 'думает' : 'thinking',
      null, null, false, 'panel');
    pendingBubble.classList.add('typing');
    pendingBubbleBound = false;
    pendingAssistantId = null;
    pendingUserSeen = false;
    log.append(pendingBubble);
    log.scrollTop = log.scrollHeight;
    try {
      // Commands («включи свет», «который час», your own rules) take the same
      // door as a spoken phrase; only what they do not claim goes to the mind.
      const cmd = await api.post('/api/chat/command', { text });
      if (cmd && cmd.kind) {
        applyOps(cmd.ops, cmd.rev);
        if (cmd.reply) {
          settleReply(cmd.reply);
        } else if (pendingBubble && pendingBubble.parentNode === log) {
          // a slow skill answers in the «Her line» card; a busy one says so
          pendingBubble.classList.remove('typing');
          if (!cmd.queued) {
            pendingBubble.className = 'msg system';
            setMessageText(pendingBubble, lang() === 'ru'
              ? 'Юми занята — не выполнила команду'
              : 'Yumi is busy — the command was not run');
          } else {
            pendingBubble.remove();
          }
        }
        ctx.refreshStatus();
        return;
      }
      const data = await api.post('/api/chat', { text });
      // SSE may have arrived first; the revision check makes this a safe replay
      applyOps(data.ops, data.rev);
      settleReply(data.reply);
      ctx.refreshStatus();
    } catch (err) {
      if (pendingBubble && pendingBubble.parentNode === log) {
        pendingBubble.classList.remove('typing');
        pendingBubble.className = 'msg system';
        setMessageText(pendingBubble, `${lang() === 'ru' ? 'ошибка' : 'error'}: ${err.message}`);
      } else {
        addMessage('system', `${lang() === 'ru' ? 'ошибка' : 'error'}: ${err.message}`);
      }
      errToast(err);
    } finally {
      pendingBubble = null;
      pendingBubbleBound = false;
      pendingAssistantId = null;
      pendingUserSeen = false;
      sending = false;
      send.disabled = false;
      input.focus();
    }
  }

  form.addEventListener('submit', (ev) => {
    ev.preventDefault();
    submit();
  });
  input.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' && !ev.shiftKey && !ev.ctrlKey) {
      ev.preventDefault();
      submit();
    }
  });
  input.addEventListener('input', () => {
    input.style.height = 'auto';
    input.style.height = `${Math.min(150, input.scrollHeight)}px`;
  });

  const offBubble = ctx.onEvent('bubble', (payload) => {
    bubble.textContent = payload?.text || (lang() === 'ru' ? 'молчит' : 'quiet');
  });
  const offHearing = ctx.onEvent('hearing', drawHearing);
  const offChat = ctx.onEvent('chat', (payload) => {
    // another tab, or this very answer: apply the journal, never draw twice
    applyOps(payload?.ops, payload?.rev);
  });

  const current = ctx.status?.runtime?.bubble;
  if (current) bubble.textContent = current;
  drawHearing(ctx.status?.runtime?.hearing);
  const offStatus = ctx.onStatus(drawConv);
  drawConv();
  loadHistory();
  input.focus();

  return () => {
    offBubble();
    offHearing();
    offChat();
    offStatus();
  };
}

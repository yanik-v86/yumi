// Exact phrases she answers herself, stored in sqlite (yumi/quick_replies.py).
// The panel is the only editor: GTK keeps the on/off switch and reads the same table.
import { api } from '../api.js';
import {
  el, clear, errToast, toast, confirmDialog, emptyBox, badge, field, modal, switchRow,
} from '../ui.js';

export function render(view, ctx) {
  const L = (ru, en) => (ctx.lang === 'ru' ? ru : en);
  const langLabel = (code) => (code === 'ru' ? L('русский', 'Russian')
    : code === 'en' ? L('английский', 'English') : L('оба языка', 'both languages'));
  let items = [];
  let busy = false;
  let pending = false;

  const enableRow = switchRow({
    title: L('Мгновенные ответы', 'Instant replies'),
    hint: L('Без запроса к модели. Выключено — всё уйдёт в модель.',
            'No model request. Off — every phrase goes to the model.'),
    checked: Boolean(ctx.status?.settings?.chat_quick),
    onChange: async (next) => {
      try {
        await ctx.applySettings({ chat_quick: next });
        await ctx.refreshStatus();
        toast(next ? L('Включено', 'Enabled') : L('Выключено', 'Disabled'), 'good');
      } catch (err) {
        errToast(err);
        syncEnable();
      }
    },
  });
  const enableSwitch = enableRow.querySelector('.switch');

  function syncEnable() {
    if (enableSwitch) {
      enableSwitch.setAttribute('aria-checked',
        String(Boolean(ctx.status?.settings?.chat_quick)));
    }
  }

  const search = el('input', {
    type: 'search', spellcheck: 'false',
    placeholder: L('Найти фразу или ответ…', 'Search a phrase or answer…'),
  });
  const count = el('span', { class: 'card-hint', text: '' });
  const searchBtn = el('button', {
    class: 'btn btn-primary', type: 'button', text: L('Найти', 'Search'),
    onclick: () => load(),
  });
  const allBtn = el('button', {
    class: 'btn', type: 'button', text: L('Все', 'All'),
    onclick: () => { search.value = ''; load(); },
  });
  const addBtn = el('button', {
    class: 'btn btn-primary', type: 'button', text: L('Добавить', 'Add'),
    onclick: () => openEditor(),
  });
  const resetBtn = el('button', {
    class: 'btn btn-danger btn-small', type: 'button',
    text: L('Стартовый набор', 'Starter set'),
    onclick: async () => {
      if (!await confirmDialog({
        title: L('Вернуть стартовый набор?', 'Restore the starter set?'),
        message: L('Все добавленные фразы будут удалены.',
                   'Every phrase you added will be removed.'),
        confirmLabel: L('Вернуть', 'Restore'), danger: true,
      })) return;
      try {
        const data = await api.quickRepliesReset();
        toast(`${L('Фраз', 'Phrases')}: ${data.count}`, 'good');
        await load();
      } catch (err) { errToast(err); }
    },
  });

  const toolbar = el('div', { class: 'row', style: { marginBottom: '14px' } },
    search, searchBtn, allBtn, addBtn,
    el('span', { class: 'spacer' }), count, resetBtn);
  const list = el('div', { class: 'stack' });

  view.append(
    el('h2', { class: 'pagehead', text: L('Быстрые ответы', 'Quick replies') }),
    el('p', { class: 'pagelead', text: L(
      'Точные фразы, на которые Юми отвечает сама, без модели. Текст хранится в SQLite '
      + 'в том же файле, что и дневник; правки применяются сразу. Обращение «Юми, …» '
      + 'приравнивается к самой фразе.',
      'Exact phrases Yumi answers herself, with no model. They live in sqlite beside '
      + 'her diary; edits apply at once. Addressing her as «Yumi, …» counts as the phrase.') }),
    enableRow, toolbar, list);

  search.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') { ev.preventDefault(); load(); }
  });

  async function load() {
    if (busy) { pending = true; return; }
    busy = true;
    count.textContent = L('читаю…', 'reading…');
    try {
      const params = new URLSearchParams({ limit: '500' });
      const q = search.value.trim();
      if (q) params.set('q', q);
      const data = await api.quickReplies(params.toString());
      items = Array.isArray(data.items) ? data.items : [];
      count.textContent = q
        ? `${L('поиск', 'search')}: «${q}» · ${items.length}`
        : `${items.length} ${L('фраз', 'phrases')}`;
      draw();
    } catch (err) {
      count.textContent = err.message;
      errToast(err);
    } finally {
      busy = false;
      // an SSE event during the request must not leave a stale list behind
      if (pending) { pending = false; load().catch(errToast); }
    }
  }

  function draw() {
    clear(list);
    if (!items.length) {
      list.append(emptyBox(search.value.trim()
        ? L('Ничего не нашлось.', 'Nothing was found.')
        : L('Фраз пока нет. Нажми «Добавить».',
            'There are no phrases yet. Press «Add».')));
      return;
    }
    for (const item of items) {
      const badges = el('div', { class: 'row', style: { marginTop: '6px' } },
        badge(langLabel(item.lang)),
        badge(item.enabled ? L('включено', 'on') : L('выключено', 'off'),
          item.enabled ? 'good' : 'warn'),
        badge(`${L('приоритет', 'priority')}: ${item.priority || 0}`));
      const actions = el('div', { class: 'row', style: { marginTop: '8px' } },
        el('button', {
          class: 'btn btn-small', type: 'button',
          text: L('Изменить', 'Edit'), onclick: () => openEditor(item),
        }),
        el('button', {
          class: 'btn btn-small', type: 'button',
          text: item.enabled ? L('Выключить', 'Disable') : L('Включить', 'Enable'),
          onclick: async () => {
            try {
              await api.quickReplyUpdate(item.id, { enabled: !item.enabled });
              await load();
            } catch (err) { errToast(err); }
          },
        }),
        el('button', {
          class: 'btn btn-small btn-danger', type: 'button',
          text: L('Удалить', 'Delete'),
          onclick: async () => {
            if (!await confirmDialog({
              title: L('Удалить фразу?', 'Delete the phrase?'),
              message: `${item.phrase} → ${item.answer}`,
              confirmLabel: L('Удалить', 'Delete'), danger: true,
            })) return;
            try {
              await api.quickReplyDelete(item.id);
              toast(L('Удалено', 'Deleted'), 'good');
              await load();
            } catch (err) { errToast(err); }
          },
        }));
      list.append(el('div', { class: 'note-item' },
        el('div', { class: 'note-title', text: item.phrase }),
        badges,
        el('div', { class: 'note-text', text: item.answer }),
        actions));
    }
  }

  function openEditor(item = null) {
    const phrase = el('input', {
      type: 'text', maxLength: '200', spellcheck: 'false',
      value: item?.phrase || '', placeholder: L('например: привет', 'for example: hi'),
    });
    const answer = el('textarea', {
      rows: 4, maxLength: '1000', spellcheck: 'false',
      placeholder: L('что сказать', 'what to say'),
    });
    answer.value = item?.answer || '';
    const lang = el('select');
    for (const [value, label] of [
      ['any', L('оба языка', 'both languages')],
      ['ru', L('русский', 'Russian')],
      ['en', L('английский', 'English')],
    ]) lang.append(el('option', { value, text: label, selected: (item?.lang || 'any') === value }));
    const enabled = el('input', { type: 'checkbox', checked: item ? item.enabled : true });
    const priority = el('input', {
      type: 'number', min: '-100', max: '100', step: '1',
      value: String(item?.priority ?? 0),
    });
    modal({
      title: item ? L('Изменить фразу', 'Edit the phrase') : L('Новая фраза', 'New phrase'),
      wide: true,
      body: el('div', { class: 'stack' },
        field(L('Фраза', 'Phrase'), phrase,
          L('Точное совпадение; «Юми, …» учитывается без обращения.',
            'Exact match; the «Yumi, …» address is ignored.')),
        field(L('Ответ', 'Answer'), answer),
        el('div', { class: 'field-row' },
          field(L('Язык', 'Language'), lang),
          field(L('Приоритет', 'Priority'), priority,
            L('Если фраза совпадает в двух записях, большее число побеждает.',
              'When two records match, the higher number wins.'))),
        field(L('Включено', 'Enabled'), enabled)),
      actions: [
        { label: L('Отмена', 'Cancel') },
        {
          label: L('Сохранить', 'Save'), kind: 'btn-primary',
          onClick: async () => {
            const payload = {
              phrase: phrase.value, answer: answer.value, lang: lang.value,
              enabled: enabled.checked, priority: Number(priority.value) || 0,
            };
            if (!payload.phrase.trim() || !payload.answer.trim()) {
              toast(L('Нужны и фраза, и ответ', 'Both a phrase and an answer are needed'), 'warn');
              return false;
            }
            try {
              if (item) await api.quickReplyUpdate(item.id, payload);
              else await api.quickReplyAdd(payload);
              toast(L('Сохранено', 'Saved'), 'good');
              await load();
            } catch (err) {
              errToast(err);
              return false;
            }
          },
        },
      ],
    });
  }

  const offEvent = ctx.onEvent('quick-replies', () => load());
  const offStatus = ctx.onStatus(() => syncEnable());
  load().catch(errToast);
  return () => { offEvent(); offStatus(); };
}

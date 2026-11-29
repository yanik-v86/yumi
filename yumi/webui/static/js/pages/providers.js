// Mind providers: one shared registry for GTK and the panel.  Keys are written
// to a separate private file; the browser never reads them back.
import { api } from '../api.js';
import {
  el, icon, toast, errToast, sectionTitle, emptyBox, badge, button, field,
  modal, confirmDialog,
} from '../ui.js';

export function render(view, ctx) {
  const L = (ru, en) => (ctx.lang === 'ru' ? ru : en);
  const list = el('div', { class: 'provider-list' });
  const fallbackBox = el('div');
  let providers = [];

  async function load() {
    const data = await api.llmProviders();
    providers = data.providers || [];
    await draw();
  }

  function form(existing) {
    const id = el('input', { type: 'text', value: existing?.id || '', maxLength: 32,
      disabled: Boolean(existing), placeholder: 'local' });
    const name = el('input', { type: 'text', value: existing?.name || '', maxLength: 60 });
    const kind = el('select');
    for (const value of ['ollama', 'openai']) {
      kind.append(el('option', { value, text: value, selected: (existing?.kind || 'ollama') === value }));
    }
    const url = el('input', { type: 'url', value: existing?.url || '', placeholder: 'http://127.0.0.1:11434' });
    const model = el('input', { type: 'text', value: existing?.default_model || '' });
    const picker = el('select');
    const models = el('textarea', { rows: 3, value: (existing?.models || []).join('\n'),
      placeholder: L('Заполняется проверкой', 'Filled by the check') });
    const enabled = el('input', { type: 'checkbox', checked: existing ? existing.enabled !== false : true });
    const key = el('input', { type: 'password', value: '', autocomplete: 'off',
      placeholder: L('не менять', 'leave unchanged') });
    const status = el('div', { class: 'card-hint provider-check', text:
      L('Проверьте провайдера, чтобы выбрать модель из его списка.',
        'Check the provider to pick a model from its list.') });

    function fillModels(names) {
      const current = picker.value || model.value || existing?.default_model || '';
      const values = [...new Set((names || []).filter(Boolean))];
      picker.replaceChildren();
      picker.append(el('option', { value: '', text: L('— выберите —', '— pick —') }));
      for (const value of values) picker.append(el('option', { value, text: value }));
      if (current && values.includes(current)) picker.value = current;
      if (values.length) models.value = values.join('\n');
    }
    fillModels(existing?.models || []);
    picker.addEventListener('change', () => {
      if (picker.value) model.value = picker.value;
    });

    const node = el('div', { class: 'provider-form' },
      el('div', { class: 'field-row' },
        field(L('ID', 'ID'), id, L('Не меняется после создания', 'Fixed after creation')),
        field(L('Имя', 'Name'), name)),
      el('div', { class: 'field-row' },
        field(L('Тип', 'Kind'), kind),
        field(L('Адрес', 'Address'), url)),
      status,
      el('div', { class: 'field-row' },
        field(L('Модель по умолчанию', 'Default model'), model),
        field(L('Модели провайдера', 'Provider models'), picker,
          L('После проверки выберите модель из списка', 'Pick a model after the check'))),
      field(L('Список моделей (по одной на строку)', 'Model list (one per line)'), models),
      field(L('Включён', 'Enabled'), enabled),
      field(L('Ключ API', 'API key'), key,
        L('Пусто — оставить прежний. Ключ хранится отдельно и никогда не показывается.',
          'Empty keeps the old one. The key is stored separately and is never shown.')));

    return {
      node,
      status,
      model,
      fillModels,
      read() {
        return {
          record: {
            id: (id.value || '').trim().toLowerCase(),
            name: (name.value || '').trim(),
            kind: kind.value,
            url: (url.value || '').trim().replace(/\/+$/, ''),
            default_model: (model.value || '').trim(),
            enabled: enabled.checked,
            models: (models.value || '').split(/[\n,]+/).map((m) => m.trim()).filter(Boolean),
          },
          key: (key.value || '').trim(),
        };
      },
    };
  }

  async function checkDraft(draft) {
    const { record, key } = draft.read();
    const fail = (text) => {
      draft.status.className = 'card-hint provider-check fail';
      draft.status.textContent = text;
    };
    draft.status.className = 'card-hint provider-check';
    draft.status.textContent = L('Проверяю…', 'Checking…');
    try {
      const result = await api.llmProviderCheck(record, key);
      if (result?.error || result?.ok === false) {
        fail(`${L('Недоступен', 'Unreachable')}: ${result?.error || L('нет ответа', 'no answer')}`);
        return false;
      }
      const names = result?.models || [];
      draft.fillModels(names);
      if (!draft.model.value && names.length) draft.model.value = names[0];
      draft.status.className = 'card-hint provider-check ok';
      draft.status.textContent = L('Доступен. Выберите модель из списка.',
        'Available. Pick a model from the list.');
    } catch (err) {
      fail(`${L('Недоступен', 'Unreachable')}: ${err.message || err}`);
    }
    return false;   // keep the modal open: the user still has to pick a model
  }

  function openForm(existing) {
    const draft = form(existing);
    modal({
      title: existing ? L('Правка провайдера', 'Edit provider') : L('Новый провайдер', 'New provider'),
      body: draft.node,
      wide: true,
      actions: [
        { label: L('Проверить', 'Check'), onClick: () => checkDraft(draft) },
        { label: L('Отмена', 'Cancel') },
        { label: L('Сохранить', 'Save'), kind: 'btn-primary', onClick: async () => {
          const { record, key } = draft.read();
          try {
            if (existing) await api.llmProviderUpdate(existing.id, record, key);
            else await api.llmProviderSave(record, key);
            await ctx.refreshStatus();
            await load();
            toast(L('Провайдер сохранён', 'Provider saved'), 'good');
          } catch (err) {
            errToast(err);
            return false;
          }
          return true;
        } },
      ],
    });
  }

  async function act(id, fn, okText) {
    try {
      const result = await fn();
      if (result?.error) toast(result.error, 'warn');
      else if (okText) toast(okText, 'good');
      await ctx.refreshStatus();
      await load();
    } catch (err) {
      errToast(err);
    }
  }

  function card(rec) {
    const badges = el('div', { class: 'row' });
    if (rec.active) badges.append(badge(L('активный', 'active'), 'good'));
    if (rec.kind === 'openai') badges.append(badge(rec.kind));
    badges.append(badge(rec.has_key
      ? L('ключ задан', 'key set') : L('ключа нет', 'no key'), rec.has_key ? 'good' : 'warn'));
    badges.append(badge(`${L('моделей', 'models')}: ${rec.models_count || 0}`));
    if (rec.error) badges.append(badge(rec.error, 'bad'));

    const actions = el('div', { class: 'row' });
    if (!rec.active) {
      actions.append(button(L('Выбрать', 'Select'), {
        iconName: 'check', onClick: () => act(rec.id,
          () => api.llmProviderSelect(rec.id), L('Провайдер выбран', 'Provider selected')),
      }));
    }
    actions.append(button(L('Проверить', 'Test'), {
      iconName: 'refresh', onClick: () => act(rec.id,
        () => api.llmProviderTest(rec.id)),
    }));
    actions.append(button(L('Обновить модели', 'Refresh models'), {
      iconName: 'refresh', onClick: () => act(rec.id,
        () => api.llmProviderRefresh(rec.id), L('Модели обновлены', 'Models refreshed')),
    }));
    actions.append(button(L('Правка', 'Edit'), {
      iconName: 'pencil', onClick: () => openForm(rec),
    }));
    actions.append(button(L('Удалить', 'Delete'), {
      iconName: 'trash', kind: 'btn-danger', onClick: async () => {
        const yes = await confirmDialog({
          title: L('Удалить провайдера?', 'Delete the provider?'),
          message: rec.name,
          confirmLabel: L('Удалить', 'Delete'),
          danger: true,
        });
        if (yes) await act(rec.id, () => api.llmProviderDelete(rec.id),
          L('Провайдер удалён', 'Provider deleted'));
      },
    }));

    return el('section', { class: 'card' },
      el('div', { class: 'row between' },
        el('h3', { text: rec.name || rec.id }), badges),
      actions,
      el('div', { class: 'provider-meta' },
        el('p', { class: 'card-hint', text: `${rec.kind} · ${rec.url}` }),
        rec.default_model ? el('p', { class: 'card-hint',
          text: `${L('По умолчанию', 'Default')}: ${rec.default_model}` }) : null));
  }

  // The fallback form is built once and then only synced from the status.
  // Rebuilding it on every SSE/status event threw away the provider the user
  // had just picked but not saved yet.
  let fb = null;

  function fallbackCard() {
    const settings = ctx.status?.settings || {};
    const provider = el('select');
    const model = el('select');
    const delay = el('input', { type: 'number', min: '0.2', max: '10', step: '0.2',
      value: String(settings.chat_fallback_after ?? 1.2) });
    const note = el('p', { class: 'card-hint' });
    const healthNote = el('p', { class: 'card-hint' });
    fb = { provider, model, delay, note, healthNote,
      chosenModel: settings.chat_fallback_model || '', dirty: false };

    function fillProviders() {
      const keep = fb.dirty ? provider.value : (settings.chat_fallback_provider || '');
      provider.replaceChildren();
      provider.append(el('option', { value: '', text: L('выкл', 'off') }));
      for (const rec of providers.filter((p) => p.enabled !== false)) {
        provider.append(el('option', { value: rec.id, text: rec.name || rec.id }));
      }
      provider.value = [...provider.options].some((o) => o.value === keep) ? keep : '';
    }

    function fillModels() {
      const rec = providers.find((p) => p.id === provider.value) || {};
      const names = [...new Set([...(rec.models || []), rec.default_model].filter(Boolean))];
      const keep = fb.chosenModel;
      model.replaceChildren();
      model.append(el('option', { value: '',
        text: L('модель по умолчанию', 'default model') }));
      for (const name of names) model.append(el('option', { value: name, text: name }));
      model.value = names.includes(keep) ? keep : '';
    }

    fb.fillProviders = fillProviders;
    fb.fillModels = fillModels;
    fillProviders();
    fillModels();
    provider.addEventListener('change', () => {
      fb.dirty = true;
      fb.chosenModel = '';
      fillModels();
      syncFallback();
    });
    model.addEventListener('change', () => { fb.dirty = true; fb.chosenModel = model.value; });
    delay.addEventListener('input', () => { fb.dirty = true; });

    return el('section', { class: 'card' },
      el('div', { class: 'row between' }, el('h3', {
        text: L('Резервная модель', 'Fallback model') })),
      el('div', { class: 'field-row' },
        field(L('Провайдер', 'Provider'), provider),
        field(L('Модель', 'Model'), model,
          L('Пусто = модель по умолчанию', 'Empty = the provider default')),
        field(L('Ждать ответа (с)', 'Wait for reply (s)'), delay,
          L('Столько секунд тишины, потом подключается резерв.',
            'Seconds of silence before the fallback joins.'))),
      note,
      healthNote,
      button(L('Сохранить резерв', 'Save fallback'), {
        iconName: 'check', kind: 'btn-primary', onClick: async () => {
          try {
            const after = Number(delay.value);
            await api.patchSettings({
              chat_fallback_provider: provider.value,
              chat_fallback_model: model.value,
              chat_fallback_after: Number.isFinite(after) && after > 0 ? after : 1.2,
            });
            fb.dirty = false;
            await ctx.refreshStatus();
            toast(L('Резерв сохранён', 'Fallback saved'), 'good');
          } catch (err) {
            errToast(err);
            return false;
          }
          return true;
        },
      }));
  }

  function syncFallback() {
    if (!fb) return;
    const settings = ctx.status?.settings || {};
    const llmInfo = ctx.status?.runtime?.llm || {};
    const info = llmInfo.fallback || {};
    fb.fillProviders();
    if (!fb.dirty) {
      fb.chosenModel = settings.chat_fallback_model || '';
      fb.delay.value = String(settings.chat_fallback_after ?? 1.2);
    }
    fb.fillModels();
    fb.note.textContent = info.ready
      ? L(`Резерв готов: ${info.resolved?.name || info.resolved?.provider} / ${info.resolved?.model}`,
          `Fallback ready: ${info.resolved?.name || info.resolved?.provider} / ${info.resolved?.model}`)
      : L('Резерв выключен: основная модель отвечает одна.',
          'Fallback is off: only the main model answers.');
    fb.healthNote.textContent = llmInfo.health?.main === false
      ? L('Основная модель не ответила в последний раз — следующую фразу сразу получит резерв.',
          'The main model stayed silent last time — the next phrase goes straight to the fallback.')
      : L('Если основная замолчит, резерв подключится без лишней проверки.',
          'If the main model goes silent, the fallback joins without an extra probe.');
  }

  async function draw() {
    if (!fb) fallbackBox.replaceChildren(fallbackCard());
    else syncFallback();
    list.replaceChildren();
    if (!providers.length) {
      list.append(emptyBox(L('Провайдеров пока нет.', 'There are no providers yet.')));
      return;
    }
    for (const rec of providers) list.append(card(rec));
  }

  view.append(
    el('h2', { class: 'pagehead', text: L('Провайдеры мозгов', 'Mind providers') }),
    el('p', { class: 'pagelead', text: L(
      'Один реестр для Юми в GTK и панели. Здесь можно добавить OpenAI-совместимый '
      + 'провайдер, проверить его, обновить модели и выбрать активного. Ключ попадает '
      + 'в отдельный приватный файл и больше не показывается. В GTK доступно только '
      + 'переключение провайдера и модели, включая резервную.',
      'One registry shared by GTK and the panel. Add an OpenAI-compatible provider, test '
      + 'it, refresh its models and pick the active one here. Its key goes into a separate '
      + 'private file and is never shown again. GTK only switches provider and model, '
      + 'including the fallback.') }),
    sectionTitle(L('Резерв', 'Fallback'), null),
    fallbackBox,
    sectionTitle(L('Реестр', 'Registry'),
      el('span', { class: 'row' },
        button(L('Добавить', 'Add'), { iconName: 'plus', kind: 'btn-primary',
          onClick: () => openForm(null) }))),
    list,
  );

  const offEvent = ctx.onEvent('llm', () => { load().catch(errToast); });
  const offStatus = ctx.onStatus ? ctx.onStatus(() => syncFallback()) : null;
  load().catch(errToast);
  return () => { offEvent(); if (offStatus) offStatus(); };
}

/* In-page confirm / prompt / choice.
 * Browsers embedded in other apps may suppress window.confirm and window.prompt:
 * they return "cancelled" without showing anything, so Delete, Rename and New
 * folder silently did nothing. These dialogs are part of the page instead.
 */
(() => {
  'use strict';
  let queue = Promise.resolve();   // one question at a time (parallel uploads can ask together)

  function ask(setup) {
    const answer = queue.then(() => new Promise(resolve => {
      const dialog = document.createElement('dialog');
      dialog.className = 'ask-dialog';
      const form = document.createElement('form');
      form.method = 'dialog';
      const text = document.createElement('p');
      text.className = 'ask-text';
      const actions = document.createElement('div');
      actions.className = 'ask-actions';
      form.append(text, actions);
      dialog.append(form);
      let result = null;
      const button = (label, value, kind = '') => {
        const el = document.createElement('button');
        el.type = 'button';
        el.className = `btn ${kind}`.trim();
        el.textContent = label;
        el.onclick = () => { result = typeof value === 'function' ? value() : value; dialog.close(); };
        actions.append(el);
        return el;
      };
      const focus = setup({ form, text, actions, button });
      // The page must not see keys typed here (Delete, Ctrl+A, Escape...) nor take an
      // answer for a click outside its open menu (Options would close over its own status).
      for (const type of ['keydown', 'pointerdown', 'click']) dialog.addEventListener(type, event => event.stopPropagation());
      dialog.addEventListener('close', () => { dialog.remove(); resolve(result); }, { once: true });
      document.body.append(dialog);
      dialog.showModal();
      focus.focus();
      focus.select?.();
    }));
    queue = answer.catch(() => {});
    return answer;
  }

  /** Resolves to true or false. */
  function confirm(message, { ok = 'OK', danger = false, items = [] } = {}) {
    return ask(({ text, actions, button }) => {
      text.textContent = message;
      if (items.length) {
        const list = document.createElement('ul');
        list.className = 'ask-items';
        for (const item of items.slice(0, 10)) {
          const row = document.createElement('li');
          row.textContent = item;
          list.append(row);
        }
        if (items.length > 10) {
          const row = document.createElement('li');
          row.textContent = `… and ${items.length - 10} more`;
          list.append(row);
        }
        actions.before(list);
      }
      const yes = button(ok, true, danger ? 'danger' : 'primary');
      button('Cancel', false);
      return yes;
    }).then(Boolean);
  }

  /** Resolves to the text, or null when cancelled. `selectStem` leaves a file extension unselected. */
  function prompt(message, value = '', { ok = 'OK', selectStem = false } = {}) {
    return ask(({ form, text, actions, button }) => {
      const input = document.createElement('input');
      input.className = 'ask-input';
      input.value = value;
      input.autocomplete = 'off';
      input.spellcheck = false;
      text.textContent = message;
      text.id = 'askDialogText';
      input.setAttribute('aria-labelledby', text.id);
      actions.before(input);
      const submit = button(ok, () => input.value, 'primary');
      button('Cancel', null);
      form.onsubmit = event => { event.preventDefault(); submit.click(); };
      input.onkeydown = event => { if (event.key === 'Enter' && !event.isComposing) { event.preventDefault(); submit.click(); } };
      if (selectStem && value.lastIndexOf('.') > 0) {
        return { focus: () => { input.focus(); input.setSelectionRange(0, value.lastIndexOf('.')); } };
      }
      return input;
    });
  }

  /** choices: [{label, value, kind}]. Resolves to {value, all}; null when cancelled. */
  function choose(message, choices, { all = '' } = {}) {
    return ask(({ text, actions, button }) => {
      text.textContent = message;
      const box = document.createElement('input');
      if (all) {
        const label = document.createElement('label');
        label.className = 'ask-all';
        box.type = 'checkbox';
        label.append(box, ` ${all}`);
        actions.before(label);
      }
      const buttons = choices.map(({ label, value, kind }) => button(label, () => ({ value, all: Boolean(all) && box.checked }), kind));
      return buttons[0];
    });
  }

  window.LanternDialog = { confirm, prompt, choose };
})();

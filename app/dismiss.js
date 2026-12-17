// Only transient menus opt in; document sections keep their expanded state.
(() => {
  const menus = () => [...document.querySelectorAll('details[data-dismiss-menu][open]')];
  const contains = (root, target) => {
    if (root.contains(target)) return true;
    // The themed select list lives in the top layer, outside its owning menu.
    const panel = target?.closest?.('.select-menu');
    return !!panel && [...root.querySelectorAll('select[aria-controls]')].some(select => select.getAttribute('aria-controls') === panel.id);
  };
  globalThis.PopupDismiss = {contains};
  let backdrop = null;
  const outsideDialog = event => {
    const dialog = event.target;
    if (!dialog.matches?.('#dialog[open], #production-generation[open]')) return null;
    const r = dialog.getBoundingClientRect();
    return event.clientX < r.left || event.clientX > r.right || event.clientY < r.top || event.clientY > r.bottom ? dialog : null;
  };
  document.addEventListener('pointerdown', event => {
    backdrop = event.button === 0 ? outsideDialog(event) : null;
  }, true);
  document.addEventListener('pointercancel', () => { backdrop = null; }, true);
  document.addEventListener('click', event => {
    for (const menu of menus()) {
      if (!contains(menu, event.target)) menu.open = false;
      else if (event.target.closest('button:not(:disabled), a[href]') && !event.target.closest('summary')) menu.open = false;
    }
    const dialog = outsideDialog(event), started = backdrop;
    backdrop = null;
    // Dragging out of a field must not dismiss it; respect an in-flight submit.
    if (!dialog || started !== dialog || dialog.querySelector('form[data-submitting="true"]')) return;
    const close = dialog.querySelector('[data-action="close-dialog"], [data-action="production-close"]');
    if (close && !close.disabled) close.click();
  }, true);
  document.addEventListener('toggle', event => {
    const opened = event.target;
    if (!opened.matches?.('details[data-dismiss-menu][open]')) return;
    for (const menu of menus()) if (menu !== opened && !menu.contains(opened) && !opened.contains(menu)) menu.open = false;
  }, true);
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || event.isComposing || event.defaultPrevented || document.querySelector('.select-menu, .prompt-suggestions, .prompt-replace')) return;
    const opened = menus();
    if (!opened.length) return;
    const focused = opened.find(menu => contains(menu, document.activeElement)) || opened.at(-1);
    opened.forEach(menu => { menu.open = false; });
    focused.querySelector('summary')?.focus({preventScroll:true});
    event.preventDefault();
    event.stopPropagation();
  }, true);
  document.addEventListener('focusin', event => {
    for (const menu of menus()) if (!contains(menu, event.target)) menu.open = false;
  });
})();

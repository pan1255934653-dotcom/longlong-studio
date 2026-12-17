// Keep native form values/events; render single-select choices in the app theme.
(() => {
  let current = null;
  let sequence = 0;
  const attributes = ['aria-expanded', 'aria-controls', 'aria-activedescendant'];
  const eligible = select => select instanceof HTMLSelectElement && !select.multiple && select.size <= 1 && !select.matches(':disabled');
  const targetSelect = event => eligible(event.target) ? event.target : null;
  const available = option => !option.disabled && !option.closest('optgroup')?.disabled && !option.hidden;

  function close(restoreFocus = false) {
    const ctx = current;
    if (!ctx) return;
    current = null;
    ctx.observer.disconnect();
    globalThis.motionLeave?.(ctx.panel);
    ctx.panel.remove();
    ctx.select.classList.remove('select-menu-open');
    for (const [key, value] of ctx.original) {
      if (value === null) ctx.select.removeAttribute(key);
      else ctx.select.setAttribute(key, value);
    }
    if (restoreFocus && ctx.select.isConnected) ctx.select.focus({preventScroll:true});
    document.dispatchEvent(new Event('select-menu-close'));
  }

  function position(ctx) {
    if (!ctx.select.isConnected || !eligible(ctx.select) || !ctx.select.getClientRects().length) return close();
    const rect = ctx.select.getBoundingClientRect();
    if (rect.bottom < 0 || rect.top > window.innerHeight) return close();
    const below=window.innerHeight-rect.bottom-18,above=rect.top-18,up=below<150&&above>below;
    const height=Math.min(360,Math.max(0,up?above:below));
    const width = Math.min(Math.max(rect.width, 180), window.innerWidth - 24);
    Object.assign(ctx.panel.style, {
      left: Math.max(12, Math.min(rect.left, window.innerWidth - width - 12)) + 'px',
      width: width + 'px',
      maxHeight: height + 'px',
    });
    ctx.panel.style.top=(up?Math.max(12,rect.top-6-ctx.panel.getBoundingClientRect().height):rect.bottom+6)+'px';
  }

  function activate(ctx, index, scroll = false) {
    ctx.active = index;
    for (const row of ctx.rows) row.node.classList.toggle('active', row.index === index);
    const row = ctx.rows.find(row => row.index === index);
    ctx.activeOption = row?.option;
    if (row) {
      ctx.select.setAttribute('aria-activedescendant', row.node.id);
      if (scroll) { const item=row.node.getBoundingClientRect(),panel=ctx.panel.getBoundingClientRect();if(item.top<panel.top)ctx.panel.scrollTop+=item.top-panel.top;else if(item.bottom>panel.bottom)ctx.panel.scrollTop+=item.bottom-panel.bottom; }
    } else ctx.select.removeAttribute('aria-activedescendant');
  }

  function render(ctx) {
    const activeOption = ctx.activeOption;
    const activeValue = activeOption?.value;
    const fragment = document.createDocumentFragment();
    ctx.rows = [];
    function addOption(option, parent) {
      if (option.hidden || option.disabled && !option.value && ctx.select.value) return;
      const row = document.createElement('div');
      row.className = 'select-menu-option';
      row.id = ctx.panel.id + '-option-' + option.index;
      row.dataset.index = String(option.index);
      row.setAttribute('role', 'option');
      row.setAttribute('aria-selected', String(option.selected));
      row.setAttribute('aria-disabled', String(!available(option)));
      const check = document.createElement('span');
      check.className = 'select-menu-check';
      check.setAttribute('aria-hidden', 'true');
      check.textContent = option.selected ? '✓' : '';
      const label = document.createElement('span');
      label.textContent = option.label;
      row.append(check, label);
      parent.append(row);
      ctx.rows.push({node:row, option, index:option.index});
    }
    for (const child of ctx.select.children) {
      if (child.tagName === 'OPTION') addOption(child, fragment);
      else if (child.tagName === 'OPTGROUP' && !child.hidden) {
        const group = document.createElement('div');
        group.setAttribute('role', 'group');
        group.setAttribute('aria-label', child.label);
        const heading = document.createElement('div');
        heading.className = 'select-menu-group';
        heading.setAttribute('aria-hidden', 'true');
        heading.textContent = child.label;
        group.append(heading);
        for (const option of child.children) if (option.tagName === 'OPTION') addOption(option, group);
        fragment.append(group);
      }
    }
    ctx.panel.replaceChildren(fragment);
    const active = ctx.rows.find(row => row.option === activeOption && available(row.option)) ||
      ctx.rows.find(row => row.option.value === activeValue && available(row.option));
    activate(ctx, active?.index ?? ctx.rows.find(row => row.option.selected && available(row.option))?.index ?? ctx.rows.find(row => available(row.option))?.index ?? -1);
    position(ctx);
  }

  function open(select) {
    close();
    select.focus({preventScroll:true});
    const panel = document.createElement('div');
    panel.className = 'select-menu';
    panel.id = 'select-menu-' + ++sequence;
    panel.setAttribute('role', 'listbox');
    panel.setAttribute('aria-label', select.getAttribute('aria-label') || select.labels?.[0]?.querySelector('span')?.textContent || '选项');
    const ctx = current = {select, panel, rows:[], active:select.selectedIndex, activeOption:select.selectedOptions[0], text:'', typedAt:0,
      original:attributes.map(key => [key, select.getAttribute(key)])};
    ctx.observer = new MutationObserver(records => {
      if (!select.isConnected || !select.getClientRects().length || !eligible(select)) return close();
      if (records.some(record => record.target === select || select.contains(record.target))) render(ctx);
      else position(ctx);
    });
    if (typeof panel.showPopover === 'function') panel.setAttribute('popover', 'manual');
    (select.closest('dialog') || document.body).append(panel);
    if (panel.hasAttribute('popover')) panel.showPopover();
    select.classList.add('select-menu-open');
    select.setAttribute('aria-controls', panel.id);
    select.setAttribute('aria-expanded', 'true');
    render(ctx);
    ctx.observer.observe(document.body, {subtree:true, childList:true, characterData:true, attributes:true, attributeFilter:['disabled','selected','label','hidden']});
    panel.addEventListener('pointerdown', event => event.preventDefault());
    panel.addEventListener('pointermove', event => {
      const row = ctx.rows.find(row => row.node === event.target.closest('[role=option]'));
      if (row && available(row.option)) activate(ctx, row.index);
    });
    panel.addEventListener('click', event => {
      const row = ctx.rows.find(row => row.node === event.target.closest('[role=option]'));
      if (row) choose(ctx, row.index);
    });
  }

  function choose(ctx, index) {
    const option = ctx.select.options[index];
    if (!option || !available(option)) return;
    const changed = ctx.select.selectedIndex !== index;
    ctx.select.selectedIndex = index;
    close(true);
    if (changed) {
      ctx.select.dispatchEvent(new Event('input', {bubbles:true}));
      ctx.select.dispatchEvent(new Event('change', {bubbles:true}));
    }
  }

  // Cancel the OS popup for mouse, touch and label-triggered clicks.
  document.addEventListener('pointerdown', event => {
    const select = targetSelect(event);
    if (select && event.button === 0) { event.preventDefault(); select.focus({preventScroll:true}); }
    else if (current && !current.panel.contains(event.target)) close();
  }, true);
  document.addEventListener('mousedown', event => { if (targetSelect(event) && event.button === 0) event.preventDefault(); }, true);
  document.addEventListener('click', event => {
    const select = targetSelect(event);
    if (!select) return;
    event.preventDefault();
    if (current?.select === select) close(); else open(select);
  }, true);
  document.addEventListener('keydown', event => {
    const select = targetSelect(event);
    if (!select || event.isComposing || event.ctrlKey || event.metaKey) return;
    if (event.key === 'Tab') { close(); return; }
    if (event.key === 'Escape') {
      if (current?.select === select) { event.preventDefault(); event.stopPropagation(); close(true); }
      return;
    }
    const navigation = ['ArrowDown','ArrowUp','Home','End','PageDown','PageUp'];
    if (!navigation.includes(event.key) && !['Enter',' '].includes(event.key) && (event.key.length !== 1 || event.altKey)) return;
    event.preventDefault(); event.stopPropagation();
    if (current?.select !== select) {
      open(select);
      if (['Enter',' ','ArrowDown','ArrowUp'].includes(event.key)) return;
    } else if (['Enter',' '].includes(event.key)) return choose(current, current.active);
    const ctx = current, rows = ctx.rows.filter(row => available(row.option));
    if (!rows.length) return;
    const index = rows.findIndex(row => row.index === ctx.active);
    if (navigation.includes(event.key)) {
      const next = event.key === 'Home' ? 0 : event.key === 'End' ? rows.length - 1 :
        Math.max(0, Math.min(rows.length - 1, index + ({ArrowDown:1, ArrowUp:-1, PageDown:7, PageUp:-7}[event.key])));
      activate(ctx, rows[next].index, true);
    } else {
      const now = Date.now(); ctx.text = now - ctx.typedAt > 700 ? event.key : ctx.text + event.key; ctx.typedAt = now;
      const match = [...rows.slice(index + 1), ...rows.slice(0, index + 1)].find(row => row.option.label.toLocaleLowerCase().startsWith(ctx.text.toLocaleLowerCase()));
      if (match) activate(ctx, match.index, true);
    }
  }, true);
  document.addEventListener('focusin', event => { if (current && event.target !== current.select && !current.panel.contains(event.target)) close(); });
  document.addEventListener('change', event => { if (current?.select === event.target) render(current); });
  document.addEventListener('scroll', event => { if (current && !current.panel.contains(event.target)) position(current); }, true);
  window.addEventListener('resize', () => { if (current) position(current); });
  window.addEventListener('blur', () => close());
  document.addEventListener('close', () => close(), true);
})();

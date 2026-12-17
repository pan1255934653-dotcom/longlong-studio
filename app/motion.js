'use strict';
// Motion that explains a change without the feature code having to know about it:
// - dialogs and menus leave the way they came (a static copy fades out, so closing stays synchronous);
// - a section or menu the person opens eases in where it appears;
// - a result, task or card that newly arrives in the list being looked at settles in.
// Curves and durations come from the CSS tokens in style.css / motion.css.
(() => {
  if (typeof document === 'undefined' || typeof window === 'undefined') return;
  const reduced = () => !!window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  const exitMs = () => parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--dur-fast')) || 150;
  const later = (el, cls, ms = 420) => { el.classList.add(cls); setTimeout(() => el.classList.remove(cls), ms); };

  // ---- Static copies for exits. They live in a closed shadow root so no app query can find them.
  let sheet = null;
  function ghostSheet() {
    if (sheet || typeof CSSStyleSheet !== 'function') return sheet;
    try {
      const text = [];
      for (const s of document.styleSheets) { try { for (const r of s.cssRules) text.push(r.cssText); } catch {} }
      sheet = new CSSStyleSheet(); sheet.replaceSync(text.join('\n'));
    } catch { sheet = null; }
    return sheet;
  }
  (window.requestIdleCallback || (fn => setTimeout(fn, 1500)))(() => ghostSheet());
  document.addEventListener('load', event => { if (event.target?.tagName === 'LINK') sheet = null; }, true);

  function snapshot(source, rect) {
    if (!source || !rect || rect.width < 2 || rect.height < 2) return null;
    const copy = source.cloneNode(true);
    const from = source.querySelectorAll('input,textarea,select,video,canvas'), to = copy.querySelectorAll('input,textarea,select,video,canvas');
    from.forEach((node, i) => {
      const twin = to[i]; if (!twin) return;
      if (node.tagName === 'VIDEO' || node.tagName === 'CANVAS') {
        const still = document.createElement('canvas'), w = node.offsetWidth, h = node.offsetHeight;
        still.width = Math.max(1, Math.round(w)); still.height = Math.max(1, Math.round(h));
        still.className = node.className; still.style.cssText = node.style.cssText + `;width:${w}px;height:${h}px;background:#000`;
        try { still.getContext('2d')?.drawImage(node, 0, 0, still.width, still.height); } catch {}
        twin.replaceWith(still); return;
      }
      if (node.type === 'checkbox' || node.type === 'radio') twin.checked = node.checked;
      else if (node.type !== 'file') { try { twin.value = node.value; } catch {} }
    });
    copy.querySelectorAll('audio,iframe,object,embed').forEach(n => n.remove());
    copy.querySelectorAll('[autofocus]').forEach(n => n.removeAttribute('autofocus'));
    copy.removeAttribute('popover');
    return {copy, rect, scrollTop: source.scrollTop || 0};
  }

  function play(shot, {dialog = false, backdrop = null, kind = ''} = {}) {
    if (!shot || reduced()) return;
    const host = document.createElement('div');
    host.className = 'motion-ghost-host';
    host.setAttribute('aria-hidden', 'true');
    host.inert = true;
    host.style.cssText = 'position:fixed;inset:0;width:100vw;height:100vh;max-width:none;max-height:none;margin:0;padding:0;border:0;background:none;overflow:visible;pointer-events:none;z-index:2147483000';
    const root = host.attachShadow({mode: 'closed'}), css = ghostSheet();
    if (css) root.adoptedStyleSheets = [css];
    if (backdrop) {
      const b = document.createElement('div');
      b.className = 'motion-ghost-backdrop'; b.style.background = backdrop.color;
      if (backdrop.blur) { b.style.backdropFilter = backdrop.blur; b.style.webkitBackdropFilter = backdrop.blur; }
      root.append(b);
    }
    const {copy, rect} = shot;
    if (dialog && copy.tagName === 'DIALOG') copy.setAttribute('open', '');
    copy.classList.add('motion-ghost'); if (dialog) copy.classList.add('is-dialog'); if (kind) copy.classList.add('is-' + kind);
    Object.assign(copy.style, {inset: 'auto', left: rect.left + 'px', top: rect.top + 'px', width: rect.width + 'px', height: rect.height + 'px', maxWidth: 'none', maxHeight: 'none', minWidth: '0', minHeight: '0', margin: '0', position: 'fixed', transformOrigin: dialog ? '50% 50%' : 'top right'});
    root.append(copy);
    document.body.append(host);
    if (typeof host.showPopover === 'function') { host.setAttribute('popover', 'manual'); try { host.showPopover(); } catch {} }
    copy.scrollTop = shot.scrollTop;
    const done = () => host.remove();
    copy.addEventListener('animationend', event => { if (event.target === copy) done(); });
    setTimeout(done, exitMs() + 120);
  }
  const clearGhosts = () => document.querySelectorAll('.motion-ghost-host').forEach(n => n.remove());

  // ---- Dialogs. Snapshot while the content is still there, then fade the copy once it has closed.
  const backdropOf = dialog => {
    try {
      const s = getComputedStyle(dialog, '::backdrop'), c = s.backgroundColor, blur = s.backdropFilter || s.webkitBackdropFilter;
      if (c && c !== 'rgba(0, 0, 0, 0)') return {color: c, blur: blur && blur !== 'none' ? blur : ''};
    } catch {}
    return {color: 'rgba(0,0,0,.55)', blur: ''};
  };
  const pending = new WeakMap();
  function noteDialog(dialog) {
    if (!dialog?.open || !dialog.isConnected || reduced() || pending.has(dialog)) return;
    const shot = snapshot(dialog, dialog.getBoundingClientRect());
    if (!shot) return;
    let modal = true; try { modal = dialog.matches(':modal'); } catch {}
    const before = new Set(document.querySelectorAll('dialog[open]'));
    pending.set(dialog, {shot, backdrop: modal ? backdropOf(dialog) : null});
    requestAnimationFrame(() => {
      const entry = pending.get(dialog); pending.delete(dialog);
      // Closing one window to open another is a swap: the new window's own entrance explains it.
      const replaced = [...document.querySelectorAll('dialog[open]')].some(d => !before.has(d));
      if (entry && !dialog.open && !replaced) play(entry.shot, {dialog: true, backdrop: entry.backdrop});
    });
  }
  const proto = window.HTMLDialogElement?.prototype;
  if (proto && !proto.__motionPatched) {
    const close = proto.close, showModal = proto.showModal, show = proto.show;
    proto.close = function (...args) { try { noteDialog(this); } catch {} return close.apply(this, args); };
    proto.showModal = function (...args) { try { clearGhosts(); } catch {} return showModal.apply(this, args); };
    proto.show = function (...args) { try { clearGhosts(); } catch {} return show.apply(this, args); };
    proto.__motionPatched = true;
  }
  // Esc and <form method="dialog"> close without calling close(); see them before they happen.
  window.addEventListener('keydown', event => {
    if (event.key !== 'Escape') return;
    const top = [...document.querySelectorAll('dialog[open]')].at(-1); if (top) { try { noteDialog(top); } catch {} }
  }, true);
  window.addEventListener('submit', event => {
    const form = event.target; if (form?.method === 'dialog') { try { noteDialog(form.closest('dialog')); } catch {} }
  }, true);

  // ---- Menus (<details data-dismiss-menu>) and disclosures.
  // Measure open menus before any outside click, key or focus change closes them.
  const menuShots = new WeakMap();
  const menuPanels = menu => [...menu.children].filter(n => n.tagName !== 'SUMMARY' && n.getClientRects().length);
  function measureMenus() {
    if (reduced()) return;
    document.querySelectorAll('details[data-dismiss-menu][open]').forEach(menu => {
      menuShots.set(menu, menuPanels(menu).map(panel => snapshot(panel, panel.getBoundingClientRect())).filter(Boolean));
    });
  }
  ['pointerdown', 'keydown', 'focusin'].forEach(type => window.addEventListener(type, measureMenus, true));

  let opening = null;
  document.addEventListener('click', event => {
    const summary = event.target.closest?.('summary');
    if (summary?.parentElement?.tagName === 'DETAILS') { const details = summary.parentElement; opening = details; setTimeout(() => { if (opening === details) opening = null; }, 150); }
  }, true);
  document.addEventListener('toggle', event => {
    const details = event.target;
    if (details?.tagName !== 'DETAILS') return;
    if (details.open) {
      if (details === opening && !reduced()) later(details, 'motion-open');
      opening = null; return;
    }
    if (!details.matches('[data-dismiss-menu]') || !details.isConnected) return;
    const shots = menuShots.get(details); menuShots.delete(details);
    shots?.forEach(shot => play(shot));
  }, true);

  // Themed select lists call this right before they remove their panel.
  // kind: '' (menu or small surface), 'drawer' (back to its edge) or 'fade'.
  globalThis.motionLeave = (panel, kind = '') => { if (panel?.isConnected && !reduced()) play(snapshot(panel, panel.getBoundingClientRect()), {kind}); };

  // ---- Arrivals: keyed items that newly appear in the same view.
  const arriving = '[data-view-key],[data-production-job],[data-motion-key],.wb-candidate-picker .candidate[data-id]';
  const keyOf = el => el.dataset.viewKey || el.dataset.motionKey || (el.dataset.productionJob ? 'job:' + el.dataset.productionJob : 'cand:' + (el.closest('[data-wb-row]')?.dataset.wbRow || '') + ':' + el.dataset.id);
  const scopeOf = () => { try { return typeof renderViewportScope === 'function' ? renderViewportScope() : location.hash; } catch { return location.hash; } };
  let known = null, knownScope = null, frame = 0;
  function scan() {
    frame = 0;
    const app = document.getElementById('app'); if (!app) return;
    const scope = scopeOf(), nodes = [...app.querySelectorAll(arriving)], keys = new Set(nodes.map(keyOf));
    if (known && scope === knownScope && !reduced()) {
      const fresh = nodes.filter(n => !known.has(keyOf(n)) && n.getClientRects().length);
      // Many new items at once is a different view (filter, episode), not an arrival.
      if (fresh.length && fresh.length <= 4) fresh.forEach(n => later(n, 'motion-arrive', 480));
    }
    known = keys; knownScope = scope;
  }
  const watch = () => {
    const app = document.getElementById('app'); if (!app || typeof MutationObserver === 'undefined') return;
    new MutationObserver(() => { if (!frame) frame = requestAnimationFrame(scan); }).observe(app, {childList: true, subtree: true});
    scan();
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', watch, {once: true}); else watch();

  // ---- A picture that opens large grows out of the thumbnail it came from, and goes back into it.
  const token = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  globalThis.motionZoom = (from, to, {back = false} = {}) => {
    if (reduced() || !from?.isConnected || !to?.isConnected || typeof to.animate !== 'function') return null;
    const a = from.getBoundingClientRect(), b = to.getBoundingClientRect();
    if (a.width < 2 || b.width < 2) return null;
    const dx = a.left + a.width / 2 - (b.left + b.width / 2), dy = a.top + a.height / 2 - (b.top + b.height / 2);
    const frames = [{transform: `translate(${dx}px,${dy}px) scale(${a.width / b.width})`, opacity: back ? 0 : .4}, {transform: 'none', opacity: 1}];
    if (back) frames.reverse();
    return to.animate(frames, {duration: parseFloat(token(back ? '--dur-fast' : '--dur-slow')) || 250, easing: token(back ? '--ease-in' : '--ease-out') || 'ease', fill: 'forwards'});
  };

  // ---- Words that change in place (save status, toast) settle instead of snapping.
  globalThis.motionSwap = el => {
    if (!el || reduced()) return;
    el.classList.remove('motion-swap'); void el.offsetWidth; el.classList.add('motion-swap');
    clearTimeout(el.__motionSwap); el.__motionSwap = setTimeout(() => el.classList.remove('motion-swap'), 320);
  };
})();

// Reorder the cards of a grid by dragging them, or with the keyboard.
// grid: its movable children carry data-name. onchange(names): the new order, once per move.
// editing(): whether the page is in its "customize" mode, needed for a finger and for the
// keyboard; the mouse moves a card at any time. describe(name, position, total): what a
// screen reader says after a move with the keyboard.
export function arrange(grid, { onchange, editing, describe }) {
  const status = document.createElement("div");
  status.className = "sr-only";
  status.setAttribute("role", "status");
  grid.after(status);
  const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
  const animations = new Map();
  let press = null, drag = null, frame = 0, swallow = false, clickTimer = 0;
  const cards = () => [...grid.children].filter(card => card.hasAttribute("data-name"));
  const names = () => cards().map(card => card.dataset.name);
  const slot = card => ({ x: card.offsetLeft, y: card.offsetTop });
  const translation = d => ({
    x: d.x - d.startX + window.scrollX - d.scrollX + d.shiftX,
    y: d.y - d.startY + window.scrollY - d.scrollY + d.shiftY,
  });

  function cancelAnimation(card) { animations.get(card)?.cancel(); animations.delete(card); }
  function cancelAnimations() { for (const a of animations.values()) a.cancel(); animations.clear(); }
  function track(card, animation) {
    animations.set(card, animation);
    animation.onfinish = () => { if (animations.get(card) === animation) animations.delete(card); };
  }
  // Offset positions describe slots even while a FLIP transform is running.
  function measure() {
    const list = cards(); list.forEach(cancelAnimation);
    return new Map(list.map(card => [card, slot(card)]));
  }
  function flip(before, except = null) {
    if (motion.matches) return;
    for (const card of cards()) {
      const old = before.get(card);
      if (card === except || !old) continue;
      const dx = old.x - card.offsetLeft, dy = old.y - card.offsetTop;
      if (!dx && !dy) continue;
      track(card, card.animate(
        [{ transform: `translate(${dx}px, ${dy}px)` }, { transform: "none" }],
        { duration: 260, easing: "cubic-bezier(.2,.8,.2,1)" }
      ));
    }
  }
  function applyTransform() {
    if (!drag) return;
    const { x, y } = translation(drag); drag.card.style.transform = `translate(${x}px, ${y}px)`;
  }
  function inside(card, d) {
    const p = card.offsetParent, box = p?.getBoundingClientRect() ?? { left: 0, top: 0 };
    const x = box.left + (p?.clientLeft ?? 0) - (p?.scrollLeft ?? 0) + card.offsetLeft;
    const y = box.top + (p?.clientTop ?? 0) - (p?.scrollTop ?? 0) + card.offsetTop;
    return d.x >= x && d.x < x + card.offsetWidth && d.y >= y && d.y < y + card.offsetHeight;
  }
  function exchange(target) {
    const d = drag, list = cards();
    const from = list.indexOf(d.card), to = list.indexOf(target);
    if (from < 0 || to < 0 || from === to) return;
    const before = measure(), old = slot(d.card);
    grid.insertBefore(d.card, from < to ? target.nextSibling : target);
    const now = slot(d.card);
    d.shiftX += old.x - now.x;
    d.shiftY += old.y - now.y;
    d.ignore = target; // Do not immediately exchange back after a different-sized swap.
    flip(before, d.card);
    applyTransform();
  }
  function hit() {
    const d = drag;
    if (d.ignore && !inside(d.ignore, d)) d.ignore = null;
    const target = cards().find(card => card !== d.card && card !== d.ignore && inside(card, d));
    if (target) exchange(target);
  }
  function tick() {
    frame = 0;
    const d = drag;
    if (!d) return;
    if (!grid.isConnected || !d.card.isConnected || d.card.parentElement !== grid) return cancel();
    let scroll = 0;
    if (d.y < 60) scroll = -Math.min(20, (60 - d.y) / 3);
    else if (d.y > window.innerHeight - 60)
      scroll = Math.min(20, (d.y - window.innerHeight + 60) / 3);
    if (scroll) window.scrollBy(0, scroll);
    applyTransform(); // Scrolling changes the translation needed to stay under the pointer.
    hit();
    if (drag === d) frame = requestAnimationFrame(tick);
  }
  function clean(d) {
    if (frame) cancelAnimationFrame(frame);
    frame = 0;
    d.observer?.disconnect();
    if (grid.hasPointerCapture(d.id)) grid.releasePointerCapture(d.id);
    d.card.classList.remove("dragging");
    document.documentElement.classList.remove("is-dragging");
  }
  const changed = origin => {
    const now = cards(); return now.length !== origin.length || now.some((card, i) => card !== origin[i]);
  };
  function armClick() {
    swallow = true; clearTimeout(clickTimer);
    // The compatibility click belongs to this turn; a later real click must work.
    clickTimer = setTimeout(() => { swallow = false; }, 0);
  }
  function finish() {
    const d = drag;
    if (!d) return;
    drag = null; // Releasing capture now must not look like a cancellation.
    const { x, y } = translation(d);
    clean(d);
    cancelAnimation(d.card);
    d.card.style.transform = "";
    if (!motion.matches && (x || y)) track(d.card, d.card.animate(
      [{ transform: `translate(${x}px, ${y}px)` }, { transform: "none" }],
      { duration: 220, easing: "cubic-bezier(.2,.8,.2,1)" }
    ));
    armClick();
    if (changed(d.origin)) onchange(names());
  }
  function cancel() {
    const d = drag;
    if (!d) return;
    drag = null;
    clean(d);
    cancelAnimations();
    // Only the dragged node moved, so its old next sibling restores the whole order.
    if (d.card.parentNode === grid) {
      if (d.next?.parentNode === grid) grid.insertBefore(d.card, d.next);
      else if (!d.next) grid.appendChild(d.card);
    }
    d.card.style.transform = "";
  }
  function start(e) {
    const p = press;
    const d = {
      card: p.card, id: p.id, x: e.clientX, y: e.clientY, startX: p.x, startY: p.y,
      scrollX: p.scrollX, scrollY: p.scrollY, shiftX: 0, shiftY: 0,
      origin: cards(), next: p.card.nextSibling, ignore: null, observer: null,
    };
    press = null;
    drag = d;
    cancelAnimation(d.card);
    d.card.classList.add("dragging");
    document.documentElement.classList.add("is-dragging");
    applyTransform();
    // On the grid, not on the card: an element that changes place in the page loses its capture.
    try { grid.setPointerCapture(d.id); } catch { cancel(); return; }
    d.observer = new MutationObserver(() => {
      if (drag === d && (!grid.isConnected || !d.card.isConnected || d.card.parentElement !== grid)) cancel();
    });
    d.observer.observe(document.documentElement, { childList: true, subtree: true });
    frame = requestAnimationFrame(tick);
  }
  function down(e) {
    if (drag || (press && press.id !== e.pointerId) || e.button !== 0 ||
        e.isPrimary === false || !e.target?.closest) return;
    const card = e.target.closest("[data-name]");
    if (!card || card.parentElement !== grid) return;
    if (e.target.closest("input, select, textarea, a, [data-nodrag]")) return;
    const button = e.target.closest("button");
    if (button && !button.matches("button.widget-link")) return;
    if (e.pointerType === "touch" && !editing()) return; // Leave ordinary touch scrolling alone.
    press = { card, id: e.pointerId, x: e.clientX, y: e.clientY,
      scrollX: window.scrollX, scrollY: window.scrollY, touch: e.pointerType === "touch" };
  }
  function move(e) {
    if (drag) {
      if (e.pointerId !== drag.id) return;
      e.preventDefault();
      drag.x = e.clientX;
      drag.y = e.clientY;
      applyTransform();
      return;
    }
    if (!press || e.pointerId !== press.id) return;
    if (e.buttons === 0) { press = null; return; }
    if (press.touch && !editing()) { press = null; return; }
    if (Math.hypot(e.clientX - press.x, e.clientY - press.y) <= 6) return;
    e.preventDefault();
    start(e);
  }
  function up(e) { if (press?.id === e.pointerId) press = null; if (drag?.id === e.pointerId) finish(); }
  function pointerCancel(e) { if (press?.id === e.pointerId) press = null; if (drag?.id === e.pointerId) cancel(); }
  function lost(e) { if (drag?.id === e.pointerId) cancel(); }
  function click(e) { if (!swallow) return; swallow = false; clearTimeout(clickTimer); e.preventDefault(); e.stopImmediatePropagation(); }
  function preventNative(e) { if (drag) e.preventDefault(); }
  function escape(e) { if (drag && e.key === "Escape") { e.preventDefault(); cancel(); } }
  function keydown(e) {
    if (drag || !editing() || e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey) return;
    const target = e.target, card = target?.closest?.("[data-name]");
    if (!card || card.parentElement !== grid ||
        (target !== card && !target.matches?.("button.widget-link"))) return;
    const list = cards(), from = list.indexOf(card);
    let to;
    if (e.key === "Home") to = 0;
    else if (e.key === "End") to = list.length - 1;
    else if (e.key === "ArrowLeft" || e.key === "ArrowUp") to = from - 1;
    else if (e.key === "ArrowRight" || e.key === "ArrowDown") to = from + 1;
    else return;
    e.preventDefault();
    if (from < 0 || to < 0 || to >= list.length || to === from) return;
    const before = measure(), forward = to > from, other = list[to];
    grid.insertBefore(card, forward ? other.nextSibling : other);
    flip(before);
    target.focus({ preventScroll: true });
    onchange(names());
    status.textContent = describe(card.dataset.name, to + 1, list.length);
  }
  const listeners = [
    [grid, "pointerdown", down], [grid, "pointermove", move, { passive: false }],
    [grid, "pointerup", up], [grid, "pointercancel", pointerCancel],
    [grid, "lostpointercapture", lost], [grid, "keydown", keydown],
    [grid, "click", click, true], [grid, "dragstart", preventNative],
    [grid, "selectstart", preventNative], [document, "keydown", escape],
  ];
  for (const [target, type, fn, options] of listeners) target.addEventListener(type, fn, options);
  function destroy() {
    if (drag) cancel();
    press = null;
    clearTimeout(clickTimer);
    swallow = false;
    cancelAnimations();
    for (const [target, type, fn, options] of listeners) target.removeEventListener(type, fn, options);
    status.remove();
  }
  return { destroy };
}

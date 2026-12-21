/**
 * Custom instant Liquid Glass / Sculpted Dark tooltip controller.
 * - Uses top-layer Popover API (`popover="manual"`) when available so tooltips
 *   render cleanly even above native `<dialog>` modals, with fixed fallback.
 * - WCAG 1.4.13 compliant: Escape-dismissible, hoverable, keyboard focusable.
 * - Instant warm-switching (0ms when moving between adjacent triggers).
 */

type TipPos = "top" | "bottom" | "left" | "right";

const OPEN_DELAY_MS = 75;
const WARM_WINDOW_MS = 380;
const HIDE_DELAY_MS = 90;
const VIEWPORT_PAD = 10;
const GAP = 8;

let tipEl: HTMLDivElement | null = null;
let activeTrigger: HTMLElement | null = null;
let ownedDescribedBy = false;
let openTimer: number | null = null;
let hideTimer: number | null = null;
let lastHideAt = 0;
let initialized = false;

function supportsPopover(el: HTMLElement): boolean {
  return typeof (el as HTMLElement & { showPopover?: () => void }).showPopover === "function";
}

function ensureTooltipEl(): HTMLDivElement {
  if (tipEl && document.body.contains(tipEl)) return tipEl;
  const el = document.createElement("div");
  el.id = "omni-tooltip";
  el.className = "omni-tooltip";
  el.setAttribute("role", "tooltip");
  if ("popover" in HTMLElement.prototype) {
    el.setAttribute("popover", "manual");
  }
  el.addEventListener("pointerenter", () => {
    if (hideTimer !== null) {
      window.clearTimeout(hideTimer);
      hideTimer = null;
    }
  });
  el.addEventListener("pointerleave", () => {
    scheduleHide();
  });
  document.body.appendChild(el);
  tipEl = el;
  return el;
}

function clearTimers(): void {
  if (openTimer !== null) {
    window.clearTimeout(openTimer);
    openTimer = null;
  }
  if (hideTimer !== null) {
    window.clearTimeout(hideTimer);
    hideTimer = null;
  }
}

function clearAria(trigger: HTMLElement | null): void {
  if (trigger && ownedDescribedBy) {
    trigger.removeAttribute("aria-describedby");
  }
  ownedDescribedBy = false;
}

function accessibleNameOf(el: HTMLElement): string {
  const aria = el.getAttribute("aria-label")?.trim();
  if (aria) return aria;
  return (el.textContent ?? "").replace(/\s+/g, " ").trim();
}

function positionTooltip(el: HTMLDivElement, trigger: HTMLElement, preferred: TipPos): void {
  const rect = trigger.getBoundingClientRect();
  const vw = window.innerWidth;
  const vh = window.innerHeight;

  // Reset to measure natural size
  el.style.left = "0px";
  el.style.top = "0px";
  const tw = el.offsetWidth;
  const th = el.offsetHeight;

  let pos: TipPos = preferred;
  if (pos === "top" && rect.top - th - GAP < VIEWPORT_PAD && rect.bottom + th + GAP <= vh - VIEWPORT_PAD) {
    pos = "bottom";
  } else if (pos === "bottom" && rect.bottom + th + GAP > vh - VIEWPORT_PAD && rect.top - th - GAP >= VIEWPORT_PAD) {
    pos = "top";
  } else if (pos === "right" && rect.right + tw + GAP > vw - VIEWPORT_PAD && rect.left - tw - GAP >= VIEWPORT_PAD) {
    pos = "left";
  } else if (pos === "left" && rect.left - tw - GAP < VIEWPORT_PAD && rect.right + tw + GAP <= vw - VIEWPORT_PAD) {
    pos = "right";
  }

  let left = 0;
  let top = 0;

  if (pos === "top" || pos === "bottom") {
    left = rect.left + rect.width / 2 - tw / 2;
    top = pos === "top" ? rect.top - th - GAP : rect.bottom + GAP;
    left = Math.max(VIEWPORT_PAD, Math.min(vw - tw - VIEWPORT_PAD, left));
    top = Math.max(VIEWPORT_PAD, Math.min(vh - th - VIEWPORT_PAD, top));
    const triggerCenterX = rect.left + rect.width / 2;
    const arrowX = Math.max(12, Math.min(tw - 12, triggerCenterX - left));
    el.style.setProperty("--tip-arrow-x", `${Math.round(arrowX)}px`);
  } else {
    top = rect.top + rect.height / 2 - th / 2;
    left = pos === "right" ? rect.right + GAP : rect.left - tw - GAP;
    left = Math.max(VIEWPORT_PAD, Math.min(vw - tw - VIEWPORT_PAD, left));
    top = Math.max(VIEWPORT_PAD, Math.min(vh - th - VIEWPORT_PAD, top));
    const triggerCenterY = rect.top + rect.height / 2;
    const arrowY = Math.max(10, Math.min(th - 10, triggerCenterY - top));
    el.style.setProperty("--tip-arrow-y", `${Math.round(arrowY)}px`);
  }

  el.dataset.pos = pos;
  el.style.left = `${Math.round(left)}px`;
  el.style.top = `${Math.round(top)}px`;
}

export function hideTooltip(immediate = false): void {
  clearTimers();
  if (!tipEl) return;
  clearAria(activeTrigger);
  activeTrigger = null;
  tipEl.classList.remove("visible");
  if (supportsPopover(tipEl)) {
    try {
      if (tipEl.matches(":popover-open")) {
        (tipEl as HTMLElement & { hidePopover: () => void }).hidePopover();
      }
    } catch {
      // ignore if already hidden
    }
  }
  if (!immediate) {
    lastHideAt = Date.now();
  }
}

function showTooltipFor(trigger: HTMLElement): void {
  const text = trigger.dataset.tip?.trim();
  if (!text) return;

  const el = ensureTooltipEl();
  clearAria(activeTrigger);
  activeTrigger = trigger;
  el.textContent = text;

  const posAttr = (trigger.dataset.tipPos as TipPos | undefined) ?? "top";

  if (supportsPopover(el)) {
    try {
      if (!el.matches(":popover-open")) {
        (el as HTMLElement & { showPopover: () => void }).showPopover();
      }
    } catch {
      // fallback to fixed z-index
    }
  }

  positionTooltip(el, trigger, posAttr);
  el.classList.add("visible");

  // Wire ARIA only when tooltip adds info beyond the accessible name
  if (
    !trigger.hasAttribute("aria-describedby") &&
    accessibleNameOf(trigger).toLowerCase() !== text.toLowerCase()
  ) {
    trigger.setAttribute("aria-describedby", el.id);
    ownedDescribedBy = true;
  }
}

function scheduleShow(trigger: HTMLElement, instant = false): void {
  clearTimers();
  const isWarm = activeTrigger !== null || Date.now() - lastHideAt < WARM_WINDOW_MS;
  if (instant || isWarm) {
    showTooltipFor(trigger);
    return;
  }
  openTimer = window.setTimeout(() => {
    openTimer = null;
    if (trigger.isConnected) {
      showTooltipFor(trigger);
    }
  }, OPEN_DELAY_MS);
}

function scheduleHide(): void {
  if (openTimer !== null) {
    window.clearTimeout(openTimer);
    openTimer = null;
  }
  if (hideTimer !== null) {
    window.clearTimeout(hideTimer);
  }
  hideTimer = window.setTimeout(() => {
    hideTimer = null;
    hideTooltip(false);
  }, HIDE_DELAY_MS);
}

function findTipTrigger(target: EventTarget | null): HTMLElement | null {
  if (!(target instanceof Element)) return null;
  return target.closest<HTMLElement>("[data-tip]");
}

export function initTooltips(): void {
  if (initialized) return;
  initialized = true;

  document.addEventListener("pointerover", (e) => {
    if (e.pointerType === "touch") return;
    const trigger = findTipTrigger(e.target);
    if (!trigger) return;
    if (trigger === activeTrigger) {
      if (hideTimer !== null) {
        window.clearTimeout(hideTimer);
        hideTimer = null;
      }
      return;
    }
    scheduleShow(trigger);
  });

  document.addEventListener("pointerout", (e) => {
    const trigger = findTipTrigger(e.target);
    if (!trigger) return;
    const rel = e.relatedTarget as Node | null;
    if (rel && (trigger.contains(rel) || (tipEl && tipEl.contains(rel)))) {
      return;
    }
    scheduleHide();
  });

  document.addEventListener("focusin", (e) => {
    const trigger = findTipTrigger(e.target);
    if (!trigger) return;
    // Show immediately on keyboard focus
    try {
      if (trigger.matches(":focus-visible")) {
        scheduleShow(trigger, true);
      }
    } catch {
      scheduleShow(trigger, true);
    }
  });

  document.addEventListener("focusout", (e) => {
    const trigger = findTipTrigger(e.target);
    if (trigger && trigger === activeTrigger) {
      hideTooltip(true);
    }
  });

  document.addEventListener(
    "keydown",
    (e) => {
      if (e.key === "Escape" && activeTrigger) {
        hideTooltip(true);
      }
    },
    true,
  );

  document.addEventListener(
    "pointerdown",
    () => {
      if (activeTrigger) hideTooltip(true);
    },
    true,
  );

  document.addEventListener(
    "scroll",
    () => {
      if (activeTrigger) hideTooltip(true);
    },
    true,
  );

  window.addEventListener("blur", () => {
    if (activeTrigger) hideTooltip(true);
  });
}

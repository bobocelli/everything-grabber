// Stroke-based SVG icons (14px–24px) — zero raw emoji icons.

function svg(body: string, size = 16, cls = "icon"): string {
  return `<svg class="${cls}" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`;
}

export const icons = {
  brand: (size = 20) =>
    `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M19.4 13.3A7.5 7.5 0 1 1 16.3 5.9" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"/><path d="M19.4 13.3V12h-4.6" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/><circle cx="12" cy="12" r="2.1" fill="currentColor"/><circle cx="18.8" cy="5.2" r="1.25" fill="currentColor" opacity="0.85"/></svg>`,
  download: (s = 16) =>
    svg(`<path d="M12 3v12m0 0l-4-4m4 4l4-4"/><path d="M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>`, s),
  queue: (s = 16) =>
    svg(`<path d="M4 6h16M4 12h10M4 18h7"/><path d="M18 14v6m0 0l-2.5-2.5M18 20l2.5-2.5"/>`, s),
  profile: (s = 16) =>
    svg(`<path d="M3 20h18"/><rect x="5" y="11" width="3.5" height="9" rx="1"/><rect x="10.25" y="6" width="3.5" height="14" rx="1"/><rect x="15.5" y="13" width="3.5" height="7" rx="1"/>`, s),
  settings: (s = 16) =>
    svg(`<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.08a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51h.08a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.08a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/>`, s),
  folder: (s = 16) =>
    svg(`<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>`, s),
  video: (s = 16) =>
    svg(`<rect x="2.5" y="5" width="14" height="14" rx="2.5"/><path d="M16.5 10l5-3v10l-5-3z"/>`, s),
  audio: (s = 16) =>
    svg(`<path d="M9 18V6l11-2v12"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="17.5" cy="16" r="2.5"/>`, s),
  image: (s = 16) =>
    svg(`<rect x="3" y="4" width="18" height="16" rx="2.5"/><circle cx="8.5" cy="9.5" r="1.5"/><path d="M21 15.5l-5-5-6 6-2.5-2.5L3 18.5"/>`, s),
  file: (s = 16) =>
    svg(`<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5"/>`, s),
  link: (s = 16) =>
    svg(`<path d="M10 13a5 5 0 0 0 7.07 0l2.12-2.12a5 5 0 1 0-7.07-7.07L10.7 5.2"/><path d="M14 11a5 5 0 0 0-7.07 0L4.8 13.12a5 5 0 0 0 7.07 7.07l1.4-1.4"/>`, s),
  clipboard: (s = 16) =>
    svg(`<rect x="8" y="2.5" width="8" height="3.5" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/>`, s),
  grid: (s = 16) =>
    svg(`<rect x="3" y="3" width="7.5" height="7.5" rx="1.5"/><rect x="13.5" y="3" width="7.5" height="7.5" rx="1.5"/><rect x="3" y="13.5" width="7.5" height="7.5" rx="1.5"/><rect x="13.5" y="13.5" width="7.5" height="7.5" rx="1.5"/>`, s),
  list: (s = 16) =>
    svg(`<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>`, s),
  search: (s = 16) =>
    svg(`<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.8-3.8"/>`, s),
  check: (s = 16) => svg(`<path d="M5 12.5l4.5 4.5L19 7.5"/>`, s),
  x: (s = 16) => svg(`<path d="M18 6L6 18M6 6l12 12"/>`, s),
  stop: (s = 16) => svg(`<rect x="6" y="6" width="12" height="12" rx="2"/>`, s),
  retry: (s = 16) =>
    svg(`<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/>`, s),
  trash: (s = 16) =>
    svg(`<path d="M4 6h16M9 6V4h6v2M6 6l1 14a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-14"/>`, s),
  terminal: (s = 16) =>
    svg(`<path d="M4 17l6-5-6-5M12 19h8"/>`, s),
  alert: (s = 16) =>
    svg(`<path d="M10.3 3.9L1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/><path d="M12 9v4M12 17h.01"/>`, s),
  clock: (s = 16) =>
    svg(`<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>`, s),
  sparkles: (s = 16) =>
    svg(`<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z"/>`, s),
  menu: (s = 16) => svg(`<path d="M4 7h16M4 12h16M4 17h16"/>`, s),
  plug: (s = 16) =>
    svg(`<path d="M12 22v-5M9 8V3M15 8V3M7 8h10v4a5 5 0 0 1-10 0V8z"/>`, s),
  sliders: (s = 16) =>
    svg(`<path d="M4 7h16M4 17h16"/><circle cx="9" cy="7" r="2.2"/><circle cx="15" cy="17" r="2.2"/>`, s),
  copy: (s = 16) =>
    svg(`<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>`, s),
  help: (s = 16) =>
    svg(`<circle cx="12" cy="12" r="9"/><path d="M9.5 9.2a2.6 2.6 0 0 1 5 .8c0 1.8-2.5 2.2-2.5 3.7"/><path d="M12 17.2h.01"/>`, s),
  external: (s = 16) =>
    svg(`<path d="M14 4h6v6"/><path d="M10 14L20 4"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/>`, s),
};

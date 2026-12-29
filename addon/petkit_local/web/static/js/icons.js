// The panel's few line icons, as SVG so they take the colour of their text.
const PATHS = {
  warn: '<path d="M12 4l9 16H3z"/><path d="M12 10v4M12 17v.1"/>',
  play: '<path d="M8 5l11 7-11 7z"/>',
  edit: '<path d="M4 20h4L19 9l-4-4L4 16z"/>',
  refresh: '<path d="M20 12a8 8 0 1 1-2.5-5.8M20 4v4h-4"/>',
  back: '<path d="M15 6l-6 6 6 6"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
};
const icon = name =>
  `<svg class="ico" aria-hidden="true" viewBox="0 0 24 24">${PATHS[name] || ''}</svg>`;

export { icon };

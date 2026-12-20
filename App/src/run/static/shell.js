const svg=body=>`<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${body}</svg>`;
const icons={
 overview:'<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>',
 history:'<path d="M8 5h13M8 12h13M8 19h13M3 5h.01M3 12h.01M3 19h.01"/>',
 planning:'<rect x="3" y="5" width="18" height="16" rx="2"/><path d="M7 3v4M17 3v4M3 11h18"/>',
 progress:'<path d="M3 3v18h18M6 16l5-5 4 2 6-8"/>',
 map:'<path d="m3 5 6-2 6 2 6-2v16l-6 2-6-2-6 2Z M9 3v16M15 5v16"/>',
 gear:'<path d="M4 9h6l2 4 8 2q2 1 1 4H3v-8Z M3 16h18"/>',
};

const pages = [
  ['overview', 'Overview'],
  ['history', 'Training log'],
  ['planning', 'Planning'],
  ['progress', 'Progress'],
  ['map', 'Map'],
  ['gear', 'Gear'],
];

function navButton([id, label]) {
  const progress = id === 'progress';
  const controls = progress ? ' aria-controls="progress-subnav" aria-expanded="false"' : '';
  const button = `<button type="button" data-view="${id}" aria-label="${label}" title="${label}"${controls}>
    ${svg(icons[id])}<span>${label}</span>
  </button>`;
  if (!progress) return button;
  return button + `<div id="progress-subnav" class="progress-subnav" role="group" aria-label="Progress sections" hidden>
    <button type="button" data-progress-tab="cardiac"><span>Cardiac</span></button>
    <button type="button" data-progress-tab="dynamics"><span>Running dynamics</span></button>
  </div>`;
}

export function mountShell() {
  document.querySelector('#app-shell').outerHTML = `
    <aside class="sidebar">
      <a class="site-logo" href="/" aria-label="N-Run home"><img src="logos/n-run.svg?v=8665e0" alt="N-Run"></a>
      <nav aria-label="Main navigation">${pages.map(navButton).join('')}</nav>
    </aside>
    <header>
      <div class="header-actions">
        <details id="sync-panel">
          <summary aria-label="Garmin synchronization" title="Garmin synchronization">↻</summary>
          <div class="sync-menu">
            <button type="button" data-sync="activities">Sync activities</button>
            <button type="button" data-sync="weather">Sync weather</button>
            <div id="sync-status" role="status" aria-live="polite"></div>
          </div>
        </details>
        <a class="runner-card-link" href="#view=runner-card" data-view="runner-card" aria-label="Run Card" title="Run Card">
          <img src="logos/card.svg" alt="">
        </a>
      </div>
    </header>`;
  const panel = document.querySelector('#sync-panel');
  document.addEventListener('pointerdown', event => {
    if (!panel.contains(event.target)) panel.open = false;
  }, true);
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') panel.open = false;
  });
}

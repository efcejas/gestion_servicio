
(() => {
  'use strict';
  const table = document.querySelector('[data-timeline]');
  if (!table) return;
  const minutes = (value) => {
    const match = /^(\d{2}):(\d{2})$/.exec(value);
    if (!match) return NaN;
    const [, h, m] = match;
    return Number(h) * 60 + Number(m);
  };
  const items = [...table.querySelectorAll('[data-timeline-slot]')].map(el => ({
    el, start:minutes(el.dataset.inicio), end:minutes(el.dataset.fin)
  }));
  if (items.some(({start, end}) => !Number.isFinite(start) || !Number.isFinite(end) || end <= start)) return;
  const first = Math.floor(Math.min(8 * 60, ...items.map(x => x.start)) / 60) * 60;
  const last = Math.ceil(Math.max(20 * 60, ...items.map(x => x.end)) / 60) * 60;
  const hour = 62;
  const px = (minute) => (minute * hour / 60) + 'px';
  table.style.setProperty('--timeline-hour', hour + 'px');
  table.style.setProperty('--timeline-height', px(last - first));
  for (const scale of table.querySelectorAll('.timeline-horas')) {
    for (let t = first; t <= last; t += 60) {
      const label = document.createElement('span');
      label.className = 'timeline-marca';
      label.textContent = String(t / 60).padStart(2, '0') + ':00';
      label.style.setProperty('--marca-y', px(t - first));
      scale.append(label);
    }
  }
  for (const track of table.querySelectorAll('.timeline-track')) {
    const day = items.filter(x => x.el.parentElement === track).sort((a,b) => a.start - b.start || a.end - b.end);
    let group = [], laneEnds = [], limit = -1;
    const place = () => {
      for (const entry of group) {
        const {el, start, end, lane} = entry;
        el.style.setProperty('--slot-y', px(start - first));
        el.style.setProperty('--slot-h', px(end - start));
        el.style.setProperty('--slot-x', (100 * lane / laneEnds.length) + '%');
        el.style.setProperty('--slot-w', (100 / laneEnds.length) + '%');
        if (end - start < 28) el.classList.add('timeline-slot-corto');
      }
    };
    for (const entry of day) {
      if (entry.start >= limit) { place(); group = []; laneEnds = []; }
      let lane = laneEnds.findIndex(end => end <= entry.start);
      if (lane < 0) lane = laneEnds.length;
      entry.lane = lane;
      laneEnds[lane] = entry.end;
      group.push(entry);
      limit = Math.max(limit, entry.end);
    }
    place();
  }
  table.classList.add('timeline-activa');
  table.addEventListener('toggle', event => {
    if (!event.target.matches?.('.timeline-detalle') || !event.target.open) return;
    for (const open of table.querySelectorAll('.timeline-detalle[open]')) if (open !== event.target) open.open = false;
  }, true);
  document.addEventListener('click', event => {
    for (const open of table.querySelectorAll('.timeline-detalle[open]')) if (!open.contains(event.target)) open.open = false;
  });
  table.addEventListener('keydown', event => {
    if (event.key !== 'Escape') return;
    const open = event.target.closest('.timeline-detalle[open]');
    if (open) { open.open = false; open.querySelector('summary').focus(); }
  });
  const hashTarget = location.hash.startsWith('#bloque-') ? document.getElementById(location.hash.slice(1)) : null;
  if (hashTarget) {
    const details = hashTarget.closest('.timeline-detalle');
    if (details) {
      details.open = true;
      requestAnimationFrame(() => details.scrollIntoView({block:'center',inline:'nearest'}));
    }
  }
})();

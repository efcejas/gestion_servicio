(() => {
  'use strict';
  const table = document.querySelector('[data-timeline]');
  if (!table) return;
  const scrollContainer = table.closest('.grilla-scroll');
  if (scrollContainer) {
    const mobile = window.matchMedia('(max-width: 639px)');
    const roomHeader = table.querySelector('thead th');
    const dayLabels = table.querySelectorAll('.grilla-dia-etiqueta');
    let labelFrame = 0;
    const updateDayLabels = () => {
      labelFrame = 0;
      if (!roomHeader) return;
      const left = roomHeader.getBoundingClientRect().right;
      // Reservar margen para la barra vertical superpuesta.
      const right = Math.min(
        scrollContainer.getBoundingClientRect().left + scrollContainer.clientLeft + scrollContainer.clientWidth,
        document.documentElement.clientWidth,
      ) - 8;
      for (const label of dayLabels) {
        const box = label.getBoundingClientRect();
        label.toggleAttribute('data-recortada', mobile.matches && (box.left < left - 1 || box.right > right + 1));
      }
    };
    const scheduleDayLabels = () => {
      if (!labelFrame) labelFrame = requestAnimationFrame(updateDayLabels);
    };
    const updateHeaderOffset = () => {
      scrollContainer.style.setProperty('--grilla-cabecera-top', Math.max(0, -scrollContainer.getBoundingClientRect().top) + 'px');
      scheduleDayLabels();
    };
    scrollContainer.addEventListener('scroll', scheduleDayLabels, {passive: true});
    window.addEventListener('scroll', updateHeaderOffset, {passive: true});
    window.addEventListener('resize', updateHeaderOffset, {passive: true});
    updateHeaderOffset();
  }
  const canPopover = typeof HTMLElement.prototype.showPopover === 'function';
  let active = null;
  let frame = 0;

  function closeMenu(restoreFocus = false) {
    if (!active) return;
    const {details, panel, summary} = active;
    active = null;
    if (panel.matches(':popover-open')) panel.hidePopover();
    details.open = false;
    if (restoreFocus) summary.focus({preventScroll: true});
  }

  function placeMenu() {
    if (!active) return;
    const {anchor, panel} = active;
    const gap = 6;
    const edge = 8;
    const viewport = document.documentElement;
    const {clientWidth: width, clientHeight: height} = viewport;
    const box = anchor.getBoundingClientRect();
    if (box.bottom <= 0 || box.top >= height || box.right <= 0 || box.left >= width) {
      closeMenu();
      return;
    }
    panel.style.maxHeight = '';
    const menuWidth = panel.offsetWidth;
    const menuHeight = panel.offsetHeight;
    const below = Math.max(0, height - box.bottom - gap - edge);
    const above = Math.max(0, box.top - gap - edge);
    const openAbove = menuHeight > below && above > below;
    const available = openAbove ? above : below;
    panel.style.maxHeight = Math.max(0, available) + 'px';
    panel.style.left = Math.max(edge, Math.min(box.right - menuWidth, width - menuWidth - edge)) + 'px';
    panel.style.top = (openAbove ? box.top - gap - panel.offsetHeight : box.bottom + gap) + 'px';
  }

  function schedulePlace(event) {
    if (!active || (event.target instanceof Node && active.panel.contains(event.target)) || frame) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      placeMenu();
    });
  }

  table.addEventListener('toggle', event => {
    const details = event.target;
    if (!details.matches?.('.timeline-detalle')) return;
    if (!details.open) {
      if (active?.details === details) closeMenu();
      return;
    }
    for (const open of table.querySelectorAll('.timeline-detalle[open]')) if (open !== details) open.open = false;
    if (!canPopover) return;
    if (active?.details === details) return;
    closeMenu();
    const panel = details.querySelector('.timeline-acciones');
    const summary = details.querySelector('summary');
    if (!panel || !summary) return;
    panel.setAttribute('popover', 'manual');
    active = {details, panel, summary, anchor: summary.querySelector('.timeline-ver-acciones') || summary};
    panel.showPopover();
    placeMenu();
  }, true);

  document.addEventListener('click', event => {
    for (const open of table.querySelectorAll('.timeline-detalle[open]')) if (!open.contains(event.target)) open.open = false;
  });
  document.addEventListener('keydown', event => {
    if (event.key !== 'Escape') return;
    if (active) {
      event.preventDefault();
      closeMenu(true);
      return;
    }
    const open = event.target.closest?.('.timeline-detalle[open]');
    if (open) { open.open = false; open.querySelector('summary').focus(); }
  });
  window.addEventListener('scroll', schedulePlace, {capture: true, passive: true});
  window.addEventListener('resize', schedulePlace, {passive: true});

  const hashTarget = location.hash.startsWith('#bloque-') ? document.getElementById(location.hash.slice(1)) : null;
  if (hashTarget) requestAnimationFrame(() => hashTarget.scrollIntoView({block:'center',inline:'nearest'}));
})();

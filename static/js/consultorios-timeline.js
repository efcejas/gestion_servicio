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
  const scaleElement = document.getElementById('grilla-escala');
  const scale = scaleElement ? JSON.parse(scaleElement.textContent) : [];
  const minutes = value => {
    const match = /^(\d\d):(\d\d)$/.exec(value);
    return match ? Number(match[1]) * 60 + Number(match[2]) : NaN;
  };
  const asTime = value => `${String(Math.floor(value / 60)).padStart(2, '0')}:${String(value % 60).padStart(2, '0')}`;

  function updateSelection(section) {
    const start = section.querySelector('[data-hueco-inicio]');
    const end = section.querySelector('[data-hueco-fin]');
    const first = minutes(start.value), last = minutes(end.value);
    const valid = start.validity.valid && end.validity.valid && Number.isFinite(first)
      && Number.isFinite(last) && first < last;
    section.querySelector('[data-hueco-error]').textContent = valid ? '' : 'Elegí un inicio y fin válidos dentro del hueco.';
    for (const link of section.parentElement.querySelectorAll('[data-hueco-destino]')) {
      link.setAttribute('aria-disabled', String(!valid));
      if (valid) {
        const url = new URL(link.href);
        const isProposal = url.searchParams.has('sala');
        url.searchParams.set(isProposal ? 'inicio' : 'hora_inicio', start.value);
        url.searchParams.set(isProposal ? 'fin' : 'hora_fin', end.value);
        link.href = url.toString();
      }
    }
    return valid;
  }
  table.addEventListener('input', event => {
    const section = event.target.closest('[data-seleccion-hueco]');
    if (section) updateSelection(section);
  });
  table.addEventListener('click', event => {
    const link = event.target.closest('[data-hueco-destino]');
    if (link && !updateSelection(link.parentElement.querySelector('[data-seleccion-hueco]'))) event.preventDefault();
    const abrirHueco = event.target.closest('[data-abrir-hueco]');
    if (abrirHueco) {
      const propuesta = abrirHueco.closest('.timeline-overlay-propuesta');
      const inicio = minutes(propuesta.dataset.inicio), fin = minutes(propuesta.dataset.fin);
      const hueco = Array.from(propuesta.closest('.timeline-track').querySelectorAll('summary.timeline-libre'))
        .find(summary => {
          const slot = summary.closest('[data-timeline-slot]');
          return minutes(slot.dataset.inicio) <= inicio && fin <= minutes(slot.dataset.fin)
            && summary.closest('details').querySelector('[data-seleccion-hueco]');
        });
      if (hueco) {
        event.preventDefault();
        requestAnimationFrame(() => { hueco.closest('details').open = true; });
      }
    }
  });

  function minuteAt(track, y) {
    const position = y - track.getBoundingClientRect().top;
    if (!scale.length) return NaN;
    if (position <= scale[0][1]) return scale[0][0];
    for (let i = 1; i < scale.length; i++) {
      const [endMinute, endPixel] = scale[i];
      const [startMinute, startPixel] = scale[i - 1];
      if (position <= endPixel) {
        return Math.round(startMinute + (endMinute - startMinute) * (position - startPixel) / (endPixel - startPixel));
      }
    }
    return scale[scale.length - 1][0];
  }
  let drag = null;
  let suppressClick = false;
  table.addEventListener('pointerdown', event => {
    let summary = event.target.closest('summary.timeline-libre');
    const propuesta = event.target.closest('.timeline-overlay-propuesta');
    if (!summary && propuesta) {
      summary = Array.from(propuesta.closest('.timeline-track').querySelectorAll('summary.timeline-libre'))
        .find(candidate => {
          const box = candidate.getBoundingClientRect();
          return event.clientY >= box.top && event.clientY < box.bottom
            && event.clientX >= box.left && event.clientX < box.right;
        });
    }
    if (!summary || event.pointerType !== 'mouse' || event.button !== 0 || !scale.length) return;
    const slot = summary.closest('[data-timeline-slot]');
    const details = summary.closest('details');
    if (!details.querySelector('[data-seleccion-hueco]')) return;
    drag = {
      pointerId: event.pointerId, slot, details, track: slot.closest('.timeline-track'),
      startY: event.clientY, startX: event.clientX, moved: false,
    };
  });
  window.addEventListener('pointermove', event => {
    if (!drag || drag.pointerId !== event.pointerId) return;
    if (!drag.moved && Math.hypot(event.clientY - drag.startY, event.clientX - drag.startX) < 6) return;
    drag.moved = true;
    const rect = drag.slot.getBoundingClientRect();
    const top = Math.max(rect.top, Math.min(rect.bottom, Math.min(drag.startY, event.clientY)));
    const bottom = Math.max(rect.top, Math.min(rect.bottom, Math.max(drag.startY, event.clientY)));
    if (!drag.preview) {
      drag.preview = document.createElement('span');
      drag.preview.className = 'timeline-seleccion-preview';
      drag.preview.setAttribute('aria-hidden', 'true');
      drag.slot.appendChild(drag.preview);
    }
    drag.preview.style.top = `${top - rect.top}px`;
    drag.preview.style.height = `${bottom - top}px`;
  });
  window.addEventListener('pointerup', event => {
    if (!drag || drag.pointerId !== event.pointerId) return;
    const selected = drag;
    drag = null;
    if (!selected.moved) return;
    selected.preview?.remove();
    const lower = minutes(selected.slot.dataset.inicio), upper = minutes(selected.slot.dataset.fin);
    const clamp = value => Math.max(lower, Math.min(upper, value));
    const first = clamp(minuteAt(selected.track, Math.min(selected.startY, event.clientY)));
    const last = clamp(minuteAt(selected.track, Math.max(selected.startY, event.clientY)));
    const section = selected.details.querySelector('[data-seleccion-hueco]');
    section.querySelector('[data-hueco-inicio]').value = asTime(first);
    section.querySelector('[data-hueco-fin]').value = asTime(last);
    updateSelection(section);
    suppressClick = true;
    window.setTimeout(() => { suppressClick = false; }, 300);
    selected.details.open = true;
  });
  window.addEventListener('pointercancel', () => {
    drag?.preview?.remove();
    drag = null;
  });
  document.addEventListener('click', event => {
    if (suppressClick) {
      event.preventDefault();
      event.stopImmediatePropagation();
      suppressClick = false;
    }
  }, true);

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

  const requested = new URLSearchParams(location.search).get('focus_bloque');
  const id = requested && /^\d+$/.test(requested) ? `bloque-${requested}` :
    (location.hash.startsWith('#bloque-') ? location.hash.slice(1) : '');
  const target = id && document.getElementById(id);
  if (target) requestAnimationFrame(() => {
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    target.scrollIntoView({behavior: reduced ? 'auto' : 'smooth', block:'center', inline:'center'});
    target.classList.add('grilla-bloque-ubicado');
    target.setAttribute('tabindex', '-1');
    target.focus({preventScroll: true});
    window.setTimeout(() => target.classList.remove('grilla-bloque-ubicado'), 5000);
  });
})();

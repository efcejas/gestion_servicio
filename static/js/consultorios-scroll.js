(() => {
  function iniciar(nav) {
    const contenedor = nav.parentElement;
    const ventana = contenedor.querySelector('[data-semana-scroll], .fc-view-harness');
    if (!ventana) return;

    const [anterior, siguiente] = nav.querySelectorAll('button');
    const barra = nav.querySelector('input');
    const calendario = ventana.classList.contains('fc-view-harness');

    function actualizar() {
      const max = Math.max(0, ventana.scrollWidth - ventana.clientWidth);
      const x = Math.max(0, Math.min(max, ventana.scrollLeft));
      nav.hidden = max === 0;
      barra.max = max;
      barra.value = x;
      barra.setAttribute('aria-valuetext', (max ? Math.round(100 * x / max) : 0) + '%');
      anterior.disabled = x < 0.5;
      siguiente.disabled = max - x < 0.5;
      nav.classList.toggle('hay-izquierda', !anterior.disabled);
      nav.classList.toggle('hay-derecha', !siguiente.disabled);
      if (calendario) ventana.style.setProperty('--semana-x', x + 'px');
    }

    function avanzar(sentido) {
      const dia = ventana.querySelector('.fc-col-header-cell, [data-timeline-day]');
      const paso = dia ? dia.offsetWidth : ventana.clientWidth / 2;
      ventana.scrollBy({
        left: sentido * paso,
        behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',
      });
      actualizar();
    }

    anterior.addEventListener('click', () => avanzar(-1));
    siguiente.addEventListener('click', () => avanzar(1));
    barra.addEventListener('input', () => {
      ventana.scrollLeft = barra.valueAsNumber;
      actualizar();
    });
    ventana.addEventListener('scroll', actualizar, { passive: true });

    // FullCalendar reemplaza la vista al alternar entre semana y día.
    const medidas = new ResizeObserver(actualizar);
    function observar() {
      medidas.disconnect();
      medidas.observe(ventana);
      if (ventana.firstElementChild) medidas.observe(ventana.firstElementChild);
      actualizar();
    }
    window.addEventListener('resize', actualizar);
    if (calendario) {
      ventana.addEventListener('vista-cambiada', observar);
    }
    observar();
  }

  document.addEventListener('DOMContentLoaded', () => {
    document.querySelectorAll('.semana-nav').forEach(iniciar);
  });
})();

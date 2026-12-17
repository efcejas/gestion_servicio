(() => {
  function iniciar(nav) {
    const contenedor = nav.parentElement;
    const ventana = contenedor.querySelector('[data-semana-scroll], .fc-view-harness');
    if (!ventana) return;

    const pista = nav.firstElementChild;
    const calendario = ventana.classList.contains('fc-view-harness');

    function sincronizar() {
      const max = ventana.scrollWidth - ventana.clientWidth;
      const x = ventana.scrollLeft;
      if (nav.scrollLeft !== x) nav.scrollLeft = x;
      nav.classList.toggle('hay-izquierda', x > 0.5);
      nav.classList.toggle('hay-derecha', x < max - 0.5);
      if (calendario) ventana.style.setProperty('--semana-x', x + 'px');
    }

    function actualizar() {
      nav.hidden = ventana.scrollWidth <= ventana.clientWidth;
      if (!nav.hidden) {
        // Igualar el recorrido de ambas barras, incluido el espacio de los bordes.
        nav.style.marginLeft = (ventana.getBoundingClientRect().left -
          contenedor.getBoundingClientRect().left + ventana.clientLeft) + 'px';
        nav.style.width = ventana.clientWidth + 'px';
        pista.style.width = ventana.scrollWidth + 'px';
      }
      sincronizar();
    }

    nav.addEventListener('scroll', () => {
      if (!nav.hidden && ventana.scrollLeft !== nav.scrollLeft) {
        ventana.scrollLeft = nav.scrollLeft;
        sincronizar();
      }
    }, { passive: true });
    ventana.addEventListener('scroll', sincronizar, { passive: true });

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

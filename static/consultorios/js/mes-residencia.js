(() => {
  const plan = document.querySelector('.co-plan');
  if (!plan) return;
  const selector = plan.querySelector('.co-elegir-mes');
  const elegido = selector.dataset.mes;
  const titulo = selector.querySelector('strong');
  const botones = selector.querySelectorAll('[data-paso]');
  const enlaces = selector.querySelectorAll('.co-meses a');

  function mostrarAnio(anio) {
    const valor = String(anio).padStart(4, '0');
    titulo.textContent = valor;
    botones.forEach(boton => {
      const siguiente = anio + Number(boton.dataset.paso);
      boton.disabled = siguiente < 1 || siguiente > 9999;
    });
    enlaces.forEach((enlace, indice) => {
      const mes = valor + '-' + String(indice + 1).padStart(2, '0');
      enlace.href = '?mes=' + mes;
      enlace.setAttribute('aria-label', enlace.dataset.nombre + ' ' + valor);
      if (mes === elegido) enlace.setAttribute('aria-current', 'date');
      else enlace.removeAttribute('aria-current');
    });
  }

  botones.forEach(boton => {
    boton.hidden = false;
    boton.addEventListener('click', () => mostrarAnio(Number(titulo.textContent) + Number(boton.dataset.paso)));
  });
  const restablecer = () => mostrarAnio(Number(elegido.slice(0, 4)));
  restablecer();
  selector.addEventListener('toggle', () => {
    if (!selector.open) restablecer();
  });
  function cerrarExternos(evento) {
    plan.querySelectorAll('details[open]').forEach(panel => {
      if (!panel.contains(evento.target)) panel.open = false;
    });
  }
  document.addEventListener('click', cerrarExternos);
  document.addEventListener('focusin', cerrarExternos);
  plan.addEventListener('keydown', evento => {
    if (evento.key !== 'Escape') return;
    const panel = plan.querySelector('details[open]');
    if (panel) {
      panel.open = false;
      panel.querySelector('summary').focus();
    }
  });
})();

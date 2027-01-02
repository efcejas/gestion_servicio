(() => {
    'use strict';
    const form = document.getElementById('revision-form');
    if (!form) return;
    const field = form.elements.puntuacion;
    const byId = id => document.getElementById(id);

    // El campo Django sigue siendo la única fuente del valor enviado.
    const grades = document.createElement('div');
    grades.className = 'rv-grades';
    grades.setAttribute('role', 'group');
    grades.setAttribute('aria-label', 'Puntaje opcional del 1 al 10');
    function paint() {
        for (const button of grades.children) {
            button.setAttribute('aria-pressed', String(button.value === field.value));
        }
    }
    for (let n = 1; n <= 10; n++) {
        const button = document.createElement('button');
        button.type = 'button';
        button.value = button.textContent = String(n);
        button.onclick = () => {
            field.value = button.value;
            field.dispatchEvent(new Event('change', { bubbles: true }));
        };
        grades.append(button);
    }
    const clear = document.createElement('button');
    clear.type = 'button';
    clear.textContent = 'Quitar nota';
    clear.className = 'rv-clear';
    clear.onclick = () => {
        field.value = '';
        field.dispatchEvent(new Event('change', { bubbles: true }));
    };
    field.before(clear, grades);
    field.hidden = true;
    field.addEventListener('change', paint);
    field.addEventListener('invalid', () => {
        field.closest('details').open = true;
        field.hidden = false;
    });
    window.addEventListener('pageshow', paint);
    paint();

    const dialog = byId('rv-dialog');
    const content = dialog.querySelector('div');
    byId('rv-preview').onclick = () => {
        content.replaceChildren();
        for (const text of [
            field.value ? 'Puntaje · ' + field.value + '/10' : 'Sin puntaje',
            form.elements.comentarios_generales.value || 'Sin comentarios',
        ]) {
            const paragraph = document.createElement('p');
            paragraph.textContent = text;
            content.append(paragraph);
        }
        for (const img of form.querySelectorAll('img[data-revision-image], #preview-imagenes-revisor-grid img')) {
            content.append(img.cloneNode());
        }
        dialog.showModal();
    };
    dialog.querySelector('button').onclick = () => dialog.close();
})();

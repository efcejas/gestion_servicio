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

    const panel = form.querySelector('.rv-editor');
    const expand = byId('rv-expand');
    expand.onclick = () => {
        const active = panel.classList.toggle('rv-expanded');
        expand.setAttribute('aria-pressed', String(active));
        expand.title = active ? 'Salir de pantalla completa' : 'Pantalla completa';
        expand.setAttribute('aria-label', expand.title);
        expand.firstElementChild.className = active ? 'fas fa-compress' : 'fas fa-expand';
        window.dispatchEvent(new Event('resize'));
    };
    document.addEventListener('keydown', event => {
        if (event.key === 'Escape' && !event.defaultPrevented && panel.classList.contains('rv-expanded')) {
            expand.click();
        }
    });

    function spacing(editor, id, attr, css) {
        const select = byId(id);
        const allowed = Array.from(select.options, opt => opt.value).filter(Boolean);
        editor.model.schema.extend('$block', { allowAttributes: attr });
        editor.conversion.for('dataDowncast').attributeToAttribute({
            model: attr,
            view: value => ({ key: 'style', value: { [css]: value } }),
        });
        // Las reglas globales de párrafo usan !important. Solo el editor usa variables.
        editor.conversion.for('editingDowncast').attributeToAttribute({
            model: attr,
            view: value => ({ key: 'style', value: { ['--rv-' + css]: value } }),
        });
        editor.conversion.for('upcast').attributeToAttribute({
            view: { key: 'style', value: { [css]: /.+/ } },
            model: {
                key: attr,
                value: el => allowed.includes(el.getStyle(css)) ? el.getStyle(css) : null,
            },
        });
        select.onchange = () => {
            editor.model.change(writer => {
                for (const block of editor.model.document.selection.getSelectedBlocks()) {
                    if (!editor.model.schema.checkAttribute(block, attr)) continue;
                    if (select.value) writer.setAttribute(attr, select.value, block);
                    else writer.removeAttribute(attr, block);
                }
            });
            editor.editing.view.focus();
        };
        editor.model.document.on('change', () => {
            const [block] = editor.model.document.selection.getSelectedBlocks();
            select.value = block?.getAttribute(attr) || '';
        });
    }

    window.configurarRevision = editor => {
        let zoom = 100;
        for (const button of panel.querySelectorAll('[data-zoom]')) {
            button.onclick = () => {
                const delta = Number(button.dataset.zoom);
                zoom = delta ? Math.max(70, Math.min(160, zoom + delta)) : 100;
                editor.ui.getEditableElement().style.zoom = zoom / 100;
                panel.querySelector('[data-zoom="0"]').textContent = zoom + '%';
            };
        }
        const tools = panel.querySelector('.rv-tools');
        if (!tools) return; // NetTerm conserva su editor de texto plano.
        const model = editor.model;
        const selection = model.document.selection;
        spacing(editor, 'rv-line', 'reviewLine', 'line-height');
        spacing(editor, 'rv-gap', 'reviewGap', 'margin-bottom');
        // La instancia ya hizo su primera conversión antes de conectar el formulario.
        const initial = editor.sourceElement?.defaultValue;
        if (model.document.version <= 1 && /(?:line-height|margin-bottom)\s*:/i.test(initial || '')) {
            editor.setData(initial);
        }
        tools.hidden = false;
        for (const button of tools.querySelectorAll('[data-style]')) {
            button.title = 'Aplicar a la selección o al párrafo actual';
            button.onmousedown = event => event.preventDefault();
            button.onclick = () => {
                const style = button.dataset.style;
                model.change(writer => {
                    if (selection.isCollapsed) {
                        const [block] = selection.getSelectedBlocks();
                        if (!block || !model.schema.checkChild(block, '$text')) return;
                        writer.setSelection(block, 'in');
                    }
                    for (const key of ['bold', 'italic', 'underline', 'strikethrough', 'subscript', 'superscript', 'fontBackgroundColor', 'fontColor']) {
                        if (selection.isCollapsed) writer.removeSelectionAttribute(key);
                        for (const range of selection.getRanges()) writer.removeAttribute(key, range);
                    }
                    const marks = { fontFamily: 'Arial', fontSize: style === 'title' ? '12pt' : '11pt' };
                    if (['title', 'tech', 'end'].includes(style)) marks.bold = true;
                    if (style === 'title') marks.underline = true;
                    for (const [key, value] of Object.entries(marks)) {
                        if (selection.isCollapsed) writer.setSelectionAttribute(key, value);
                        for (const range of model.schema.getValidRanges(selection.getRanges(), key)) {
                            writer.setAttribute(key, value, range);
                        }
                    }
                });
                editor.editing.view.focus();
            };
        }
        const size = byId('rv-size');
        const family = byId('rv-family');
        for (const name of editor.config.get('fontFamily.options')) {
            if (name !== 'default') family.add(new Option(name, name));
        }
        function reflectFont() {
            const name = (editor.commands.get('fontFamily').value || 'Arial').split(',')[0].replace(/['"]/g, '');
            if (!Array.from(family.options).some(opt => opt.value === name)) family.add(new Option(name, name));
            family.value = name;
            const current = editor.commands.get('fontSize').value || '11pt';
            size.value = Math.round(parseFloat(current) * (String(current).endsWith('px') ? 0.75 : 1)) || 11;
        }
        function resize(n) {
            if (Number.isInteger(n) && n >= 6 && n <= 96) editor.execute('fontSize', { value: n + 'pt' });
            reflectFont();
            editor.editing.view.focus();
        }
        for (const button of tools.querySelectorAll('[data-size]')) {
            button.onclick = () => resize(Number(size.value) + Number(button.dataset.size));
        }
        size.onchange = () => resize(Number(size.value));
        size.onkeydown = event => {
            if (event.key === 'Enter') {
                event.preventDefault();
                size.blur();
            }
        };
        family.onchange = () => {
            editor.execute('fontFamily', { value: family.value });
            editor.editing.view.focus();
        };
        for (const key of ['fontFamily', 'fontSize']) editor.commands.get(key).on('change:value', () => queueMicrotask(reflectFont));
        reflectFont();
        const source = editor.plugins.get('SourceEditing');
        source.on('change:isSourceEditingMode', () => {
            tools.hidden = source.isSourceEditingMode;
        });
    };
})();

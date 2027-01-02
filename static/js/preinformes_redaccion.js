(() => {
    const form = document.getElementById('author-form');
    form.addEventListener('invalid', event => {
        const group = event.target.closest('details');
        if (group) group.open = true;
    }, true);

    const search = document.getElementById('author-search');
    const select = document.getElementById('id_plantilla');
    if (!search || !select) return; // En edición la plantilla es de solo lectura.
    const normalize = value => value.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    function filterOptions() {
        const term = normalize(search.value.trim());
        for (const option of select.options) {
            option.hidden = !!option.value && !normalize(option.text).includes(term);
        }
    }
    function refresh() {
        search.disabled = select.disabled || select.options.length < 2;
        search.value = '';
        filterOptions();
    }
    search.addEventListener('input', filterOptions);
    search.addEventListener('keydown', event => {
        if (event.key === 'Enter') {
            event.preventDefault();
            select.focus();
        }
    });
    new MutationObserver(refresh).observe(select, { childList: true, attributeFilter: ['disabled'] });
    refresh();
})();

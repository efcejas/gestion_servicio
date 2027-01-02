// Copia el contenido actual del revisor sin esperar ni forzar un autoguardado.
(function () {
    'use strict';
    const tags = new Set('p br div h1 h2 h3 h4 h5 h6 strong b i em u s del sub sup span ol ul li'.split(' '));
    const sizes = [24, 20, 18, 16, 14, 12];

    function exportar(html) {
        const plantilla = document.createElement('template');
        plantilla.innerHTML = html;
        const raiz = document.createElement('div');
        raiz.style.cssText = 'font-family:Arial,sans-serif;font-size:11pt;line-height:1.4;font-weight:400;color:#000';

        function agregar(nodo, padre) {
            if (nodo.nodeType === Node.TEXT_NODE) {
                padre.append(nodo.textContent);
                return;
            }
            if (nodo.nodeType !== Node.ELEMENT_NODE ||
                nodo.matches('script,style,iframe,object,svg,math,template')) return;
            const tag = nodo.localName;
            const destino = tags.has(tag) ? document.createElement(tag) : padre;
            if (destino !== padre) {
                // Estilos en línea para destinos que no reciben la hoja de estilos del editor.
                if (/^(p|div|h[1-6]|ul|ol|li)$/.test(tag)) {
                    destino.style.fontWeight = '400';
                    destino.style.marginTop = '0';
                    destino.style.marginBottom = '0';
                }
                if (/^h[1-6]$/.test(tag)) {
                    destino.style.fontSize = sizes[Number(tag[1]) - 1] + 'px';
                }
                if (tag === 'strong' || tag === 'b') destino.style.fontWeight = 'bold';
                if (tag === 'i' || tag === 'em') destino.style.fontStyle = 'italic';
                if (tag === 'u') destino.style.textDecoration = 'underline';
                if (tag === 's' || tag === 'del') destino.style.textDecoration = 'line-through';
                for (const prop of ['fontSize', 'color', 'fontWeight', 'fontStyle',
                                    'fontFamily', 'backgroundColor', 'textAlign', 'lineHeight',
                                    'marginBottom', 'textDecorationLine', 'marginLeft', 'paddingLeft', 'listStyleType']) {
                    if (nodo.style[prop]) destino.style[prop] = nodo.style[prop];
                }
                if (tag === 'ol' && nodo.hasAttribute('start')) destino.start = nodo.start;
                padre.append(destino);
            }
            for (const hijo of nodo.childNodes) agregar(hijo, destino);
        }
        for (const nodo of plantilla.content.childNodes) agregar(nodo, raiz);
        const texto = raiz.cloneNode(true);
        for (const bloque of texto.querySelectorAll('p,div,h1,h2,h3,h4,h5,h6,li,br')) {
            bloque.after('\n');
        }
        return { html: raiz.outerHTML, texto: texto.textContent.replace(/\u00a0/g, ' ').replace(/^ +$/gm, '').trim() };
    }

    function copiaAlternativa(datos) {
        let escrito = false;
        function copiar(evento) {
            if (!evento.clipboardData) return;
            evento.preventDefault();
            evento.stopImmediatePropagation();
            evento.clipboardData.setData('text/plain', datos.texto);
            evento.clipboardData.setData('text/html', datos.html);
            escrito = true;
        }
        document.addEventListener('copy', copiar, true);
        try {
            return document.execCommand('copy') && escrito;
        } finally {
            document.removeEventListener('copy', copiar, true);
        }
    }

    window.copiarRevisionEges = async function (editor, notificar) {
        try {
            const datos = exportar(editor.getData());
            if (!datos.texto) {
                notificar('El informe está vacío. No se copió nada.', 'error');
                return false;
            }
            try {
                await navigator.clipboard.write([new ClipboardItem({
                    'text/html': new Blob([datos.html], { type: 'text/html' }),
                    'text/plain': new Blob([datos.texto], { type: 'text/plain' }),
                })]);
            } catch (error) {
                if (!copiaAlternativa(datos)) throw error;
            }
            notificar('Informe copiado con formato. Pegalo con Ctrl + V.', 'success');
            return true;
        } catch {
            notificar('No se pudo copiar el informe con formato. Revisá el permiso del portapapeles.', 'error');
            return false;
        }
    };
})();

// Verifica el controlador de selección e importes del template real.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const script = fs.readFileSync(path.join(__dirname, '../templates/liquidacion/circuito_consolidado.html'), 'utf8')
    .match(/<script>([\s\S]*?)<\/script>/)[1];

function elemento(datos = {}) {
    return Object.assign({checked: false, disabled: false, dataset: {}, listeners: {},
        addEventListener(evento, fn) { this.listeners[evento] = fn; },
        emitir(evento) {
            const ev = {prevenido: false, preventDefault() { this.prevenido = true; }};
            this.listeners[evento]?.(ev); return ev;
        }}, datos);
}

function escenario({sinFormulario = false} = {}) {
    const controles = [elemento({dataset: {actual:'1000.00', propuesto:'500.00'}}),
                      elemento({dataset: {actual:'2000.00', propuesto:'2000.00'}})];
    const ids = Object.fromEntries(['firmas-economia', 'aplicar-economia', 'contador-economia',
        'total-seleccion-economia', 'seleccionar-economia', 'datos-firmas-economia'].map(id => [id, elemento()]));
    ids['datos-firmas-economia'].textContent = '{"1":"firma-sintetica"}';
    const form = elemento({querySelectorAll: () => controles});
    const preguntas = [];
    const contexto = {document: {getElementById: id => id === 'confirmar-economia' ?
        (sinFormulario ? null : form) : ids[id]}, window: {confirm: texto => { preguntas.push(texto); return true; }}};
    vm.runInNewContext(script, contexto);
    return {controles, ids, form, preguntas};
}

test('seleccionar la página muestra sólo los importes seleccionados y exige confirmación', () => {
    const s = escenario();
    assert.equal(s.ids['aplicar-economia'].disabled, true);
    s.ids['seleccionar-economia'].emitir('click');
    assert.equal(s.ids['contador-economia'].textContent, '2 seleccionados');
    assert.match(s.ids['total-seleccion-economia'].textContent, /3\.000,00.*2\.500,00/);
    assert.equal(s.ids['firmas-economia'].value, '{"1":"firma-sintetica"}');
    assert.equal(s.form.emitir('submit').prevenido, false);
    assert.match(s.preguntas[0], /2 registros.*3\.000,00.*2\.500,00/);
    s.controles[1].checked = false; s.controles[1].emitir('change');
    assert.match(s.ids['total-seleccion-economia'].textContent, /1\.000,00.*500,00/);
});

test('sin selección no permite enviar ni pregunta por una aplicación vacía', () => {
    const s = escenario();
    assert.equal(s.form.emitir('submit').prevenido, true);
    assert.deepEqual(s.preguntas, []);
});

test('el resumen de cierre no necesita el formulario económico', () => {
    assert.doesNotThrow(() => escenario({sinFormulario:true}));
});

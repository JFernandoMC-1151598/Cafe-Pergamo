/**
 * Café Pérgamo - Información al pasar el cursor (o enfocar con el teclado) sobre las
 * barras de "Trazabilidad de mi producción" en Mis Fincas.
 * Cada elemento con data-tip="Título\nlínea\nlínea" muestra una burbuja; el texto se
 * inserta con textContent, nunca como HTML.
 */
(function () {
    'use strict';

    var raiz = document.getElementById('trazabilidad-produccion');
    if (!raiz) { return; }

    var burbuja = document.createElement('div');
    burbuja.className = 'tz-tip';
    burbuja.setAttribute('role', 'status');
    document.body.appendChild(burbuja);

    function escribir(texto) {
        burbuja.textContent = '';
        texto.split('\n').forEach(function (linea, i) {
            var fila = document.createElement('div');
            fila.className = i === 0 ? 'tz-tip-titulo' : 'tz-tip-linea';
            fila.textContent = linea;
            burbuja.appendChild(fila);
        });
    }

    function mostrar(el, x, y) {
        escribir(el.getAttribute('data-tip') || '');
        burbuja.classList.add('tz-tip-visible');
        var ancho = burbuja.offsetWidth;
        var alto = burbuja.offsetHeight;
        var izquierda = Math.min(window.innerWidth - ancho - 8, Math.max(8, x + 14));
        var arriba = y - alto - 12;
        if (arriba < 8) { arriba = y + 18; }
        burbuja.style.left = izquierda + 'px';
        burbuja.style.top = arriba + 'px';
    }

    function ocultar() { burbuja.classList.remove('tz-tip-visible'); }

    raiz.querySelectorAll('[data-tip]').forEach(function (el) {
        el.addEventListener('pointermove', function (e) { mostrar(el, e.clientX, e.clientY); });
        el.addEventListener('pointerenter', function (e) { mostrar(el, e.clientX, e.clientY); });
        el.addEventListener('pointerleave', ocultar);
        el.addEventListener('focus', function () {
            var caja = el.getBoundingClientRect();
            mostrar(el, caja.left + caja.width / 2, caja.top);
        });
        el.addEventListener('blur', ocultar);
    });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape') { ocultar(); } });
})();

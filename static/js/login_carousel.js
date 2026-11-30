/**
 * Café Pérgamo - Carrusel del panel ilustrado del inicio de sesión.
 * Sin dependencias: alterna diapositivas con botones, puntos y avance
 * automático (se desactiva si el usuario prefiere menos movimiento).
 */
document.addEventListener('DOMContentLoaded', function () {
    const root = document.querySelector('[data-login-carousel]');
    if (!root) return;

    const slides = Array.from(root.querySelectorAll('[data-slide]'));
    const dotsBox = root.querySelector('.login-dots');
    const prevBtn = root.querySelector('[data-carousel-prev]');
    const nextBtn = root.querySelector('[data-carousel-next]');
    if (slides.length < 2) return;

    const INTERVALO_MS = 6000;
    const reducirMovimiento = window.matchMedia &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    let actual = 0;
    let temporizador = null;

    const dots = slides.map(function (_, i) {
        const dot = document.createElement('button');
        dot.type = 'button';
        dot.className = 'login-dot';
        dot.setAttribute('role', 'tab');
        dot.setAttribute('aria-label', 'Ir a la diapositiva ' + (i + 1));
        dot.addEventListener('click', function () { mostrar(i, true); });
        if (dotsBox) dotsBox.appendChild(dot);
        return dot;
    });

    function mostrar(indice, reiniciar) {
        actual = (indice + slides.length) % slides.length;
        slides.forEach(function (slide, i) {
            const activa = i === actual;
            slide.classList.toggle('is-active', activa);
            slide.setAttribute('aria-hidden', activa ? 'false' : 'true');
        });
        dots.forEach(function (dot, i) {
            dot.classList.toggle('is-active', i === actual);
            dot.setAttribute('aria-selected', i === actual ? 'true' : 'false');
        });
        if (reiniciar) iniciarAuto();
    }

    function detenerAuto() {
        if (temporizador) {
            window.clearInterval(temporizador);
            temporizador = null;
        }
    }

    function iniciarAuto() {
        detenerAuto();
        if (reducirMovimiento) return;
        temporizador = window.setInterval(function () { mostrar(actual + 1, false); }, INTERVALO_MS);
    }

    if (prevBtn) prevBtn.addEventListener('click', function () { mostrar(actual - 1, true); });
    if (nextBtn) nextBtn.addEventListener('click', function () { mostrar(actual + 1, true); });
    root.addEventListener('mouseenter', detenerAuto);
    root.addEventListener('mouseleave', iniciarAuto);
    root.addEventListener('focusin', detenerAuto);
    root.addEventListener('focusout', iniciarAuto);

    mostrar(0, false);
    iniciarAuto();
});

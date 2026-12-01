/**
 * Café Pérgamo - Scripts Globales (main.js)
 * Manejo de sesión, limpieza de tokens y utilidades comunes.
 */
document.addEventListener('DOMContentLoaded', function () {
    // 1. Manejo del formulario de cierre de sesión (Logout seguro)
    const logoutForm = document.getElementById('logoutForm');
    if (logoutForm) {
        logoutForm.addEventListener('submit', function () {
            // Limpiar tokens JWT del almacenamiento local y de sesión en el cliente
            try {
                localStorage.removeItem('access_token');
                localStorage.removeItem('refresh_token');
                localStorage.removeItem('accessToken');
                localStorage.removeItem('refreshToken');
                sessionStorage.clear();
            } catch (err) {
                console.warn('Error al limpiar almacenamiento local:', err);
            }
        });
    }

    // 2. Modales de Bootstrap siempre colgados de <body>.
    // El fondo oscuro (.modal-backdrop) se agrega al <body>. Si el modal queda dentro de un
    // contenedor con z-index propio (p. ej. .pg-main), ese contenedor crea su propio contexto
    // de apilamiento y el fondo se pinta ENCIMA del modal: la pantalla queda oscura y los
    // botones no responden. Moverlo a <body> lo deja por encima del fondo.
    document.querySelectorAll('.modal').forEach(function (modal) {
        if (modal.parentElement !== document.body && !modal.closest('form')) {
            document.body.appendChild(modal);
        }
    });
});

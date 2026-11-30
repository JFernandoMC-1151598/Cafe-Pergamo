"""
Limitación de peticiones para los canales públicos de consulta de lotes
(ficha digital, escaneo de QR y detalle por API).

Sin sesión cualquiera puede probar identificadores uno tras otro; este
decorador frena ese barrido y evita que cada consulta anónima llene la
bitácora de auditoría sin límite. Usa la caché de Django (por proceso),
así que es una barrera de contención y no un contador exacto entre workers.

El límite se configura con `CONSULTA_PUBLICA_LIMITE_POR_MINUTO` (0 lo apaga;
las pruebas automáticas lo apagan por defecto).
"""
import time
from functools import wraps

from django.conf import settings
from django.core.cache import cache
from django.http import HttpResponse, JsonResponse

LIMITE_POR_DEFECTO = 60


def obtener_ip_cliente(request) -> str:
    """
    IP del cliente. Detrás del proxy de Render solo es confiable la ÚLTIMA
    entrada de X-Forwarded-For (la que agrega el propio proxy); las anteriores
    las puede escribir el cliente para evadir el límite.
    """
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        ultimo = forwarded.split(",")[-1].strip()
        if ultimo:
            return ultimo
    return request.META.get("REMOTE_ADDR") or "desconocida"


def limitar_consultas_publicas(vista):
    @wraps(vista)
    def envoltura(request, *args, **kwargs):
        limite = getattr(settings, "CONSULTA_PUBLICA_LIMITE_POR_MINUTO", LIMITE_POR_DEFECTO)
        if limite and limite > 0:
            ventana = int(time.time() // 60)
            clave = f"rl:consulta_publica:{obtener_ip_cliente(request)}:{ventana}"
            cache.add(clave, 0, timeout=90)
            try:
                total = cache.incr(clave)
            except ValueError:
                cache.set(clave, 1, timeout=90)
                total = 1
            if total > limite:
                segundos = 60 - int(time.time() % 60)
                mensaje = "Demasiadas consultas en poco tiempo. Intente de nuevo en un minuto."
                if request.path.startswith("/fincas/api/") or "/api/" in request.path:
                    respuesta = JsonResponse({"error": mensaje}, status=429)
                else:
                    respuesta = HttpResponse(mensaje, status=429, content_type="text/plain; charset=utf-8")
                respuesta["Retry-After"] = str(segundos)
                return respuesta
        return vista(request, *args, **kwargs)

    return envoltura

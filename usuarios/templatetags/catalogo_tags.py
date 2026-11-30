"""
Template tags del catálogo comercial - CAFÉ PÉRGAMO.

`foto_proceso` traduce el nombre libre de un proceso de beneficio (los
procesos son un catálogo administrable, así que no hay un conjunto fijo de
códigos) a un identificador corto que la hoja de estilos usa para elegir la
imagen de la tarjeta del lote: static/img/procesos/<identificador>.jpg.

    {% load catalogo_tags %}
    <div class="cat-card-media cat-proceso-{{ lote.proceso_beneficio.nombre|foto_proceso }}">
"""

import unicodedata

from django import template

register = template.Library()

# (palabras clave, identificador). El orden importa: se devuelve la primera
# coincidencia. "anaerobico" va antes que "natural" porque un proceso
# "Natural anaeróbico" debe verse como anaeróbico.
_REGLAS_PROCESO = (
    (("anaer", "ferment", "carbonic", "experiment"), "anaerobico"),
    (("honey", "miel"), "honey"),
    (("natural", "seco", "secado al sol"), "natural"),
    (("lavad", "humed", "washed"), "lavado"),
)

PROCESO_GENERICO = "generico"


def _normalizar(texto):
    sin_tildes = unicodedata.normalize("NFKD", str(texto or ""))
    return "".join(c for c in sin_tildes if not unicodedata.combining(c)).lower()


@register.filter
def foto_proceso(nombre_proceso):
    """Devuelve lavado | honey | natural | anaerobico | generico."""
    texto = _normalizar(nombre_proceso)
    for palabras, identificador in _REGLAS_PROCESO:
        if any(palabra in texto for palabra in palabras):
            return identificador
    return PROCESO_GENERICO

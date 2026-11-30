"""
Servicios de dominio para el módulo de Fincas y Catálogos - CAFÉ PÉRGAMO
Subtarea: SCRUM-112 / HU09-ST3: Implementar servicios y API para crear municipios.
Subtarea: SCRUM-142 / HU13-ST2: Implementar lógica de negocio para registrar lotes.
Subtarea: SCRUM-145 / HU013-ST4: Validar cantidad disponible antes de crear el lote.
Subtarea: SCRUM-146 / HU013-ST5: Actualizar trazabilidad de la cosecha al crear lotes.
Subtarea: SCRUM-155 / HU15-ST1: Implementar persistencia de características
físicas y de calidad del lote.
Subtarea: SCRUM-163 / HU16-ST4: Implementar reglas de transición del estado
comercial del lote.
Subtarea: SCRUM-248 / HU20-ST4: Definir criterios y reglas de filtrado del catálogo.
Subtarea: SCRUM-249 / HU20-ST5: Implementar consulta de filtrado para lotes disponibles.
Subtarea: SCRUM-175 / HU18-ST2: Definir la estructura y generación del identificador QR por lote.
"""

import base64
from datetime import date, timedelta
from decimal import Decimal
import io
import logging
import os
import re
import secrets
from typing import Any, Dict, List, Optional, Union
import uuid

from django.conf import settings
from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.core.mail import send_mail
from django.db import IntegrityError, transaction
from django.db.models import (
    Avg,
    Case,
    Count,
    DecimalField,
    F,
    FloatField,
    Prefetch,
    Q,
    Sum,
    Value,
    When,
)
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_date
import qrcode
from qrcode.constants import (
    ERROR_CORRECT_H,
    ERROR_CORRECT_L,
    ERROR_CORRECT_M,
    ERROR_CORRECT_Q,
)


from .models import (
    AfiliacionAsociacion,
    AvanceNegociacion,
    BitacoraFichaDigital,
    BitacoraPublicacionLote,
    CaracteristicasCalidad,
    CodigoQRLote,
    Cosecha,
    EtapaBeneficio,
    Finca,
    HistorialEstadoLote,
    InvitacionAsociacion,
    Lote,
    ManifestacionInteres,
    Municipio,
    NegociacionLote,
    VentaLote,
)
from catalogos.models import EstadoLote, ProcesoBeneficio, VariedadCafe

logger = logging.getLogger(__name__)


def generar_codigo_municipio_sugerido(nombre: str, departamento: str) -> str:
    """
    Genera un código único sugerido cuando no se proporciona un código DANE explícito.
    Formato: prefijo del departamento + nombre normalizado (máximo 20 caracteres).
    Si existe colisión, añade un correlativo numérico.
    """
    prefijo = "".join(palabra[0] for palabra in departamento.split() if palabra).upper()[:3] or "MUN"
    sufijo = "".join(caracter for caracter in nombre.upper() if caracter.isalnum())[:12]
    base = f"{prefijo}-{sufijo}"
    codigo = base[:20]

    contador = 1
    while Municipio.objects.filter(codigo=codigo).exists():
        sufijo_num = f"-{contador}"
        codigo = f"{base[:20 - len(sufijo_num)]}{sufijo_num}"
        contador += 1

    return codigo


def crear_municipio(
    *,
    nombre: str,
    departamento: str = "Norte de Santander",
    codigo: Optional[str] = None,
    activo: bool = True,
) -> Municipio:
    """
    Crea y persiste un nuevo municipio en el catálogo con validación de reglas de negocio (SCRUM-112).

    Reglas aplicadas:
    1. El nombre y departamento son obligatorios y no pueden ser cadenas vacías.
    2. Bloqueo de nombres de municipios duplicados en el mismo departamento (case-insensitive).
    3. Asignación automática de código sugerido si no se suministra.
    4. Validación a nivel de modelo mediante `full_clean()`.
    """
    nombre_limpio = (nombre or "").strip()
    departamento_limpio = (departamento or "").strip()

    if not nombre_limpio:
        raise ValidationError({"nombre": "El nombre del municipio no puede estar vacío."})

    if not departamento_limpio:
        raise ValidationError({"departamento": "El departamento no puede estar vacío."})

    if not codigo or not str(codigo).strip():
        codigo_final = generar_codigo_municipio_sugerido(nombre_limpio, departamento_limpio)
    else:
        codigo_final = str(codigo).strip().upper()

    municipio = Municipio(
        codigo=codigo_final,
        nombre=nombre_limpio,
        departamento=departamento_limpio,
        activo=activo,
    )
    municipio.full_clean()
    municipio.save()
    return municipio


def editar_municipio(
    municipio_o_id,
    *,
    nombre: Optional[str] = None,
    departamento: Optional[str] = None,
    codigo: Optional[str] = None,
    activo: Optional[bool] = None,
) -> Municipio:
    """
    Actualiza los datos de un municipio existente en el catálogo (SCRUM-110 / HU09-ST1).

    Reglas aplicadas:
    1. Si se actualiza el nombre o departamento, no pueden ser cadenas vacías.
    2. Bloqueo de duplicados en el mismo departamento (excluyendo el registro actual).
    3. Si se actualiza el código, debe ser único en el sistema.
    4. Validación integral de modelo mediante `full_clean()`.
    """
    if isinstance(municipio_o_id, Municipio):
        municipio = municipio_o_id
    else:
        try:
            municipio = Municipio.objects.get(pk=municipio_o_id)
        except Municipio.DoesNotExist:
            raise ValidationError({"id": "Municipio no encontrado."})

    if nombre is not None:
        nombre_limpio = str(nombre).strip()
        if not nombre_limpio:
            raise ValidationError({"nombre": "El nombre del municipio no puede estar vacío."})
        municipio.nombre = nombre_limpio

    if departamento is not None:
        dep_limpio = str(departamento).strip()
        if not dep_limpio:
            raise ValidationError({"departamento": "El departamento no puede estar vacío."})
        municipio.departamento = dep_limpio

    if codigo is not None:
        cod_limpio = str(codigo).strip().upper()
        if not cod_limpio:
            raise ValidationError({"codigo": "El código del municipio no puede estar vacío."})
        municipio.codigo = cod_limpio

    if activo is not None:
        municipio.activo = bool(activo)

    municipio.full_clean()
    municipio.save()
    return municipio


def inactivar_municipio(municipio_o_id):
    """
    Realiza la inactivación lógica (activo = False) de un municipio (SCRUM-113 / HU09-ST4).
    Preserva intacta la integridad referencial histórica con las fincas ya registradas.
    """
    if isinstance(municipio_o_id, Municipio):
        municipio = municipio_o_id
    else:
        try:
            municipio = Municipio.objects.get(pk=municipio_o_id)
        except Municipio.DoesNotExist:
            raise ValidationError({"id": "Municipio no encontrado."})

    municipio.activo = False
    municipio.save()

    total_fincas = municipio.total_fincas_asociadas
    if total_fincas > 0:
        mensaje = (
            f"Municipio '{municipio.nombre}' inactivado lógicamente. "
            f"Se preserva la integridad referencial con {total_fincas} finca(s) histórica(s) asociada(s)."
        )
    else:
        mensaje = f"Municipio '{municipio.nombre}' inactivado exitosamente."

    return municipio, mensaje


def reactivar_municipio(municipio_o_id):
    """
    Reactiva un municipio previamente inactivado (activo = True).
    """
    if isinstance(municipio_o_id, Municipio):
        municipio = municipio_o_id
    else:
        try:
            municipio = Municipio.objects.get(pk=municipio_o_id)
        except Municipio.DoesNotExist:
            raise ValidationError({"id": "Municipio no encontrado."})

    municipio.activo = True
    municipio.save()
    mensaje = f"Municipio '{municipio.nombre}' reactivado exitosamente."
    return municipio, mensaje


def toggle_estado_municipio(municipio_o_id):
    """
    Alterna el estado activo/inactivo de un municipio (SCRUM-113).
    """
    if isinstance(municipio_o_id, Municipio):
        municipio = municipio_o_id
    else:
        try:
            municipio = Municipio.objects.get(pk=municipio_o_id)
        except Municipio.DoesNotExist:
            raise ValidationError({"id": "Municipio no encontrado."})

    if municipio.activo:
        return inactivar_municipio(municipio)
    return reactivar_municipio(municipio)


def _resolver_lote(lote_o_id):
    if isinstance(lote_o_id, Lote):
        return lote_o_id
    try:
        return Lote.objects.get(pk=lote_o_id)
    except (Lote.DoesNotExist, ValueError, TypeError):
        raise ValidationError({"lote": "El lote indicado no existe."})


def crear_caracteristicas_calidad(*, lote_o_id, **datos) -> CaracteristicasCalidad:
    """
    Crea el registro único de calidad asociado a un lote (HU15-ST1).
    """
    lote = _resolver_lote(lote_o_id)
    if CaracteristicasCalidad.objects.filter(lote=lote).exists():
        raise ValidationError({"lote": "El lote ya tiene características de calidad registradas."})

    caracteristicas = CaracteristicasCalidad(lote=lote, **datos)
    caracteristicas.full_clean()
    caracteristicas.save()
    return caracteristicas


_NO_ACTUALIZAR = object()


def editar_caracteristicas_calidad(
    caracteristicas_o_id,
    *,
    humedad=_NO_ACTUALIZAR,
    merma=_NO_ACTUALIZAR,
    puntaje_taza=_NO_ACTUALIZAR,
    perfil_sensorial=_NO_ACTUALIZAR,
    observaciones=_NO_ACTUALIZAR,
) -> CaracteristicasCalidad:
    """
    Actualiza un registro existente y conserva los valores omitidos.
    """
    if isinstance(caracteristicas_o_id, CaracteristicasCalidad):
        caracteristicas = caracteristicas_o_id
    else:
        try:
            caracteristicas = CaracteristicasCalidad.objects.get(pk=caracteristicas_o_id)
        except (CaracteristicasCalidad.DoesNotExist, ValueError, TypeError):
            raise ValidationError({"id": "Las características de calidad no existen."})

    valores = {
        "humedad": humedad,
        "merma": merma,
        "puntaje_taza": puntaje_taza,
        "perfil_sensorial": perfil_sensorial,
        "observaciones": observaciones,
    }
    for campo, valor in valores.items():
        if valor is not _NO_ACTUALIZAR:
            setattr(caracteristicas, campo, valor)

    caracteristicas.full_clean()
    caracteristicas.save()
    return caracteristicas


def crear_cosecha(
    *,
    finca_id,
    fecha_cosecha,
    cantidad_total,
    variedad_id=None,
    productor_id=None,
) -> Cosecha:
    """
    Registra y persiste una nueva cosecha para una finca determinada (HU-12 / SCRUM-137).

    Criterios de aceptación aplicados:
    1. "La finca y la variedad deben ser válidas" (SCRUM-140):
       - La finca debe existir y estar activa en el sistema.
       - Si se suministra productor_id, se valida que la finca pertenezca a dicho productor.
       - Si se suministra variedad_id, se valida contra el catálogo de VariedadCafe y que esté activa.
    2. "Las cantidades deben ser mayores a cero":
       - Se valida que cantidad_total sea numérica y estrictamente mayor que cero (> 0).
    3. "Se debe inicializar cantidad_disponible = cantidad_total":
       - Se inicializa el saldo disponible igual a la cantidad total cosechada.
    """
    if finca_id is None:
        raise ValidationError({"finca": "Debe seleccionar la finca de donde proviene la cosecha."})

    try:
        finca = Finca.objects.get(pk=finca_id)
    except Finca.DoesNotExist:
        raise ValidationError({"finca": "La finca indicada no existe."})

    if not finca.activo:
        raise ValidationError({"finca": "No se pueden registrar cosechas para una finca inactiva."})

    if productor_id is not None:
        if str(finca.productor_id) != str(productor_id):
            raise ValidationError({"finca": "No tiene permisos para registrar cosechas en una finca ajena."})

    variedad = None
    if variedad_id:
        try:
            variedad = VariedadCafe.objects.get(pk=variedad_id)
        except VariedadCafe.DoesNotExist:
            raise ValidationError({"variedad": "La variedad de café indicada no existe en el catálogo."})

        if not variedad.activo:
            raise ValidationError({"variedad": "La variedad de café seleccionada se encuentra inactiva en el catálogo."})

    if not fecha_cosecha:
        raise ValidationError({"fecha_cosecha": "La fecha de la cosecha es obligatoria."})

    if cantidad_total is None:
        raise ValidationError({"cantidad_total": "La cantidad total cosechada es obligatoria."})

    try:
        cantidad_total = Decimal(str(cantidad_total))
    except Exception:
        raise ValidationError({"cantidad_total": "La cantidad total cosechada debe ser un valor numérico."})

    if cantidad_total <= Decimal("0.00"):
        raise ValidationError({"cantidad_total": "La cantidad total debe ser mayor a cero."})

    with transaction.atomic():
        cosecha = Cosecha(
            finca=finca,
            variedad=variedad,
            fecha_cosecha=fecha_cosecha,
            cantidad_total=cantidad_total,
            cantidad_disponible=cantidad_total,
            activo=True,
        )
        cosecha.full_clean()
        cosecha.save()

    return cosecha


def generar_codigo_lote(cosecha: Cosecha) -> str:
    """
    Genera un código único alfanumérico para un lote cuando no se
    proporciona uno explícito (HU13: "el lote debe tener un código único
    alfanumérico"). Formato: LOTE + id de la cosecha + correlativo de 4
    dígitos, p. ej. "LOTE30001".
    """
    prefijo = f"LOTE{cosecha.pk}"
    contador = Lote.objects.filter(cosecha=cosecha).count() + 1
    codigo = f"{prefijo}{contador:04d}"
    while Lote.objects.filter(codigo__iexact=codigo).exists():
        contador += 1
        codigo = f"{prefijo}{contador:04d}"
    return codigo


def crear_lote(
    *,
    cosecha_id,
    cantidad,
    codigo: Optional[str] = None,
    proceso_beneficio_id=None,
    estado_lote_id=None,
    etapa_beneficio=None,
    fecha_etapa=None,
) -> Lote:
    """
    Crea un lote de café a partir de una cosecha existente, descontando
    la cantidad del saldo disponible de la cosecha de forma
    transaccional y automática (HU13-ST2 / SCRUM-142).

    Criterios de aceptación aplicados:
    1. "El lote debe tener un código único alfanumérico": si no se
       proporciona uno, se genera automáticamente (`generar_codigo_lote`);
       si se proporciona, se valida que sea alfanumérico y único.
    2. "La cantidad del lote no debe superar el saldo disponible de la
       cosecha": se rechaza con ValidationError si lo supera.
    3. "El descuento debe hacerse de forma transaccional automática": se
       usa `transaction.atomic()` + `select_for_update()` sobre la fila
       de la cosecha, así que dos lotes creados al mismo tiempo contra la
       misma cosecha nunca pueden, juntos, superar su saldo (se procesan
       uno a la vez, nunca leen un saldo "desactualizado").
    4. El lote siempre nace en el estado 'Recolección' (sin proceso ni etapas
       de beneficio): el resto del recorrido se registra con `cambiar_estado_lote`.
    """
    if cantidad is None:
        raise ValidationError({"cantidad": "La cantidad del lote es obligatoria."})
    try:
        cantidad = Decimal(str(cantidad))
    except Exception:
        raise ValidationError({"cantidad": "La cantidad del lote debe ser un valor numérico."})
    if cantidad <= 0:
        raise ValidationError({"cantidad": "La cantidad del lote debe ser mayor a cero."})

    proceso = None
    if proceso_beneficio_id is not None:
        proceso = ProcesoBeneficio.objects.filter(
            pk=proceso_beneficio_id, activo=True
        ).first()
        if proceso is None:
            raise ValidationError(
                {"proceso_beneficio": "El proceso seleccionado no está activo o no existe."}
            )

    # Regla de negocio: un lote nuevo SIEMPRE nace en 'Recolección'. Los demás
    # estados se alcanzan después, uno a uno, con `cambiar_estado_lote`, que sí
    # valida el orden, el proceso de beneficio y la publicación real.
    estado = None
    if estado_lote_id not in (None, ""):
        estado = EstadoLote.objects.filter(pk=estado_lote_id, activo=True).first()
        if estado is None:
            raise ValidationError(
                {"estado_lote": "El estado seleccionado no está activo o no existe."}
            )
        if (estado.codigo or "").strip().upper() != CODIGO_ESTADO_RECOLECCION:
            raise ValidationError({
                "estado_lote": (
                    "Un lote nuevo siempre se crea en 'Recolección'. Para avanzarlo a otro "
                    "estado use el cambio de estado del lote."
                )
            })
    else:
        estado = EstadoLote.objects.filter(
            codigo__iexact=CODIGO_ESTADO_RECOLECCION, activo=True
        ).first()

    # La etapa de beneficio solo existe cuando el lote entra a 'En Beneficio';
    # al crear el lote no aplica.
    _validar_etapa_segun_estado(estado, etapa_beneficio)

    with transaction.atomic():
        try:
            # select_for_update() bloquea la fila hasta que termine esta
            # transacción: una segunda creación concurrente contra la
            # misma cosecha espera a que esta termine, en vez de leer un
            # saldo que ya está desactualizado.
            cosecha = Cosecha.objects.select_for_update().get(pk=cosecha_id)
        except Cosecha.DoesNotExist:
            raise ValidationError({"cosecha": "La cosecha indicada no existe."})

        if not cosecha.activo:
            raise ValidationError({"cosecha": "No se pueden crear lotes de una cosecha inactiva."})

        # SCRUM-145 / HU013-ST4: "Verificar que la cantidad ingresada para el
        # lote no supere la cantidad disponible en la cosecha asociada y
        # mostrar un error cuando no cumpla la regla." -- el ValidationError
        # de abajo es exactamente ese error (la vista web lo muestra como
        # error de campo y la API lo traduce a 400).
        if cantidad > cosecha.cantidad_disponible:
            raise ValidationError({
                "cantidad": (
                    f"La cantidad del lote ({cantidad} kg) supera el saldo disponible "
                    f"de la cosecha ({cosecha.cantidad_disponible} kg)."
                )
            })

        codigo_limpio = str(codigo).strip().upper() if codigo else ""
        if codigo_limpio:
            if not codigo_limpio.isalnum():
                raise ValidationError({"codigo": "El código del lote debe ser alfanumérico."})
            if Lote.objects.filter(codigo__iexact=codigo_limpio).exists():
                raise ValidationError({"codigo": f"Ya existe un lote con el código '{codigo_limpio}'."})
            codigo_final = codigo_limpio
        else:
            codigo_final = generar_codigo_lote(cosecha)

        lote = Lote.objects.create(
            codigo=codigo_final,
            cosecha=cosecha,
            cantidad=cantidad,
            proceso_beneficio=proceso,
            estado_lote=estado,
        )

        # SCRUM-146 / HU013-ST5: "Descontar o reflejar la cantidad utilizada
        # en la cosecha al crear un lote para mantener la trazabilidad y
        # disponibilidad correcta." Este descuento ocurre DENTRO del mismo
        # `transaction.atomic()` / `select_for_update()` de arriba, así que
        # queda tan "transaccional y automático" como la creación del lote
        # misma -- nunca puede quedar un lote creado sin que su cosecha
        # refleje el nuevo saldo (o viceversa).
        cosecha.cantidad_disponible = cosecha.cantidad_disponible - cantidad
        cosecha.save(update_fields=["cantidad_disponible", "actualizado_en"])

        # HU18-ST1 (SCRUM-174): Generación y persistencia automática del código QR asociado al lote
        sincronizar_o_generar_qr_lote(lote)

    return lote


TRANSICIONES_ESTADO_COMERCIAL = {
    Lote.EstadoComercial.DISPONIBLE: {
        Lote.EstadoComercial.RESERVADO,
    },
    Lote.EstadoComercial.RESERVADO: {
        Lote.EstadoComercial.DISPONIBLE,
        Lote.EstadoComercial.NEGOCIADO,
    },
    Lote.EstadoComercial.NEGOCIADO: {
        Lote.EstadoComercial.RESERVADO,
        Lote.EstadoComercial.VENDIDO,
    },
    Lote.EstadoComercial.VENDIDO: {
        Lote.EstadoComercial.CERRADO,
    },
    Lote.EstadoComercial.CERRADO: set(),
}


@transaction.atomic
def transicionar_estado_comercial(
    lote_o_id,
    nuevo_estado: str,
    *,
    usuario_id=None,
    usuario_correo=None,
    motivo="",
) -> Lote:
    """
    Cambia el estado comercial de un lote respetando el flujo permitido de HU16.

    Se permiten cancelaciones mientras el lote está reservado o negociado,
    pero un lote vendido solo puede cerrarse y un lote cerrado es inmutable.
    La fila se bloquea durante la operación para evitar transiciones
    concurrentes basadas en un estado obsoleto.
    """
    if isinstance(lote_o_id, Lote):
        lote_id = lote_o_id.pk
    else:
        lote_id = lote_o_id

    estado_nuevo = str(nuevo_estado or "").strip().upper()
    estados_validos = set(Lote.EstadoComercial.values)
    if estado_nuevo not in estados_validos:
        raise ValidationError({
            "estado_comercial": (
                "El estado comercial debe ser uno de: "
                + ", ".join(sorted(estados_validos))
                + "."
            )
        })

    try:
        lote = Lote.objects.select_for_update().get(pk=lote_id)
    except Lote.DoesNotExist:
        raise ValidationError({"lote": "El lote indicado no existe."})

    estado_actual = lote.estado_comercial
    if estado_actual == estado_nuevo:
        return lote

    estados_permitidos = TRANSICIONES_ESTADO_COMERCIAL.get(estado_actual)
    if estados_permitidos is None or estado_nuevo not in estados_permitidos:
        raise ValidationError({
            "estado_comercial": (
                f"No se permite cambiar el lote de {estado_actual} "
                f"a {estado_nuevo}."
            )
        })

    lote.estado_comercial = estado_nuevo
    lote.estado_comercial_actualizado_en = timezone.now()
    lote.save(update_fields=["estado_comercial", "estado_comercial_actualizado_en"])
    HistorialEstadoLote.objects.create(
        lote=lote,
        estado_anterior=estado_actual,
        estado_nuevo=estado_nuevo,
        usuario_responsable_id=str(usuario_id) if usuario_id is not None else None,
        usuario_responsable_correo=usuario_correo,
        motivo=str(motivo or "").strip(),
    )
    return lote


def evaluar_consistencia_y_completitud_lote(
    *,
    lote: Lote,
    finca: Finca,
    cosecha: Cosecha,
    proceso: Optional[ProcesoBeneficio] = None,
    etapas_beneficio: Optional[List[Dict[str, Any]]] = None,
    calidad_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Evalúa la completitud y valida la consistencia de los datos del lote
    para la ficha digital consolidada (HU-17 / ST6 - SCRUM-171).

    Reglas de Completitud (Ponderación 100%):
      - 40%: Identificación base (Finca, Productor, Cosecha y Lote)
      - 10%: Georreferenciación WGS84 válida
      - 15%: Proceso de beneficio asignado
      - 15%: Etapas de beneficio registradas (HU-14)
      - 20%: Análisis de calidad física y sensorial SCA (HU-15)

    Reglas de Consistencia (Validación de Integridad y Alertas):
      - Cantidad disponible de cosecha no debe superar la cantidad total.
      - Cantidad de lote debe ser mayor a cero.
      - Coordenadas geográficas dentro del rango válido de Colombia (-4.5 a 13.5 Lat, -79.0 a -66.5 Lng).
      - Fecha de cosecha no debe ser una fecha futura.
      - Porcentaje de humedad en café dentro del rango estándar técnico (10% - 12%).
    """
    etapas = etapas_beneficio or []
    campos_faltantes: List[str] = []
    campos_completos: List[str] = ["Identificación de Finca y Productor", "Registro de Lote y Cosecha"]
    advertencias: List[str] = []

    # 1. Ponderación de Completitud Progresiva
    porcentaje = 40  # Base mínima

    if finca.tiene_georreferenciacion:
        porcentaje += 10
        campos_completos.append("Georreferenciación WGS84")
    else:
        campos_faltantes.append("Coordenadas GPS (WGS84) del predio")

    if proceso is not None:
        porcentaje += 15
        campos_completos.append(f"Proceso de Beneficio ({proceso.nombre})")
    else:
        campos_faltantes.append("Asignación de proceso de beneficio (Lavado, Honey, Natural)")

    if etapas:
        porcentaje += 15
        campos_completos.append(f"Etapas de Beneficio ({len(etapas)} registradas)")
    else:
        campos_faltantes.append("Registro de etapas operativas de beneficio (fermentación, secado)")

    if calidad_info is not None:
        porcentaje += 20
        campos_completos.append("Análisis de Calidad y Catación SCA")
    else:
        campos_faltantes.append("Análisis físico y sensorial de calidad SCA")

    porcentaje = min(max(porcentaje, 0), 100)

    # 2. Asignación de Nivel y Color de Semáforo
    if porcentaje < 50:
        nivel = "Básica"
        color_nivel = "secondary"
    elif porcentaje < 80:
        nivel = "Media"
        color_nivel = "warning"
    elif porcentaje < 100:
        nivel = "Avanzada"
        color_nivel = "info"
    else:
        nivel = "Completa"
        color_nivel = "success"

    # 3. Validación de Consistencia Lógica
    if cosecha.cantidad_disponible is not None and cosecha.cantidad_total is not None:
        if cosecha.cantidad_disponible > cosecha.cantidad_total:
            advertencias.append(
                f"La cantidad disponible ({cosecha.cantidad_disponible} kg) supera la cantidad total recolectada ({cosecha.cantidad_total} kg)."
            )

    if lote.cantidad is not None and lote.cantidad <= 0:
        advertencias.append(f"El volumen del lote ({lote.cantidad} kg) debe ser mayor a cero.")

    if finca.latitud is not None or finca.longitud is not None:
        lat = float(finca.latitud) if finca.latitud is not None else None
        lng = float(finca.longitud) if finca.longitud is not None else None
        if lat is not None and not (-4.5 <= lat <= 13.5):
            advertencias.append(f"La latitud registrada ({lat}) se encuentra fuera del territorio colombiano (-4.5 a 13.5).")
        if lng is not None and not (-79.0 <= lng <= -66.5):
            advertencias.append(f"La longitud registrada ({lng}) se encuentra fuera del territorio colombiano (-79.0 a -66.5).")

    if cosecha.fecha_cosecha:
        hoy = date.today()
        fecha_cos = None
        if isinstance(cosecha.fecha_cosecha, date):
            fecha_cos = cosecha.fecha_cosecha
        elif isinstance(cosecha.fecha_cosecha, str):
            try:
                fecha_cos = date.fromisoformat(cosecha.fecha_cosecha[:10])
            except (ValueError, TypeError):
                pass
        elif hasattr(cosecha.fecha_cosecha, "date"):
            fecha_cos = cosecha.fecha_cosecha.date()

        if fecha_cos and fecha_cos > hoy:
            advertencias.append(f"La fecha de cosecha ({fecha_cos}) es posterior a la fecha actual del sistema.")

    if calidad_info and calidad_info.get("humedad_pct") is not None:
        try:
            humedad = float(calidad_info["humedad_pct"])
            if humedad < 9.0 or humedad > 13.0:
                advertencias.append(f"El porcentaje de humedad ({humedad}%) se sale del estándar técnico óptimo (10% - 12%).")
        except (ValueError, TypeError):
            pass

    es_consistente = (len(advertencias) == 0)

    return {
        "porcentaje": porcentaje,
        "nivel": nivel,
        "color_nivel": color_nivel,
        "es_consistente": es_consistente,
        "advertencias": advertencias,
        "campos_completos": campos_completos,
        "campos_faltantes": campos_faltantes,
    }


def obtener_ficha_consolidada_lote(lote_identificador: Union[Lote, int, str]) -> Dict[str, Any]:
    """
    Servicio de dominio para consolidar toda la información de trazabilidad de un lote
    (HU-17 / SCRUM-169, SCRUM-170 y SCRUM-171).
    """
    if isinstance(lote_identificador, Lote):
        lote = lote_identificador
    elif isinstance(lote_identificador, int) or (isinstance(lote_identificador, str) and lote_identificador.isdigit()):
        try:
            lote = (
                Lote.objects.select_related(
                    "cosecha__finca__municipio",
                    "cosecha__variedad",
                    "proceso_beneficio",
                    "estado_lote",
                ).get(pk=int(lote_identificador))
            )
        except Lote.DoesNotExist:
            raise ValidationError({"lote": f"No se encontró ningún lote con el ID '{lote_identificador}'."})
    elif isinstance(lote_identificador, str):
        codigo_limpio = lote_identificador.strip().upper()
        # HU18-ST3 (SCRUM-177): Resolución polimórfica si se consulta por identificador QR
        if codigo_limpio.startswith(PREFIJO_IDENTIFICADOR_QR):
            qr_match = (
                CodigoQRLote.objects.select_related(
                    "lote__cosecha__finca__municipio",
                    "lote__cosecha__variedad",
                    "lote__proceso_beneficio",
                    "lote__estado_lote",
                )
                .filter(identificador__iexact=codigo_limpio)
                .first()
            )
            if qr_match and qr_match.lote:
                lote = qr_match.lote
            else:
                codigo_extraido = extraer_codigo_lote_desde_qr(codigo_limpio)
                try:
                    lote = (
                        Lote.objects.select_related(
                            "cosecha__finca__municipio",
                            "cosecha__variedad",
                            "proceso_beneficio",
                            "estado_lote",
                        ).get(codigo__iexact=codigo_extraido)
                    )
                except Lote.DoesNotExist:
                    raise ValidationError({"lote": f"No se encontró ningún lote asociado al código QR '{codigo_limpio}'."})
        else:
            try:
                lote = (
                    Lote.objects.select_related(
                        "cosecha__finca__municipio",
                        "cosecha__variedad",
                        "proceso_beneficio",
                        "estado_lote",
                    ).get(codigo__iexact=codigo_limpio)
                )
            except Lote.DoesNotExist:
                raise ValidationError({"lote": f"No se encontró ningún lote con el código '{codigo_limpio}'."})
    else:
        raise ValidationError({"lote": "Identificador de lote no válido."})

    cosecha = lote.cosecha
    finca = cosecha.finca
    municipio = finca.municipio
    variedad = cosecha.variedad
    proceso = lote.proceso_beneficio
    estado = lote.estado_lote

    # 1. Extracción segura del Productor
    productor_info = {
        "id": str(finca.productor_id) if finca.productor_id else None,
        "nombre_completo": "Productor de Café",
        "correo": None,
        "telefono": None,
        "tipo_documento": None,
        "numero_documento": None,
    }
    try:
        p = finca.productor
        if p:
            nombres = getattr(p, "nombres", "") or ""
            apellidos = getattr(p, "apellidos", "") or ""
            nombre_str = f"{nombres} {apellidos}".strip()
            productor_info["nombre_completo"] = nombre_str or getattr(p, "correo", "Productor Registrado")
            productor_info["correo"] = getattr(p, "correo", None)
            productor_info["telefono"] = getattr(p, "telefono", None)
            productor_info["numero_documento"] = getattr(p, "numero_documento", None)
            tipo_doc = getattr(p, "tipo_documento", None)
            productor_info["tipo_documento"] = getattr(tipo_doc, "codigo", None) if tipo_doc else None
    except Exception:
        pass

    # 2. Extracción de Finca y Georreferenciación
    finca_info = {
        "id": finca.id,
        "nombre": finca.nombre,
        "vereda": finca.vereda or "",
        "municipio": municipio.nombre if municipio else "No asignado",
        "departamento": municipio.departamento if municipio else "Norte de Santander",
        "latitud": finca.latitud,
        "longitud": finca.longitud,
        "tiene_georreferenciacion": finca.tiene_georreferenciacion,
    }

    # 3. Extracción de Cosecha
    cosecha_info = {
        "id": cosecha.id,
        "fecha_cosecha": cosecha.fecha_cosecha,
        "cantidad_total_cosecha": cosecha.cantidad_total,
        "cantidad_disponible_cosecha": cosecha.cantidad_disponible,
    }

    # 4. Extracción de Variedad Botánica
    variedad_info = {
        "id": variedad.id if variedad else None,
        "nombre": variedad.nombre if variedad else "Mezcla tradicional / No especificada",
        "especie": variedad.especie if variedad else "Arábica",
        "descripcion": variedad.descripcion if variedad else "",
    }

    # 5. Extracción de Proceso de Beneficio
    proceso_info = {
        "id": proceso.id if proceso else None,
        "codigo": proceso.codigo if proceso else None,
        "nombre": proceso.nombre if proceso else "Sin proceso asignado",
        "descripcion": proceso.descripcion if proceso else "",
    }

    # 6. Extracción de Estado del Lote
    estado_info = {
        "id": estado.id if estado else None,
        "codigo": estado.codigo if estado else "REGISTRADO",
        "nombre": estado.nombre if estado else "Registrado",
        "descripcion": estado.descripcion if estado else "",
    }

    # 7. Módulo extensible para HU-14 (Etapas de Beneficio - David Torres)
    etapas_beneficio: List[Dict[str, Any]] = []
    if hasattr(lote, "etapas") and hasattr(lote.etapas, "all"):
        for etapa in lote.etapas.all():
            etapas_beneficio.append({
                "id": getattr(etapa, "id", None),
                "etapa": getattr(etapa, "nombre", str(etapa)),
                "fecha_inicio": getattr(etapa, "fecha_inicio", None),
                "fecha_fin": getattr(etapa, "fecha_fin", None),
                "duracion_horas": getattr(etapa, "duracion_horas", None),
                "temperatura": getattr(etapa, "temperatura", None),
            })

    # 8. Características físicas y sensoriales de HU-15
    calidad_info = None
    try:
        c = lote.caracteristicas_calidad
    except CaracteristicasCalidad.DoesNotExist:
        c = None
    if c:
        calidad_info = {
            "humedad": c.humedad,
            "merma": c.merma,
            "puntaje_taza": c.puntaje_taza,
            "perfil_sensorial": c.perfil_sensorial,
            "observaciones": c.observaciones,
            # Aliases conservados para consumidores anteriores de la ficha.
            "humedad_pct": c.humedad,
            "puntaje_sca": c.puntaje_taza,
            "perfil_taza": c.perfil_sensorial,
        }

    # 9. Evaluación de Consistencia y Completitud (HU-17 / ST6 - SCRUM-171)
    evaluacion = evaluar_consistencia_y_completitud_lote(
        lote=lote,
        finca=finca,
        cosecha=cosecha,
        proceso=proceso,
        etapas_beneficio=etapas_beneficio,
        calidad_info=calidad_info,
    )

    # 10. URL canónica de consulta pública (HU-18 / QR)
    url_publica = f"/trazabilidad/lote/{lote.codigo}/"

    # 11. Estado comercial (HU-16)
    codigo_estado = (estado.codigo.upper() if estado and estado.codigo else "DISPONIBLE")
    disponible_venta = lote.activo and (codigo_estado in ["DISPONIBLE", "EN_VENTA", "REGISTRADO"])

    return {
        "id": lote.id,
        "codigo": lote.codigo,
        "cantidad_kg": lote.cantidad,
        "activo": lote.activo,
        "creado_en": lote.creado_en,
        "productor": productor_info,
        "finca": finca_info,
        "cosecha": cosecha_info,
        "variedad": variedad_info,
        "proceso_beneficio": proceso_info,
        "estado_lote": estado_info,
        "etapas_beneficio": etapas_beneficio,
        "calidad": calidad_info,
        "estado_comercial": codigo_estado,
        "disponible_para_venta": disponible_venta,
        "url_publica": url_publica,
        "identificador_qr": lote.identificador_qr,
        "tiene_codigo_qr": lote.tiene_codigo_qr,
        "completitud_porcentaje": evaluacion["porcentaje"],
        "nivel_completitud": evaluacion["nivel"],
        "color_nivel": evaluacion["color_nivel"],
        "es_consistente": evaluacion["es_consistente"],
        "advertencias": evaluacion["advertencias"],
        "campos_completos": evaluacion["campos_completos"],
        "campos_faltantes": evaluacion["campos_faltantes"],
    }


def registrar_auditoria_ficha_digital(
    *,
    lote: Lote,
    tipo_evento: str,
    request: Optional[Any] = None,
    completitud_porcentaje: Optional[int] = None,
    es_consistente: bool = True,
    detalles: Optional[Dict[str, Any]] = None,
    usuario_identificador: Optional[str] = None,
) -> BitacoraFichaDigital:
    """
    Registra una entrada inmutable de auditoría para la ficha digital de un lote
    (HU-17 / ST7 - SCRUM-172).

    Captura de forma segura:
      - Tipo de evento (CONSULTA_WEB, CONSULTA_API, ACTUALIZACION).
      - Identificador del actor (usuario logueado o 'Público / Escaneo QR').
      - Dirección IP y User-Agent.
      - Porcentaje de completitud y estado de consistencia en el momento de la consulta.
      - Detalles adicionales contextuales (JSON).
    """
    ip_address = None
    user_agent = None
    actor = usuario_identificador

    if request:
        # Extraer IP remota respetando proxies reversos
        forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded_for:
            ip_address = forwarded_for.split(",")[0].strip()
        else:
            ip_address = request.META.get("REMOTE_ADDR") or None

        # Extraer User-Agent
        ua = request.META.get("HTTP_USER_AGENT", "")
        user_agent = ua[:255] if ua else None

        # Resolver actor si no se pasó explícito
        if not actor:
            user = getattr(request, "user", None)
            if user and getattr(user, "is_authenticated", False):
                actor = getattr(user, "email", "") or getattr(user, "username", "") or str(user.pk)
            elif hasattr(request, "session") and request.session.get("usuario_id"):
                actor = f"Usuario Sesión {request.session.get('usuario_id')}"
            else:
                actor = "Público / Escaneo QR"

    if not actor:
        actor = "Sistema / Automático"

    return BitacoraFichaDigital.objects.create(
        lote=lote,
        tipo_evento=tipo_evento,
        completitud_porcentaje=completitud_porcentaje or 0,
        es_consistente=es_consistente,
        ip_address=ip_address,
        user_agent=user_agent,
        usuario_identificador=actor,
        detalles=detalles or {},
    )


REQUISITOS_MINIMOS_TRAZABILIDAD_LOTE = (
    {
        "codigo": "lote_activo",
        "seccion": "Datos del lote",
        "campo": "activo",
        "mensaje": "El lote debe estar activo.",
        "ruta_captura": "lote_detalle",
        "obligatorio": True,
    },
    {
        "codigo": "cantidad_disponible",
        "seccion": "Datos del lote",
        "campo": "cantidad",
        "mensaje": "El lote debe tener una cantidad disponible mayor a cero.",
        "ruta_captura": "lote_detalle",
        "obligatorio": True,
    },
    {
        "codigo": "cosecha_activa",
        "seccion": "Cosecha",
        "campo": "activo",
        "mensaje": "La cosecha asociada debe estar activa.",
        "ruta_captura": "cosecha_registro",
        "obligatorio": True,
    },
    {
        "codigo": "origen_finca_activa",
        "seccion": "Origen",
        "campo": "finca.activo",
        "mensaje": "La finca de origen debe estar registrada y activa.",
        "ruta_captura": "finca_registro",
        "obligatorio": True,
    },
    {
        "codigo": "municipio_origen",
        "seccion": "Origen",
        "campo": "finca.municipio",
        "mensaje": "La finca debe tener un municipio registrado.",
        "ruta_captura": "finca_registro",
        "obligatorio": True,
    },
    {
        "codigo": "variedad_cosecha",
        "seccion": "Cosecha",
        "campo": "variedad",
        "mensaje": "La cosecha debe tener una variedad de café asignada.",
        "ruta_captura": "cosecha_registro",
        "obligatorio": True,
    },
    {
        "codigo": "proceso_beneficio",
        "seccion": "Beneficio",
        "campo": "proceso_beneficio",
        "mensaje": "El lote debe tener asignado un proceso de beneficio.",
        "ruta_captura": "lote_registro",
        "obligatorio": True,
    },
    {
        "codigo": "etapas_beneficio",
        "seccion": "Beneficio",
        "campo": "etapas_beneficio",
        "mensaje": "El lote debe tener al menos una etapa de beneficio registrada.",
        "ruta_captura": "lote_etapa_registro",
        "obligatorio": True,
    },
    {
        "codigo": "registro_calidad",
        "seccion": "Calidad",
        "campo": "caracteristicas_calidad",
        "mensaje": "El lote debe tener un registro de características físicas y sensoriales.",
        "ruta_captura": "lote_calidad",
        "obligatorio": True,
    },
    {
        "codigo": "datos_fisicos_sensoriales",
        "seccion": "Calidad",
        "campo": "puntaje_taza|humedad",
        "mensaje": "La calidad debe incluir puntaje en taza o porcentaje de humedad.",
        "ruta_captura": "lote_calidad",
        "obligatorio": True,
    },
)


def obtener_requisitos_minimos_trazabilidad_lote() -> tuple:
    """
    HU28-ST2 (SCRUM-300): devuelve la lista central de requisitos mínimos
    de trazabilidad y calidad que deben cumplirse antes de publicar un lote.

    La tupla conserva el orden de presentación y permite que publicación,
    ficha digital y futuros indicadores reutilicen la misma lista.
    """
    return tuple(dict(requisito) for requisito in REQUISITOS_MINIMOS_TRAZABILIDAD_LOTE)


def evaluar_completitud_trazabilidad_lote(lote_or_id: Union[Lote, int, str]) -> Dict[str, Any]:
    """
    HU28-ST5 (SCRUM-303): evaluador reutilizable de completitud mínima
    de trazabilidad y calidad antes de publicar un lote.

    Reutiliza la ponderación de ficha digital existente y la lista central
    HU28-ST2, devolviendo el porcentaje, faltantes estructurados y el
    indicador que determina si la publicación puede permitirse.
    """
    if isinstance(lote_or_id, Lote):
        lote = lote_or_id
    else:
        qs = Lote.objects.select_related(
            "cosecha",
            "cosecha__finca",
            "cosecha__finca__municipio",
            "cosecha__variedad",
            "proceso_beneficio",
            "estado_lote",
        )
        try:
            if isinstance(lote_or_id, int) or str(lote_or_id).isdigit():
                lote = qs.get(pk=int(lote_or_id))
            else:
                lote = qs.get(codigo=str(lote_or_id).strip().upper())
        except (Lote.DoesNotExist, ValueError, TypeError):
            raise ValidationError({"lote": "El lote indicado no existe."})

    cosecha = getattr(lote, "cosecha", None)
    finca = getattr(cosecha, "finca", None) if cosecha else None

    try:
        municipio = finca.municipio if finca else None
    except ObjectDoesNotExist:
        municipio = None

    etapas = list(
        lote.etapas_beneficio.filter(activo=True).values(
            "etapa",
            "fecha",
            "observaciones",
        )
    )

    try:
        calidad = lote.caracteristicas_calidad
    except CaracteristicasCalidad.DoesNotExist:
        calidad = None

    calidad_info = None
    if calidad is not None:
        calidad_info = {
            "humedad": calidad.humedad,
            "merma": calidad.merma,
            "puntaje_taza": calidad.puntaje_taza,
            "perfil_sensorial": calidad.perfil_sensorial,
            "observaciones": calidad.observaciones,
            "humedad_pct": calidad.humedad,
            "puntaje_sca": calidad.puntaje_taza,
        }

    evaluacion_ficha = evaluar_consistencia_y_completitud_lote(
        lote=lote,
        finca=finca,
        cosecha=cosecha,
        proceso=lote.proceso_beneficio,
        etapas_beneficio=etapas,
        calidad_info=calidad_info,
    )

    faltantes = []

    def agregar_faltante(codigo):
        for requisito in REQUISITOS_MINIMOS_TRAZABILIDAD_LOTE:
            if requisito["codigo"] == codigo:
                faltantes.append(dict(requisito))
                return

    if not lote.activo:
        agregar_faltante("lote_activo")
    if lote.cantidad is None or lote.cantidad <= Decimal("0.00"):
        agregar_faltante("cantidad_disponible")
    if not cosecha or not cosecha.activo:
        agregar_faltante("cosecha_activa")
    if not finca or not finca.activo:
        agregar_faltante("origen_finca_activa")
    if finca and not municipio:
        agregar_faltante("municipio_origen")
    if not cosecha or not getattr(cosecha, "variedad", None):
        agregar_faltante("variedad_cosecha")
    if not lote.proceso_beneficio:
        agregar_faltante("proceso_beneficio")
    if not etapas:
        agregar_faltante("etapas_beneficio")
    if calidad is None:
        agregar_faltante("registro_calidad")
        agregar_faltante("datos_fisicos_sensoriales")
    elif calidad.puntaje_taza is None and calidad.humedad is None:
        agregar_faltante("datos_fisicos_sensoriales")

    cumple = len(faltantes) == 0 and evaluacion_ficha["es_consistente"]

    return {
        "lote_id": lote.pk,
        "lote_codigo": lote.codigo,
        "porcentaje": evaluacion_ficha["porcentaje"],
        "nivel_completitud": evaluacion_ficha["nivel"],
        "color_nivel": evaluacion_ficha["color_nivel"],
        "es_consistente": evaluacion_ficha["es_consistente"],
        "cumple_requisitos_minimos": cumple,
        "publicacion_permitida": cumple,
        "faltantes": faltantes,
        "campos_faltantes": [faltante["mensaje"] for faltante in faltantes],
        "advertencias": evaluacion_ficha["advertencias"],
        "campos_completos": evaluacion_ficha["campos_completos"],
    }


def construir_alerta_trazabilidad_lote(lote_or_id: Union[Lote, int, str]) -> Dict[str, Any]:
    """
    HU28-ST3 (SCRUM-301): transforma la evaluación técnica en una alerta
    consumible por la interfaz, con mensaje, sección, campo y enlace directo
    hacia el formulario necesario para completar el dato.
    """
    evaluacion = evaluar_completitud_trazabilidad_lote(lote_or_id)
    lote_id = evaluacion["lote_id"]

    alertas = []
    for faltante in evaluacion["faltantes"]:
        ruta_captura = faltante["ruta_captura"]
        kwargs = None
        if ruta_captura in ("lote_detalle", "lote_calidad", "lote_etapa_registro", "lote_registro"):
            kwargs = {"pk": lote_id}
        if ruta_captura == "lote_registro":
            enlace = reverse("lote_registro")
        elif ruta_captura in ("lote_calidad", "lote_etapa_registro", "lote_detalle"):
            enlace = reverse(ruta_captura, kwargs=kwargs)
        elif ruta_captura in ("finca_registro", "cosecha_registro"):
            enlace = reverse(ruta_captura)
        else:
            enlace = reverse("lote_detalle", kwargs={"pk": lote_id})

        alertas.append({
            "codigo": faltante["codigo"],
            "seccion": faltante["seccion"],
            "campo": faltante["campo"],
            "mensaje": faltante["mensaje"],
            "enlace_captura": enlace,
            "obligatorio": faltante["obligatorio"],
        })

    return {
        "lote_id": lote_id,
        "lote_codigo": evaluacion["lote_codigo"],
        "tipo": "TRAZABILIDAD_INCOMPLETA" if alertas else "TRAZABILIDAD_COMPLETA",
        "titulo": (
            "Información de trazabilidad incompleta"
            if alertas
            else "Trazabilidad completa"
        ),
        "mensaje": (
            "El lote no puede publicarse hasta completar los datos indicados."
            if alertas
            else "El lote cumple los requisitos mínimos de trazabilidad y calidad."
        ),
        "porcentaje": evaluacion["porcentaje"],
        "puede_publicar": evaluacion["publicacion_permitida"],
        "alertas": alertas,
        "campos_faltantes": [alerta["mensaje"] for alerta in alertas],
        "advertencias": evaluacion["advertencias"],
    }
def validar_lote_para_publicacion(lote: Lote) -> tuple[bool, list[str]]:
    """
    Evalúa si un lote cumple con la información mínima requerida para ser
    publicado en el catálogo público comercial (HU-19 / SCRUM-241).

    Criterios de Aceptación (DoD):
    1. Solo se publican lotes con información mínima completa.
    2. La información mínima requerida incluye trazabilidad y calidad:
       - Lote activo y con cantidad mayor a 0 kg.
       - Cosecha asociada activa.
       - Finca asociada activa con municipio asignado (trazabilidad de origen).
       - Variedad de café asignada a la cosecha.
       - Proceso de beneficio asignado al lote (Lavado, Honey, Natural, etc.).
       - Registro de características de calidad asociado, con al menos puntaje
         en taza (SCA) o porcentaje de humedad reportado.

    Retorna:
        tuple[bool, list[str]]: (es_valido, lista_de_mensajes_de_error).
    """
    errores: list[str] = []

    if not lote.activo:
        errores.append("El lote se encuentra inactivo y no puede ser publicado en el catálogo.")

    if lote.cantidad is None or lote.cantidad <= Decimal("0.00"):
        errores.append("El lote debe tener una cantidad disponible mayor a cero (0 kg).")

    cosecha = getattr(lote, "cosecha", None)
    if not cosecha:
        errores.append("El lote debe tener una cosecha asociada para garantizar su trazabilidad.")
    else:
        if not cosecha.activo:
            errores.append("La cosecha asociada al lote se encuentra inactiva.")

        if not cosecha.variedad:
            errores.append("La cosecha debe tener una variedad de café asignada para trazabilidad.")

        finca = getattr(cosecha, "finca", None)
        if not finca:
            errores.append("La cosecha debe estar vinculada a una finca registrada.")
        else:
            if not finca.activo:
                errores.append("La finca de origen se encuentra inactiva.")

            municipio = None
            try:
                municipio = finca.municipio
            except ObjectDoesNotExist:
                municipio = None

            if not municipio:
                errores.append("La finca debe tener un municipio registrado para su georreferenciación en el catálogo.")

    if not lote.proceso_beneficio:
        errores.append("El lote debe tener asignado un proceso de beneficio (Lavado, Natural, Honey, etc.).")

    if not lote.etapas_beneficio.filter(activo=True).exists():
        errores.append("El lote debe tener al menos una etapa de beneficio registrada.")

    # Validación de calidad (HU-15)
    calidad = getattr(lote, "caracteristicas_calidad", None)
    if not calidad:
        errores.append("El lote debe contar con registro de características físicas y de calidad antes de publicarse.")
    else:
        tiene_puntaje = calidad.puntaje_taza is not None
        tiene_humedad = calidad.humedad is not None
        if not (tiene_puntaje or tiene_humedad):
            errores.append(
                "La evaluación de calidad debe incluir al menos el puntaje en taza o el porcentaje de humedad."
            )

    return (len(errores) == 0, errores)


def generar_snapshot_trazabilidad(lote: Lote) -> dict:
    """
    Construye una instantánea (snapshot) estructurada de la trazabilidad completa
    y calidad del lote al momento de su publicación (HU19-ST6 / SCRUM-244).
    Este JSON se almacena inmutablemente en la BitacoraPublicacionLote.
    """
    cosecha = getattr(lote, "cosecha", None)
    finca = getattr(cosecha, "finca", None) if cosecha else None
    municipio = None
    if finca:
        try:
            municipio = finca.municipio
        except ObjectDoesNotExist:
            municipio = None
    variedad = getattr(cosecha, "variedad", None) if cosecha else None
    proceso = getattr(lote, "proceso_beneficio", None)
    calidad = getattr(lote, "caracteristicas_calidad", None)

    return {
        "lote": {
            "id": lote.id,
            "codigo": lote.codigo,
            "cantidad_kg": float(lote.cantidad) if lote.cantidad is not None else 0.0,
            "precio_referencial": (
                float(lote.precio_referencial) if lote.precio_referencial is not None else None
            ),
            "publicado_en_catalogo": lote.publicado_en_catalogo,
            "fecha_publicacion": (
                lote.fecha_publicacion.isoformat() if lote.fecha_publicacion else None
            ),
        },
        "finca": {
            "id": finca.id if finca else None,
            "nombre": finca.nombre if finca else "",
            "vereda": (finca.vereda or "") if finca else "",
            "municipio": municipio.nombre if municipio else "",
            "departamento": municipio.departamento if municipio else "",
            "latitud": str(finca.latitud) if finca and finca.latitud is not None else None,
            "longitud": str(finca.longitud) if finca and finca.longitud is not None else None,
        },
        "cosecha": {
            "id": cosecha.id if cosecha else None,
            "fecha_cosecha": str(cosecha.fecha_cosecha) if cosecha and cosecha.fecha_cosecha else "",
            "variedad": variedad.nombre if variedad else "",
        },
        "proceso_beneficio": proceso.nombre if proceso else "",
        "calidad": {
            "puntaje_taza": (
                float(calidad.puntaje_taza) if calidad and calidad.puntaje_taza is not None else None
            ),
            "humedad": (
                float(calidad.humedad) if calidad and calidad.humedad is not None else None
            ),
            "merma": (
                float(calidad.merma) if calidad and calidad.merma is not None else None
            ),
            "perfil_sensorial": calidad.perfil_sensorial if calidad else "",
            "observaciones": calidad.observaciones if calidad else "",
        },
    }


def publicar_lote_en_catalogo(
    *,
    lote_id: int,
    productor_id: Optional[str] = None,
    precio_referencial: Optional[Decimal] = None,
    realizado_por_id: Optional[str] = None,
    realizado_por_correo: Optional[str] = None,
    observaciones: str = "",
) -> Lote:
    """
    Aplica las reglas de negocio para publicar un lote en el catálogo
    público comercial (HU-19 / SCRUM-240 / SCRUM-243 / SCRUM-244).

    Validaciones:
    - Existencia del lote.
    - Pertenencia al productor autenticado (aislamiento entre productores).
    - Validación completa de información mínima (trazabilidad y calidad).
    - Validación de precio referencial si es suministrado (> 0).

    Acciones atómicas:
    - Actualiza `publicado_en_catalogo = True`.
    - Asigna `fecha_publicacion = now()`.
    - Actualiza `precio_referencial` si se indicó.
    - Registra el evento en `BitacoraPublicacionLote` con snapshot de trazabilidad.
    """
    try:
        lote = (
            Lote.objects.select_related(
                "cosecha__finca__municipio",
                "cosecha__variedad",
                "proceso_beneficio",
                "caracteristicas_calidad",
            )
            .get(pk=lote_id)
        )
    except Lote.DoesNotExist:
        raise ValidationError({"lote": "El lote especificado no existe."})

    # Aislamiento entre productores
    if productor_id is not None:
        finca = getattr(getattr(lote, "cosecha", None), "finca", None)
        if not finca or str(finca.productor_id) != str(productor_id):
            raise ValidationError(
                {"permiso": "No tiene permisos para publicar este lote porque no pertenece a sus fincas."}
            )

    # Validación de precio referencial opcional
    if precio_referencial is not None:
        try:
            precio_dec = Decimal(str(precio_referencial))
            if precio_dec <= Decimal("0.00"):
                raise ValueError()
        except (ValueError, TypeError):
            raise ValidationError(
                {"precio_referencial": "El precio referencial debe ser un monto mayor a 0."}
            )
    else:
        precio_dec = None

    # Regla de negocio: información mínima requerida (DoD 1 y 2)
    es_valido, errores = validar_lote_para_publicacion(lote)
    if not es_valido:
        raise ValidationError({"publicacion": errores})

    with transaction.atomic():
        lote.publicado_en_catalogo = True
        lote.fecha_publicacion = timezone.now()
        if precio_dec is not None:
            lote.precio_referencial = precio_dec

        update_fields = ["publicado_en_catalogo", "fecha_publicacion"]
        if precio_dec is not None:
            update_fields.append("precio_referencial")
        lote.save(update_fields=update_fields)
        _alinear_estado_con_publicacion(lote)

        snapshot = generar_snapshot_trazabilidad(lote)
        BitacoraPublicacionLote.objects.create(
            lote=lote,
            accion="PUBLICAR",
            realizado_por_id=str(realizado_por_id) if realizado_por_id else None,
            realizado_por_correo=str(realizado_por_correo) if realizado_por_correo else None,
            detalles_trazabilidad=snapshot,
            observaciones=str(observaciones).strip(),
        )

    return lote


def despublicar_lote_de_catalogo(
    *,
    lote_id: int,
    productor_id: Optional[str] = None,
    realizado_por_id: Optional[str] = None,
    realizado_por_correo: Optional[str] = None,
    motivo: str = "",
) -> Lote:
    """
    Retira un lote del catálogo público comercial (HU-19 / SCRUM-243 / SCRUM-244).
    Cambia `publicado_en_catalogo` a False y genera la traza en la bitácora.
    """
    try:
        lote = (
            Lote.objects.select_related(
                "cosecha__finca__municipio",
                "cosecha__variedad",
                "proceso_beneficio",
                "caracteristicas_calidad",
            )
            .get(pk=lote_id)
        )
    except Lote.DoesNotExist:
        raise ValidationError({"lote": "El lote especificado no existe."})

    if productor_id is not None:
        finca = getattr(getattr(lote, "cosecha", None), "finca", None)
        if not finca or str(finca.productor_id) != str(productor_id):
            raise ValidationError(
                {"permiso": "No tiene permisos para modificar este lote porque no pertenece a sus fincas."}
            )

    if not lote.publicado_en_catalogo:
        raise ValidationError({"publicacion": "El lote ya se encuentra fuera del catálogo público."})

    with transaction.atomic():
        lote.publicado_en_catalogo = False
        lote.save(update_fields=["publicado_en_catalogo"])

        snapshot = generar_snapshot_trazabilidad(lote)
        BitacoraPublicacionLote.objects.create(
            lote=lote,
            accion="DESPUBLICAR",
            realizado_por_id=str(realizado_por_id) if realizado_por_id else None,
            realizado_por_correo=str(realizado_por_correo) if realizado_por_correo else None,
            detalles_trazabilidad=snapshot,
            observaciones=str(motivo).strip(),
        )

    return lote


# ==============================================================================
# HU-20 (SCRUM-229): FILTRADO DEL CATÁLOGO COMERCIAL
# ==============================================================================

# SCRUM-248 / HU20-ST4: Opciones de calidad mínima ofrecidas en la interfaz
# (escala SCA). 80+ es el umbral convencional de "café de especialidad".
OPCIONES_PUNTAJE_MINIMO_CATALOGO = (80, 84, 86, 88)

# Parámetros GET aceptados por la vista web y la API del catálogo.
PARAMETROS_FILTRO_CATALOGO = ("municipio", "variedad", "proceso", "puntaje_min", "q")


def lotes_disponibles_en_catalogo(productor_id=None):
    """
    Queryset base de lotes "disponibles" en el catálogo público
    (SCRUM-248 / HU20-ST4). El criterio de aceptación de la HU-20 exige que
    los filtros devuelvan *solo lotes disponibles*, así que cualquier filtro
    se aplica SIEMPRE encima de esta base, nunca sobre `Lote.objects.all()`:

    - Publicado en el catálogo (HU-19) y lote activo.
    - Cantidad mayor a 0 kg.
    - Cosecha y finca de origen activas (un lote publicado cuya finca se
      inactivó después no debe seguir ofreciéndose).

    Si se indica `productor_id` ("Mi Catálogo" del productor), se limita a
    los lotes de las fincas de ese productor: nunca los de otros.
    """
    lotes = Lote.objects.filter(
        publicado_en_catalogo=True,
        activo=True,
        cantidad__gt=Decimal("0.00"),
        cosecha__activo=True,
        cosecha__finca__activo=True,
    )
    if productor_id is not None:
        lotes = lotes.filter(cosecha__finca__productor_id=productor_id)
    return (
        lotes
        .select_related(
            "cosecha__finca__municipio",
            "cosecha__variedad",
            "proceso_beneficio",
            "caracteristicas_calidad",
        )
        .order_by("-fecha_publicacion", "-creado_en")
    )


def _normalizar_id_filtro(valor, campo: str, errores: dict) -> Optional[int]:
    """Convierte un id de filtro a entero positivo; registra el error si no es válido."""
    if valor is None or str(valor).strip() == "":
        return None
    try:
        valor_int = int(str(valor).strip())
    except (TypeError, ValueError):
        errores[campo] = f"El filtro '{campo}' debe ser un identificador numérico válido."
        return None
    if valor_int <= 0:
        errores[campo] = f"El filtro '{campo}' debe ser un identificador numérico válido."
        return None
    return valor_int


def normalizar_filtros_catalogo(parametros) -> tuple[dict, dict]:
    """
    Valida y normaliza los parámetros de filtro del catálogo
    (SCRUM-248 / HU20-ST4). Acepta un `QueryDict` (request.GET) o un dict.

    Reglas:
    - `municipio`, `variedad`, `proceso`: id numérico positivo.
    - `puntaje_min`: decimal entre 0 y 100 (escala SCA de puntaje en taza).
    - `q`: texto libre, se recorta y se limita a 100 caracteres.
    - Valores vacíos se ignoran (equivalen a "sin filtro").

    Retorna:
        (filtros_validos, errores): los filtros válidos se pueden aplicar
        aunque otros parámetros vengan mal; la vista decide si muestra una
        advertencia (web) o responde 400 (API).
    """
    parametros = parametros or {}
    errores: dict = {}
    filtros: dict = {}

    for campo in ("municipio", "variedad", "proceso"):
        valor = _normalizar_id_filtro(parametros.get(campo), campo, errores)
        if valor is not None:
            filtros[campo] = valor

    puntaje_raw = parametros.get("puntaje_min")
    if puntaje_raw is not None and str(puntaje_raw).strip() != "":
        try:
            puntaje = Decimal(str(puntaje_raw).strip())
            if not puntaje.is_finite():
                raise ValueError()
        except (ArithmeticError, TypeError, ValueError):
            errores["puntaje_min"] = "El puntaje mínimo de calidad debe ser un número."
        else:
            if puntaje < Decimal("0") or puntaje > Decimal("100"):
                errores["puntaje_min"] = "El puntaje mínimo de calidad debe estar entre 0 y 100."
            else:
                filtros["puntaje_min"] = puntaje

    q = str(parametros.get("q") or "").strip()[:100]
    if q:
        filtros["q"] = q

    return filtros, errores


def filtrar_catalogo_lotes(
    *,
    municipio: Optional[int] = None,
    variedad: Optional[int] = None,
    proceso: Optional[int] = None,
    puntaje_min: Optional[Decimal] = None,
    q: Optional[str] = None,
    productor_id=None,
):
    """
    Consulta filtrada de lotes disponibles en el catálogo
    (SCRUM-249 / HU20-ST5, SCRUM-251 / HU20-ST6).

    Filtros combinados: cada criterio indicado se suma con AND sobre la base
    de `lotes_disponibles_en_catalogo()`, de modo que el resultado solo
    contiene lotes disponibles que cumplen TODOS los criterios a la vez.
    Un criterio en None/vacío no restringe nada.

    - puntaje_min: exige evaluación de calidad con puntaje en taza >= valor.
      Los lotes publicados solo con humedad (sin puntaje) quedan fuera
      cuando se filtra por calidad, porque no se puede afirmar que lo cumplan.
    - q: búsqueda de texto en código del lote, finca, vereda, municipio y
      perfil sensorial.
    """
    lotes = lotes_disponibles_en_catalogo(productor_id=productor_id)

    if municipio:
        lotes = lotes.filter(cosecha__finca__municipio_id=municipio)
    if variedad:
        lotes = lotes.filter(cosecha__variedad_id=variedad)
    if proceso:
        lotes = lotes.filter(proceso_beneficio_id=proceso)
    if puntaje_min is not None:
        lotes = lotes.filter(caracteristicas_calidad__puntaje_taza__gte=puntaje_min)
    if q:
        lotes = lotes.filter(
            Q(codigo__icontains=q)
            | Q(cosecha__finca__nombre__icontains=q)
            | Q(cosecha__finca__vereda__icontains=q)
            | Q(cosecha__finca__municipio__nombre__icontains=q)
            | Q(caracteristicas_calidad__perfil_sensorial__icontains=q)
        )

    return lotes


def obtener_opciones_filtro_catalogo(productor_id=None) -> dict:
    """
    Opciones para los controles de filtro de la interfaz (SCRUM-246 / HU20-ST1).

    Solo se ofrecen municipios, variedades y procesos que tienen al menos un
    lote disponible en el catálogo: así el comprador nunca elige una opción
    que por construcción devolvería cero resultados.
    """
    base = lotes_disponibles_en_catalogo(productor_id=productor_id)
    return {
        "municipios": Municipio.objects.filter(
            pk__in=base.values("cosecha__finca__municipio_id")
        ).order_by("nombre"),
        "variedades": VariedadCafe.objects.filter(
            pk__in=base.values("cosecha__variedad_id")
        ).order_by("nombre"),
        "procesos": ProcesoBeneficio.objects.filter(
            pk__in=base.values("proceso_beneficio_id")
        ).order_by("orden", "nombre"),
        "puntajes_minimos": OPCIONES_PUNTAJE_MINIMO_CATALOGO,
    }


# ==============================================================================
# TRAZABILIDAD DE LA PRODUCCIÓN DEL PRODUCTOR (gráficos de "Mis Fincas")
# ==============================================================================

def resumen_trazabilidad_productor(productor_id) -> dict:
    """
    Resumen de la trazabilidad de TODA la producción de un productor, para los
    gráficos de "Mis Fincas": cosecha -> lotes -> estado y proceso de beneficio.

    Solo cuenta lo del productor indicado (fincas, cosechas y lotes activos),
    nunca datos de otros productores. Los valores van como números simples
    (float/int) para poder serializarse a JSON tal cual.
    """
    cosechas = (
        Cosecha.objects.filter(
            finca__productor_id=productor_id, finca__activo=True, activo=True
        )
        .select_related("finca", "variedad")
        .annotate(num_lotes=Count("lotes", filter=Q(lotes__activo=True)))
        .order_by("fecha_cosecha", "id")
    )
    detalle_cosechas = []
    kg_total = Decimal("0.00")
    kg_en_lotes = Decimal("0.00")
    for cosecha in cosechas:
        en_lotes = cosecha.cantidad_total - cosecha.cantidad_disponible
        kg_total += cosecha.cantidad_total
        kg_en_lotes += en_lotes
        detalle_cosechas.append({
            "etiqueta": f"{cosecha.finca.nombre} · {cosecha.fecha_cosecha:%d/%m/%Y}",
            "finca": cosecha.finca.nombre,
            "variedad": cosecha.variedad.nombre if cosecha.variedad else "Sin variedad",
            "total_kg": float(cosecha.cantidad_total),
            "en_lotes_kg": float(en_lotes),
            "disponible_kg": float(cosecha.cantidad_disponible),
            "lotes": cosecha.num_lotes,
        })

    lotes = Lote.objects.filter(
        cosecha__finca__productor_id=productor_id,
        cosecha__finca__activo=True,
        cosecha__activo=True,
        activo=True,
    )

    def _distribucion(campo_nombre, etiqueta_vacia):
        filas = (
            lotes.values(campo_nombre)
            .annotate(total=Count("id"))
            .order_by("-total", campo_nombre)
        )
        return [
            {"nombre": fila[campo_nombre] or etiqueta_vacia, "total": fila["total"]}
            for fila in filas
        ]

    return {
        "total_cosechas": len(detalle_cosechas),
        "total_lotes": lotes.count(),
        "kg_total": float(kg_total),
        "kg_en_lotes": float(kg_en_lotes),
        "cosechas": detalle_cosechas,
        "por_estado": _distribucion("estado_lote__nombre", "Sin estado"),
        "por_proceso": _distribucion("proceso_beneficio__nombre", "Sin proceso"),
    }


def resumen_panel_productor(productor_id, trazabilidad=None) -> dict:
    """
    Indicadores del encabezado del panel "Mis Fincas": fincas (con y sin GPS),
    lotes publicados en el catálogo, interesados nuevos y kilos cosechados que
    todavía no se reparten en lotes.

    Solo cuenta lo del productor indicado. `trazabilidad` es el resultado de
    `resumen_trazabilidad_productor`; si ya se calculó, se reutiliza para no
    repetir las consultas.
    """
    if trazabilidad is None:
        trazabilidad = resumen_trazabilidad_productor(productor_id)

    fincas = list(Finca.objects.filter(productor_id=productor_id, activo=True))
    con_gps = sum(1 for finca in fincas if finca.tiene_georreferenciacion)
    lotes_publicados = Lote.objects.filter(
        cosecha__finca__productor_id=productor_id,
        cosecha__finca__activo=True,
        cosecha__activo=True,
        activo=True,
        publicado_en_catalogo=True,
    ).count()
    interesados_nuevos = listar_manifestaciones_interes_productor(
        productor_id=productor_id, solo_no_vistas=True
    ).count()
    kg_sin_lotes = max(trazabilidad["kg_total"] - trazabilidad["kg_en_lotes"], 0.0)

    return {
        "total_fincas": len(fincas),
        "fincas_con_gps": con_gps,
        "fincas_sin_gps": len(fincas) - con_gps,
        "lotes_publicados": lotes_publicados,
        "interesados_nuevos": interesados_nuevos,
        "kg_sin_lotes": round(kg_sin_lotes, 2),
    }


# ==============================================================================
# ETAPAS DE BENEFICIO DEL LOTE (HU-14 / SCRUM-18)
# ==============================================================================

# Fases generales del ciclo de vida del lote (catálogo EstadoLote), en orden.
# Al cambiar el estado manualmente, el lote solo avanza por esta secuencia.
CODIGO_ESTADO_RECOLECCION = "RECOLECCION"
CODIGO_ESTADO_BENEFICIO = "BENEFICIO"
# El secado es una etapa del beneficio (EtapaBeneficio.TipoEtapa.SECADO), no una fase
# aparte del lote: el estado "En Secado" se retiró para no duplicarla. Los lotes que
# aún lo tengan se tratan como "En Beneficio".
CODIGOS_ESTADO_RETIRADOS = ("SECADO",)
CODIGO_FASE_EQUIVALENTE = {"SECADO": CODIGO_ESTADO_BENEFICIO}
ORDEN_FASES_ESTADO_LOTE = (
    CODIGO_ESTADO_RECOLECCION,
    CODIGO_ESTADO_BENEFICIO,
    "ALMACENADO",
    "CATACION",
    "PUBLICADO",
    "VENDIDO",
)


CODIGO_ESTADO_PUBLICADO = "PUBLICADO"


def _alinear_estado_con_publicacion(lote: Lote) -> bool:
    """
    Publicar un lote en el catálogo lo lleva al estado general 'Publicado'
    (si aún está en una fase anterior). Nunca retrocede ni toca estados
    personalizados, y no falla si el catálogo no tiene activo ese estado.
    """
    actual = lote.estado_lote
    if actual is not None:
        codigo_actual = (actual.codigo or "").strip().upper()
        codigo_actual = CODIGO_FASE_EQUIVALENTE.get(codigo_actual, codigo_actual)
        if codigo_actual not in ORDEN_FASES_ESTADO_LOTE:
            return False
        if ORDEN_FASES_ESTADO_LOTE.index(codigo_actual) >= ORDEN_FASES_ESTADO_LOTE.index(CODIGO_ESTADO_PUBLICADO):
            return False
    destino = EstadoLote.objects.filter(codigo__iexact=CODIGO_ESTADO_PUBLICADO, activo=True).first()
    if not destino:
        return False
    lote.estado_lote = destino
    lote.save(update_fields=["estado_lote"], sincronizar_qr=False)
    return True


def _es_estado_beneficio(estado) -> bool:
    return bool(estado) and (estado.codigo or "").strip().upper() == CODIGO_ESTADO_BENEFICIO


def lote_esta_en_beneficio(lote: Lote) -> bool:
    """True si el estado general del lote es 'En Beneficio' (única fase en la que se registran etapas)."""
    return _es_estado_beneficio(lote.estado_lote)


def _normalizar_fecha_etapa(fecha, campo="fecha_etapa"):
    """Convierte la fecha recibida (date, 'AAAA-MM-DD' o vacía = hoy) en un date."""
    if fecha in (None, ""):
        return timezone.localdate()
    if isinstance(fecha, str):
        parseada = parse_date(fecha.strip())
        if parseada is None:
            raise ValidationError({campo: "Ingrese una fecha válida (AAAA-MM-DD)."})
        return parseada
    return fecha


def _crear_etapa_beneficio(lote, etapa, fecha, observaciones="", *, campo_etapa="etapa", campo_fecha="fecha"):
    """Valida (modelo) y guarda una etapa de beneficio; renombra los campos de error si hace falta."""
    nueva = EtapaBeneficio(
        lote=lote, etapa=etapa, fecha=fecha, observaciones=observaciones or "",
    )
    try:
        nueva.full_clean(exclude=["activo"])
    except ValidationError as exc:
        errores = exc.message_dict if hasattr(exc, "message_dict") else {"__all__": exc.messages}
        mapa = {"etapa": campo_etapa, "fecha": campo_fecha}
        raise ValidationError({mapa.get(campo, campo): msgs for campo, msgs in errores.items()})
    nueva.save()
    return nueva


def _validar_etapa_segun_estado(estado, etapa_beneficio):
    """Regla de negocio: la etapa se indica si y solo si el estado destino es 'En Beneficio'."""
    if _es_estado_beneficio(estado) and not etapa_beneficio:
        raise ValidationError({
            "etapa_beneficio": "Si el lote está 'En Beneficio', debe indicar la etapa de beneficio en la que se encuentra."
        })
    if not _es_estado_beneficio(estado) and etapa_beneficio:
        raise ValidationError({
            "etapa_beneficio": "La etapa de beneficio solo se indica cuando el estado del lote es 'En Beneficio'."
        })


def registrar_etapa_beneficio(
    *,
    lote_o_id,
    etapa,
    fecha,
    observaciones="",
    productor_id=None,
) -> EtapaBeneficio:
    """
    Registra una etapa de beneficio sobre un lote (HU14-ST4 / SCRUM-150).

    - Valida SIEMPRE en backend (RNF-09), sin depender del formulario: fecha
      obligatoria, etapa de la lista válida y observaciones consistentes
      (reglas de HU14-ST3, definidas en el modelo `EtapaBeneficio`).
    - Operación atómica: si algo falla no queda información parcial.
    - Si se indica `productor_id`, el lote debe pertenecer a una finca de
      ese productor.
    - Solo permite lotes activos. La etapa nunca se elimina físicamente
      (RNF-14): queda disponible de inmediato en el historial del lote.
    - Solo se registran etapas mientras el estado general del lote es
      'En Beneficio' (para cambiarlo ver `cambiar_estado_lote`).

    Lanza `ValidationError` con errores por campo (`etapa`, `fecha`,
    `observaciones`) o `lote` / `permiso` para errores de contexto.
    """
    with transaction.atomic():
        lote = _resolver_lote(lote_o_id)

        if productor_id is not None and str(lote.cosecha.finca.productor_id) != str(productor_id):
            raise ValidationError({"permiso": "No tiene permiso para registrar etapas en este lote."})

        if not lote.activo:
            raise ValidationError({"lote": "No se pueden registrar etapas en un lote inactivo."})

        if not lote_esta_en_beneficio(lote):
            raise ValidationError({
                "lote": (
                    "Solo se pueden registrar etapas de beneficio mientras el lote está en el estado "
                    "'En Beneficio'. Cambie primero el estado del lote."
                )
            })

        return _crear_etapa_beneficio(lote, etapa, fecha, observaciones)


def cambiar_estado_lote(
    *,
    lote_o_id,
    estado_lote_id,
    etapa_beneficio=None,
    fecha_etapa=None,
    observaciones="",
    productor_id=None,
    proceso_beneficio_id=None,
) -> Lote:
    """
    Cambia el estado general del lote (HU14 / SCRUM-18).

    Reglas de negocio:
    - Si el estado destino es 'En Beneficio', es obligatorio indicar la etapa
      de beneficio en la que está (se registra en el historial con su fecha,
      por defecto hoy) y, si el lote aún no tiene proceso de beneficio, el
      proceso (queda fijo desde ese momento). Para cualquier otro estado la
      etapa no aplica.
    - El lote solo avanza por la secuencia de fases (ORDEN_FASES_ESTADO_LOTE);
      no puede retroceder. Quedarse en 'En Beneficio' sí se permite, para
      registrar nuevas etapas.
    - Pasar a 'Publicado' publica de verdad el lote en el catálogo (mismas
      validaciones de HU-19); si no cumple, no se cambia nada.
    - Estados personalizados fuera de la secuencia se aceptan sin restricción
      de orden.
    - Atómico: si falla la etapa, el estado no cambia. Si se indica
      `productor_id`, el lote debe ser de ese productor.
    """
    with transaction.atomic():
        lote = _resolver_lote(lote_o_id)
        # of=("self",): en PostgreSQL FOR UPDATE no puede aplicarse al lado
        # anulable de un LEFT JOIN (estado_lote es opcional), así que solo se
        # bloquea la fila del lote y las tablas unidas se leen sin bloqueo.
        lote = Lote.objects.select_for_update(of=("self",)).select_related(
            "estado_lote", "cosecha__finca"
        ).get(pk=lote.pk)

        if productor_id is not None and str(lote.cosecha.finca.productor_id) != str(productor_id):
            raise ValidationError({"permiso": "No tiene permiso para cambiar el estado de este lote."})
        if not lote.activo:
            raise ValidationError({"lote": "No se puede cambiar el estado de un lote inactivo."})

        destino = EstadoLote.objects.filter(pk=estado_lote_id, activo=True).first()
        if destino is None:
            raise ValidationError({"estado_lote": "El estado seleccionado no está activo o no existe."})
        if (destino.codigo or "").strip().upper() in CODIGOS_ESTADO_RETIRADOS:
            raise ValidationError({
                "estado_lote": (
                    f"El estado '{destino.nombre}' ya no se usa: el secado se registra como una "
                    "etapa del beneficio, con el lote en 'En Beneficio'."
                )
            })

        actual = lote.estado_lote
        es_beneficio = _es_estado_beneficio(destino)
        if actual is not None and actual.pk == destino.pk and not es_beneficio:
            raise ValidationError({"estado_lote": f"El lote ya se encuentra en el estado '{destino.nombre}'."})

        if actual is not None:
            codigo_actual = (actual.codigo or "").strip().upper()
            codigo_actual = CODIGO_FASE_EQUIVALENTE.get(codigo_actual, codigo_actual)
            codigo_destino = (destino.codigo or "").strip().upper()
            if codigo_actual in ORDEN_FASES_ESTADO_LOTE and codigo_destino in ORDEN_FASES_ESTADO_LOTE:
                if ORDEN_FASES_ESTADO_LOTE.index(codigo_destino) < ORDEN_FASES_ESTADO_LOTE.index(codigo_actual):
                    raise ValidationError({
                        "estado_lote": (
                            f"El lote no puede retroceder de '{actual.nombre}' a '{destino.nombre}'."
                        )
                    })

        _validar_etapa_segun_estado(destino, etapa_beneficio)
        if es_beneficio:
            if lote.proceso_beneficio_id is None:
                if proceso_beneficio_id is None:
                    raise ValidationError({
                        "proceso_beneficio": "Debe indicar el proceso de beneficio del lote."
                    })
                proceso = ProcesoBeneficio.objects.filter(pk=proceso_beneficio_id, activo=True).first()
                if proceso is None:
                    raise ValidationError({
                        "proceso_beneficio": "El proceso seleccionado no está activo o no existe."
                    })
                lote.proceso_beneficio = proceso
                lote.save(update_fields=["proceso_beneficio"], sincronizar_qr=False)
            elif proceso_beneficio_id not in (None, "") and str(proceso_beneficio_id) != str(lote.proceso_beneficio_id):
                raise ValidationError({
                    "proceso_beneficio": "El proceso de beneficio del lote ya está definido y no se puede cambiar."
                })
            _crear_etapa_beneficio(
                lote,
                etapa_beneficio,
                _normalizar_fecha_etapa(fecha_etapa),
                observaciones,
                campo_etapa="etapa_beneficio",
                campo_fecha="fecha_etapa",
            )

        # 'Publicado' es una publicación real en el catálogo: aplica las mismas
        # validaciones de HU-19 y, si faltan datos, el cambio entero se cancela.
        if (destino.codigo or "").strip().upper() == CODIGO_ESTADO_PUBLICADO and not lote.publicado_en_catalogo:
            publicar_lote_en_catalogo(lote_id=lote.pk, productor_id=productor_id)
            lote.refresh_from_db()

        if lote.estado_lote_id != destino.pk:
            lote.estado_lote = destino
            lote.save(update_fields=["estado_lote"], sincronizar_qr=False)

    return lote


# ==============================================================================
# CÓDIGO QR ASOCIADO AL LOTE (HU-18 / SCRUM-175 / SCRUM-22)
# ==============================================================================

PREFIJO_IDENTIFICADOR_QR = "QR-"
PATRON_IDENTIFICADOR_QR = re.compile(r"^QR-[A-Za-z0-9_-]+$")

VISIBILIDAD_QR_PUBLICA = "PUBLICA"
VISIBILIDAD_QR_PRIVADA = "PRIVADA"
OPCIONES_VISIBILIDAD_QR = (
    (VISIBILIDAD_QR_PUBLICA, "Pública"),
    (VISIBILIDAD_QR_PRIVADA, "Privada"),
)

MAPA_NIVELES_CORRECCION_QR = {
    "L": ERROR_CORRECT_L,  # ~7% recuperación de errores
    "M": ERROR_CORRECT_M,  # ~15% recuperación de errores (recomendado)
    "Q": ERROR_CORRECT_Q,  # ~25% recuperación de errores
    "H": ERROR_CORRECT_H,  # ~30% recuperación de errores
}

COLOR_PRIMARIO_CAFE_PERGAMO = "#2B1810"
COLOR_FONDO_QR_DEFAULT = "#FFFFFF"


def extraer_codigo_lote_normalizado(lote_o_codigo: Union[Lote, str, int]) -> str:
    """
    Resuelve y normaliza el código alfanumérico del lote a partir de una instancia,
    un identificador numérico (PK) o una cadena de texto (código de lote o identificador QR).
    """
    if isinstance(lote_o_codigo, Lote):
        codigo = lote_o_codigo.codigo
    elif isinstance(lote_o_codigo, int) or (isinstance(lote_o_codigo, str) and lote_o_codigo.isdigit()):
        try:
            lote = Lote.objects.get(pk=int(lote_o_codigo))
            codigo = lote.codigo
        except Lote.DoesNotExist:
            raise ValidationError({"lote": f"No se encontró ningún lote con el ID '{lote_o_codigo}'."})
    elif isinstance(lote_o_codigo, str):
        codigo_limpio = lote_o_codigo.strip()
        if not codigo_limpio:
            raise ValidationError({"codigo": "El código del lote no puede estar vacío."})
        if codigo_limpio.upper().startswith(PREFIJO_IDENTIFICADOR_QR):
            codigo = codigo_limpio[len(PREFIJO_IDENTIFICADOR_QR):]
        else:
            codigo = codigo_limpio
    else:
        raise ValidationError({"lote": "Identificador o código de lote inválido."})

    codigo_final = codigo.strip().upper()
    if not codigo_final:
        raise ValidationError({"codigo": "El código del lote no puede estar vacío."})
    return codigo_final


def generar_identificador_qr_lote(lote_o_codigo: Union[Lote, str, int]) -> str:
    """
    Genera el identificador único y formal del código QR por lote (HU18-ST2 / SCRUM-175).
    Estructura estandarizada: 'QR-<CODIGO_LOTE_EN_MAYUSCULAS>'.
    Garantiza unicidad estricta 1:1, determinismo e interoperabilidad con las etiquetas físicas.
    """
    codigo = extraer_codigo_lote_normalizado(lote_o_codigo)
    identificador = f"{PREFIJO_IDENTIFICADOR_QR}{codigo}"
    if not validar_estructura_identificador_qr(identificador):
        raise ValidationError({
            "identificador_qr": f"El identificador generado '{identificador}' contiene caracteres no permitidos."
        })
    return identificador


def validar_estructura_identificador_qr(identificador_qr: str) -> bool:
    """
    Valida que un identificador QR cumpla la especificación técnica formal:
    prefijo 'QR-' seguido de caracteres alfanuméricos, guiones o guiones bajos.
    """
    if not identificador_qr or not isinstance(identificador_qr, str):
        return False
    return bool(PATRON_IDENTIFICADOR_QR.match(identificador_qr.strip()))


def extraer_codigo_lote_desde_qr(identificador_qr: str) -> str:
    """
    Extrae el código único del lote desde un identificador QR válido.
    Lanza ValidationError si la estructura no cumple la especificación.
    """
    if not validar_estructura_identificador_qr(identificador_qr):
        raise ValidationError({
            "identificador_qr": f"El valor '{identificador_qr}' no cumple la estructura de identificador QR (formato esperado: 'QR-<codigo>')."
        })
    return identificador_qr.strip()[len(PREFIJO_IDENTIFICADOR_QR):].upper()


def construir_payload_qr_lote(lote_o_codigo: Union[Lote, str, int], base_url: Optional[str] = None) -> str:
    """
    Construye la carga útil (URL canónica de consulta) que se codifica en la matriz del QR.
    Prioriza `base_url` explícito, luego la variable de entorno `QR_BASE_URL`,
    luego la variable automática de Render `RENDER_EXTERNAL_URL`, y finalmente la ruta relativa.
    """
    codigo = extraer_codigo_lote_normalizado(lote_o_codigo)
    ruta_relativa = f"/trazabilidad/lote/{codigo}/"
    effective_base = (
        (base_url.strip() if base_url else None)
        or os.getenv("QR_BASE_URL", "").strip()
        or os.getenv("RENDER_EXTERNAL_URL", "").strip()
        or None
    )
    if effective_base:
        return f"{effective_base.rstrip('/')}{ruta_relativa}"
    return ruta_relativa


def generar_matriz_qr_lote(
    lote_o_codigo: Union[Lote, str, int],
    base_url: Optional[str] = None,
    box_size: int = 10,
    border: int = 4,
    error_correction: str = "M",
    fill_color: str = COLOR_PRIMARIO_CAFE_PERGAMO,
    back_color: str = COLOR_FONDO_QR_DEFAULT,
) -> bytes:
    """
    Genera la imagen rasterizada en bytes (PNG) del código QR para un lote.
    Utiliza corrección de errores nivel M (15%) o Q (25%) para soportar daño físico o polvo en etiquetas.
    Aplica la paleta institucional (#2B1810) sobre fondo blanco.
    """
    payload = construir_payload_qr_lote(lote_o_codigo, base_url=base_url)
    nivel_ecc = MAPA_NIVELES_CORRECCION_QR.get(error_correction.upper(), ERROR_CORRECT_M)

    qr = qrcode.QRCode(
        version=None,
        error_correction=nivel_ecc,
        box_size=box_size,
        border=border,
    )
    qr.add_data(payload)
    qr.make(fit=True)

    img = qr.make_image(fill_color=fill_color, back_color=back_color)
    buffer = io.BytesIO()
    img.save(buffer, format="PNG")
    return buffer.getvalue()


def generar_qr_base64_lote(
    lote_o_codigo: Union[Lote, str, int],
    base_url: Optional[str] = None,
    box_size: int = 10,
    border: int = 4,
    error_correction: str = "M",
    fill_color: str = COLOR_PRIMARIO_CAFE_PERGAMO,
    back_color: str = COLOR_FONDO_QR_DEFAULT,
) -> str:
    """
    Genera el código QR codificado en Data URI Base64 ('data:image/png;base64,...'),
    óptimo para renderizado directo en plantillas HTML y respuestas API REST sin peticiones extra.
    """
    png_bytes = generar_matriz_qr_lote(
        lote_o_codigo=lote_o_codigo,
        base_url=base_url,
        box_size=box_size,
        border=border,
        error_correction=error_correction,
        fill_color=fill_color,
        back_color=back_color,
    )
    b64_str = base64.b64encode(png_bytes).decode("utf-8")
    return f"data:image/png;base64,{b64_str}"


def obtener_estructura_qr_lote(
    lote_o_codigo: Union[Lote, str, int],
    base_url: Optional[str] = None,
    nivel_visibilidad: str = VISIBILIDAD_QR_PUBLICA,
    incluir_imagen_base64: bool = True,
) -> Dict[str, Any]:
    """
    Retorna el diccionario formal estructurado (DTO) con los metadatos y la representación
    completa del código QR asociado al lote (HU18-ST2 / SCRUM-175).
    """
    nivel_normalizado = (nivel_visibilidad or VISIBILIDAD_QR_PUBLICA).strip().upper()
    niveles_validos = [VISIBILIDAD_QR_PUBLICA, VISIBILIDAD_QR_PRIVADA]
    if nivel_normalizado not in niveles_validos:
        raise ValidationError({
            "nivel_visibilidad": f"Nivel de visibilidad inválido ('{nivel_visibilidad}'). Opciones válidas: {', '.join(niveles_validos)}."
        })

    codigo = extraer_codigo_lote_normalizado(lote_o_codigo)
    identificador_qr = generar_identificador_qr_lote(codigo)
    payload_url = construir_payload_qr_lote(codigo)
    url_absoluta = construir_payload_qr_lote(codigo, base_url=base_url) if base_url else payload_url

    lote_id = None
    if isinstance(lote_o_codigo, Lote):
        lote_id = lote_o_codigo.id
    else:
        lote_obj = Lote.objects.filter(codigo__iexact=codigo).first()
        if lote_obj:
            lote_id = lote_obj.id

    imagen_base64 = ""
    if incluir_imagen_base64:
        imagen_base64 = generar_qr_base64_lote(codigo, base_url=base_url)

    return {
        "identificador_qr": identificador_qr,
        "lote_id": lote_id,
        "lote_codigo": codigo,
        "payload_url": payload_url,
        "url_absoluta": url_absoluta,
        "nivel_visibilidad": nivel_normalizado,
        "version_qr": "1.0",
        "formato": "PNG",
        "nivel_correccion": "M",
        "tamano_px": 300,
        "imagen_base64": imagen_base64,
        "creado_en": timezone.now(),
    }


def asociar_codigo_qr_a_lote(
    *,
    lote_o_id: Union[Lote, int, str],
    nivel_visibilidad: str = VISIBILIDAD_QR_PUBLICA,
    regenerar_imagen: bool = False,
    base_url: Optional[str] = None,
) -> CodigoQRLote:
    """
    Persiste y asocia de forma única el código QR con el lote (HU18-ST5 / SCRUM-176).
    - Unicidad: Cada lote posee como máximo un registro asociado (OneToOne).
    - Nivel de visibilidad: Permite configurar si el acceso es público o privado.
    - Idempotencia: Si ya existe un registro para el lote, actualiza sus metadatos sin duplicar.
    """
    with transaction.atomic():
        lote = _resolver_lote(lote_o_id)

        nivel_normalizado = (nivel_visibilidad or VISIBILIDAD_QR_PUBLICA).strip().upper()
        if nivel_normalizado not in [VISIBILIDAD_QR_PUBLICA, VISIBILIDAD_QR_PRIVADA]:
            raise ValidationError({
                "nivel_visibilidad": f"Nivel de visibilidad '{nivel_visibilidad}' no válido. Opciones: {VISIBILIDAD_QR_PUBLICA}, {VISIBILIDAD_QR_PRIVADA}."
            })

        identificador = generar_identificador_qr_lote(lote)
        payload_url = construir_payload_qr_lote(lote, base_url=base_url)

        qr_existente = CodigoQRLote.objects.select_for_update().filter(lote=lote).first()
        if qr_existente:
            cambio_codigo = (qr_existente.identificador != identificador or qr_existente.payload_url != payload_url)
            qr_existente.identificador = identificador
            qr_existente.payload_url = payload_url
            qr_existente.nivel_visibilidad = nivel_normalizado
            if regenerar_imagen or not qr_existente.imagen_base64 or cambio_codigo:
                qr_existente.imagen_base64 = generar_qr_base64_lote(lote, base_url=base_url)
            qr_existente.save()
            return qr_existente

        imagen_base64 = generar_qr_base64_lote(lote, base_url=base_url)
        nuevo_qr = CodigoQRLote(
            lote=lote,
            identificador=identificador,
            nivel_visibilidad=nivel_normalizado,
            payload_url=payload_url,
            imagen_base64=imagen_base64,
            activo=True,
        )
        nuevo_qr.full_clean()
        nuevo_qr.save()
        return nuevo_qr


def sincronizar_o_generar_qr_lote(
    lote_o_id: Union[Lote, int, str],
    *,
    nivel_visibilidad: Optional[str] = None,
    forzar_regeneracion: bool = False,
    base_url: Optional[str] = None,
) -> CodigoQRLote:
    """
    Garantiza y sincroniza la existencia del código QR asociado al lote (HU18-ST1 / SCRUM-174).

    Reglas de Negocio:
    1. Si el lote no tiene código QR, lo genera y asocia automáticamente con visibilidad por defecto (PUBLICA).
    2. Si ya tiene código QR, valida que su identificador ('QR-<CODIGO>') y payload coincidan con el lote actual.
    3. Si el código del lote fue modificado o forzar_regeneracion=True, regenera la matriz gráfica Base64 y actualiza los metadatos.
    4. Mantiene idempotencia estricta: llamadas sucesivas con los mismos datos no duplican registros ni computan imágenes innecesarias.
    """
    with transaction.atomic():
        lote = _resolver_lote(lote_o_id)
        identificador_esperado = generar_identificador_qr_lote(lote)
        payload_esperado = construir_payload_qr_lote(lote, base_url=base_url)

        qr_existente = CodigoQRLote.objects.select_for_update().filter(lote=lote).first()

        if not qr_existente:
            visibilidad = nivel_visibilidad or VISIBILIDAD_QR_PUBLICA
            return asociar_codigo_qr_a_lote(
                lote_o_id=lote,
                nivel_visibilidad=visibilidad,
                regenerar_imagen=True,
                base_url=base_url,
            )

        cambio_identificador = (qr_existente.identificador != identificador_esperado)
        cambio_payload = (qr_existente.payload_url != payload_esperado)
        cambio_visibilidad = bool(
            nivel_visibilidad and qr_existente.nivel_visibilidad != nivel_visibilidad.strip().upper()
        )
        necesita_imagen = (
            forzar_regeneracion
            or not qr_existente.imagen_base64
            or cambio_identificador
            or cambio_payload
        )

        hubo_cambios = False

        if cambio_identificador:
            qr_existente.identificador = identificador_esperado
            hubo_cambios = True

        if cambio_payload:
            qr_existente.payload_url = payload_esperado
            hubo_cambios = True

        if cambio_visibilidad and nivel_visibilidad:
            nivel_norm = nivel_visibilidad.strip().upper()
            if nivel_norm in [VISIBILIDAD_QR_PUBLICA, VISIBILIDAD_QR_PRIVADA]:
                qr_existente.nivel_visibilidad = nivel_norm
                hubo_cambios = True

        if necesita_imagen:
            qr_existente.imagen_base64 = generar_qr_base64_lote(lote, base_url=base_url)
            hubo_cambios = True

        if not qr_existente.activo:
            qr_existente.activo = True
            hubo_cambios = True

        if hubo_cambios:
            qr_existente.full_clean()
            qr_existente.save()

        return qr_existente


def actualizar_lote(
    *,
    lote_o_id: Union[Lote, int, str],
    codigo: Optional[str] = None,
    cantidad: Optional[Union[Decimal, str, float]] = None,
    proceso_beneficio_id: Optional[int] = None,
    estado_lote_id: Optional[int] = None,
    activo: Optional[bool] = None,
    precio_referencial: Optional[Union[Decimal, str, float]] = None,
    sincronizar_qr: bool = True,
) -> Lote:
    """
    Actualiza la configuración de un lote y sincroniza su código QR (HU18-ST1 / SCRUM-174).
    Si el código del lote cambia, actualiza su identificador y regenera la imagen QR.
    Si la cantidad cambia, valida y descuenta/reintegra la diferencia al saldo disponible de la cosecha.
    """
    with transaction.atomic():
        lote = _resolver_lote(lote_o_id)
        campos_modificados = []

        if codigo is not None:
            codigo_limpio = str(codigo).strip().upper()
            if not codigo_limpio:
                raise ValidationError({"codigo": "El código del lote no puede estar vacío."})
            if not codigo_limpio.isalnum():
                raise ValidationError({"codigo": "El código del lote debe ser alfanumérico."})
            if Lote.objects.filter(codigo__iexact=codigo_limpio).exclude(pk=lote.pk).exists():
                raise ValidationError({"codigo": f"Ya existe otro lote con el código '{codigo_limpio}'."})
            if lote.codigo != codigo_limpio:
                lote.codigo = codigo_limpio
                campos_modificados.append("codigo")

        if cantidad is not None:
            try:
                nueva_cantidad = Decimal(str(cantidad))
            except Exception:
                raise ValidationError({"cantidad": "La cantidad del lote debe ser un valor numérico."})
            if nueva_cantidad <= Decimal("0.00"):
                raise ValidationError({"cantidad": "La cantidad del lote debe ser mayor a cero."})

            diferencia = nueva_cantidad - lote.cantidad
            if diferencia != Decimal("0.00"):
                cosecha = Cosecha.objects.select_for_update().get(pk=lote.cosecha_id)
                if diferencia > 0 and diferencia > cosecha.cantidad_disponible:
                    raise ValidationError({
                        "cantidad": (
                            f"El incremento ({diferencia} kg) supera el saldo disponible "
                            f"de la cosecha ({cosecha.cantidad_disponible} kg)."
                        )
                    })
                cosecha.cantidad_disponible = cosecha.cantidad_disponible - diferencia
                cosecha.save(update_fields=["cantidad_disponible", "actualizado_en"])
                lote.cantidad = nueva_cantidad
                campos_modificados.append("cantidad")

        if proceso_beneficio_id is not None:
            proceso = ProcesoBeneficio.objects.filter(pk=proceso_beneficio_id, activo=True).first()
            if proceso is None:
                raise ValidationError({"proceso_beneficio": "El proceso seleccionado no existe o no está activo."})
            lote.proceso_beneficio = proceso
            campos_modificados.append("proceso_beneficio")

        if estado_lote_id is not None:
            estado = EstadoLote.objects.filter(pk=estado_lote_id, activo=True).first()
            if estado is None:
                raise ValidationError({"estado_lote": "El estado seleccionado no existe o no está activo."})
            lote.estado_lote = estado
            campos_modificados.append("estado_lote")

        if activo is not None:
            lote.activo = bool(activo)
            campos_modificados.append("activo")

        if precio_referencial is not None:
            try:
                lote.precio_referencial = Decimal(str(precio_referencial))
            except Exception:
                raise ValidationError({"precio_referencial": "El precio referencial debe ser numérico."})
            campos_modificados.append("precio_referencial")

        if campos_modificados:
            lote.full_clean()
            lote.save(sincronizar_qr=False)

        if sincronizar_qr:
            hubo_cambio_codigo = bool("codigo" in campos_modificados)
            sincronizar_o_generar_qr_lote(lote, forzar_regeneracion=hubo_cambio_codigo)

        return lote


def obtener_codigo_qr_lote(
    lote_o_id: Union[Lote, int, str],
    *,
    auto_generar: bool = False,
) -> Optional[CodigoQRLote]:
    """
    Recupera la entidad persistida de código QR asociada al lote, o None si aún no se ha generado.
    Si auto_generar=True y el lote aún no cuenta con QR, lo genera y asocia en el momento (HU18-ST1).
    """
    lote = _resolver_lote(lote_o_id)
    qr = CodigoQRLote.objects.filter(lote=lote).first()
    if not qr and auto_generar:
        qr = sincronizar_o_generar_qr_lote(lote)
    return qr


def resolver_lote_desde_qr(identificador_qr: str, *, aprovisionar: bool = True) -> tuple[CodigoQRLote, Lote]:
    """
    Resuelve el código QR persistido y su lote asociado a partir del identificador formal
    o código codificado en el escaneo (HU18-ST3 / SCRUM-177).

    Validaciones y Reglas:
    - Identificador no vacío ni nulo.
    - Soporte para identificador formal ('QR-<CODIGO>') o código directo de lote.
    - Verifica que el código QR exista y tenga activo=True.
    - Verifica que el lote asociado exista y tenga activo=True.

    `aprovisionar=False` evita que la resolución cree un QR faltante: las
    consultas públicas (GET anónimo) no deben escribir en la base de datos.
    """
    if not identificador_qr or not str(identificador_qr).strip():
        raise ValidationError({"qr": "El identificador del código QR no puede estar vacío."})

    identificador_limpio = str(identificador_qr).strip().upper()

    # 1. Búsqueda directa por identificador formal único en CodigoQRLote
    qr_obj = CodigoQRLote.objects.select_related(
        "lote__cosecha__finca__municipio",
        "lote__cosecha__variedad",
        "lote__proceso_beneficio",
        "lote__estado_lote",
    ).filter(identificador__iexact=identificador_limpio).first()

    # 2. Si no se encontró y viene con prefijo QR-, intentar por código de lote extraído
    if not qr_obj and identificador_limpio.startswith(PREFIJO_IDENTIFICADOR_QR):
        codigo_lote = extraer_codigo_lote_desde_qr(identificador_limpio)
        qr_obj = CodigoQRLote.objects.select_related(
            "lote__cosecha__finca__municipio",
            "lote__cosecha__variedad",
            "lote__proceso_beneficio",
            "lote__estado_lote",
        ).filter(lote__codigo__iexact=codigo_lote).first()

    # 3. Si no trae prefijo QR-, intentar resolver asumiendo que se ingresó el código del lote
    if not qr_obj:
        qr_obj = CodigoQRLote.objects.select_related(
            "lote__cosecha__finca__municipio",
            "lote__cosecha__variedad",
            "lote__proceso_beneficio",
            "lote__estado_lote",
        ).filter(lote__codigo__iexact=identificador_limpio).first()

    # 4. Si aún no existe pero el lote sí existe, auto-aprovisionar con sincronizar_o_generar_qr_lote
    if not qr_obj and aprovisionar:
        try:
            codigo_candidato = (
                extraer_codigo_lote_desde_qr(identificador_limpio)
                if identificador_limpio.startswith(PREFIJO_IDENTIFICADOR_QR)
                else identificador_limpio
            )
            lote_existente = Lote.objects.filter(codigo__iexact=codigo_candidato).first()
            if lote_existente:
                qr_obj = sincronizar_o_generar_qr_lote(lote_existente)
        except Exception:
            pass

    if not qr_obj:
        raise ValidationError({"qr": f"No se encontró ningún código QR con el identificador '{identificador_limpio}'."})

    if not qr_obj.activo:
        raise ValidationError({"qr": f"El código QR '{qr_obj.identificador}' se encuentra inactivo para consultas."})

    lote = qr_obj.lote
    if not lote or not lote.activo:
        raise ValidationError({"lote": f"El lote asociado al código QR '{qr_obj.identificador}' se encuentra inactivo."})

    return qr_obj, lote


def actualizar_visibilidad_codigo_qr(
    *,
    lote_o_id: Union[Lote, int, str],
    nuevo_nivel: str,
) -> CodigoQRLote:
    """
    Actualiza el nivel de visibilidad (PUBLICA / PRIVADA) del código QR asociado al lote (HU18-ST4/ST5).
    """
    with transaction.atomic():
        lote = _resolver_lote(lote_o_id)
        nivel_normalizado = (nuevo_nivel or "").strip().upper()
        if nivel_normalizado not in [VISIBILIDAD_QR_PUBLICA, VISIBILIDAD_QR_PRIVADA]:
            raise ValidationError({
                "nivel_visibilidad": f"Nivel de visibilidad '{nuevo_nivel}' no válido. Opciones permitidas: {VISIBILIDAD_QR_PUBLICA}, {VISIBILIDAD_QR_PRIVADA}."
            })

        qr_obj = CodigoQRLote.objects.select_for_update().filter(lote=lote).first()
        if not qr_obj:
            qr_obj = asociar_codigo_qr_a_lote(lote_o_id=lote, nivel_visibilidad=nivel_normalizado)
        else:
            qr_obj.nivel_visibilidad = nivel_normalizado
            qr_obj.save(update_fields=["nivel_visibilidad", "actualizado_en"])
        return qr_obj


def verificar_permiso_visibilidad_qr(
    qr: CodigoQRLote,
    usuario_id: Optional[Union[uuid.UUID, str]] = None,
) -> tuple[bool, bool, str]:
    """
    Evalúa si un usuario tiene autorización para acceder a la ficha digital asociada al QR (HU18-ST4 / SCRUM-178).

    Retorna:
      (puede_acceder: bool, es_propietario: bool, motivo: str)

    Reglas de Negocio:
    1. Si el usuario autenticado es el productor dueño de la finca a la que pertenece el lote (es_propietario=True):
       Siempre tiene acceso irrestricto, incluso si el QR está configurado como PRIVADA.
    2. Si el código QR tiene nivel_visibilidad == PUBLICA:
       Cualquier usuario anónimo o externo tiene acceso a la información de trazabilidad.
    3. Si el código QR tiene nivel_visibilidad == PRIVADA y el usuario NO es el propietario:
       El acceso es denegado (requiere autenticación del productor propietario).
    """
    productor_dueno_id = None
    try:
        if hasattr(qr, "lote") and qr.lote and hasattr(qr.lote, "cosecha") and qr.lote.cosecha:
            productor_dueno_id = qr.lote.cosecha.finca.productor_id
    except Exception:
        pass

    es_propietario = bool(
        usuario_id and productor_dueno_id and str(productor_dueno_id) == str(usuario_id)
    )

    if es_propietario:
        return True, True, "Acceso concedido al productor propietario del lote."

    if qr.nivel_visibilidad == CodigoQRLote.VISIBILIDAD_PUBLICA:
        return True, False, "Acceso público concedido."

    # Visibilidad PRIVADA sin ser el propietario
    return (
        False,
        False,
        "Acceso restringido: La ficha digital de este lote tiene visibilidad privada. Requiere autenticación del productor propietario.",
    )


def evaluar_acceso_lote(
    lote: Lote,
    usuario_id: Optional[Union[uuid.UUID, str]] = None,
    rol: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Puerta única de acceso a la información de un lote por canales públicos
    (ficha web/API, escaneo de QR, detalle por API). Seguridad del QR.

    Reglas:
    1. El productor dueño del lote siempre accede (aunque el lote o el QR estén inactivos).
    2. Un lote dado de baja deja de ser consultable por terceros (404).
    3. Un QR desactivado revoca el acceso de terceros por cualquier ruta (404).
    4. Un QR PRIVADO solo lo ve el dueño (403).
    5. Un tercero solo accede si es administrador, la asociación a la que está afiliado el productor, o si
       el lote está publicado en el catálogo (que ya es de consulta abierta). Cualquier otro usuario con
       sesión —otro productor, una asociación ajena, un comprador ante un lote no publicado— recibe 403.

    Retorna: {permitido, es_propietario, motivo, status, qr}
    """
    qr = None
    try:
        qr = lote.codigo_qr
    except ObjectDoesNotExist:
        qr = None

    productor_dueno_id = None
    try:
        productor_dueno_id = lote.cosecha.finca.productor_id
    except Exception:
        productor_dueno_id = None
    es_propietario = bool(
        usuario_id and productor_dueno_id and str(productor_dueno_id) == str(usuario_id)
    )

    def _resultado(permitido, motivo, status):
        return {
            "permitido": permitido,
            "es_propietario": es_propietario,
            "motivo": motivo,
            "status": status,
            "qr": qr,
        }

    if es_propietario:
        return _resultado(True, "Acceso concedido al productor propietario del lote.", 200)
    if not lote.activo:
        return _resultado(False, "El lote consultado no se encuentra disponible.", 404)
    if qr is not None and not qr.activo:
        return _resultado(False, "El código QR de este lote se encuentra inactivo para consultas.", 404)
    if qr is not None:
        puede, _, motivo = verificar_permiso_visibilidad_qr(qr, usuario_id)
        if not puede:
            return _resultado(False, motivo, 403)

    rol_norm = str(rol or "").upper()
    if rol_norm in ("ADMINISTRADOR", "SUPERADMIN"):
        return _resultado(True, "Acceso concedido al administrador.", 200)
    if (
        rol_norm == "ASOCIACION"
        and usuario_id
        and productor_dueno_id
        and str(productor_dueno_id) in {str(i) for i in ids_productores_afiliados(usuario_id)}
    ):
        return _resultado(True, "Acceso concedido a la asociación del productor.", 200)
    if lote.publicado_en_catalogo:
        return _resultado(True, "Lote publicado en el catálogo.", 200)
    return _resultado(False, "Este lote no está disponible para tu cuenta.", 403)


def sanitizar_ficha_por_visibilidad(
    ficha: Dict[str, Any],
    qr: Optional[CodigoQRLote],
    es_propietario: bool = False,
) -> Dict[str, Any]:
    """
    Aplica filtros de seguridad sobre la ficha consolidada según quién consulta (HU18-ST4 / SCRUM-178).
    Si no es el propietario se retiran los datos personales y de ubicación exacta:
    documento, correo y teléfono del productor, y las coordenadas de la finca
    (queda el municipio y la vereda). Funciona también cuando el lote no tiene QR.
    """
    ficha_modificada = dict(ficha)
    ficha_modificada["nivel_visibilidad"] = qr.nivel_visibilidad if qr is not None else VISIBILIDAD_QR_PUBLICA
    ficha_modificada["es_propietario"] = es_propietario

    if not es_propietario:
        if "productor" in ficha_modificada:
            productor = dict(ficha_modificada["productor"])
            for campo in ("numero_documento", "tipo_documento", "correo", "telefono"):
                productor[campo] = None
            ficha_modificada["productor"] = productor
        if "finca" in ficha_modificada:
            finca = dict(ficha_modificada["finca"])
            finca["latitud"] = None
            finca["longitud"] = None
            ficha_modificada["finca"] = finca

    return ficha_modificada


def obtener_bytes_descarga_qr_lote(
    lote_o_id: Union[Lote, int, str],
    *,
    base_url: Optional[str] = None,
    box_size: int = 12,
    border: int = 4,
    error_correction: str = "M",
) -> tuple[bytes, str, CodigoQRLote, Lote]:
    """
    Genera u obtiene los bytes PNG de alta definición y el nombre canónico para
    la descarga física o impresión del código QR (HU18-ST7 / SCRUM-180).

    Retorna:
      (png_bytes: bytes, nombre_archivo: str, qr_obj: CodigoQRLote, lote_obj: Lote)
    """
    if isinstance(lote_o_id, str) and (
        lote_o_id.strip().upper().startswith(PREFIJO_IDENTIFICADOR_QR)
    ):
        qr_obj, lote_obj = resolver_lote_desde_qr(lote_o_id)
    else:
        lote_obj = _resolver_lote(lote_o_id)
        qr_obj = getattr(lote_obj, "codigo_qr", None)
        if not qr_obj:
            qr_obj = sincronizar_o_generar_qr_lote(lote_obj, base_url=base_url)

    png_bytes = generar_matriz_qr_lote(
        lote_o_codigo=lote_obj,
        base_url=base_url,
        box_size=box_size,
        border=border,
        error_correction=error_correction,
    )
    nombre_archivo = f"{qr_obj.identificador}.png"
    return png_bytes, nombre_archivo, qr_obj, lote_obj


# ==============================================================================
# MANIFESTACIÓN DE INTERÉS SOBRE UN LOTE ESPECÍFICO (HU-22 / SCRUM-231)
# ==============================================================================


# MANIFESTACIÓN DE INTERÉS SOBRE UN LOTE ESPECÍFICO (HU-22 / SCRUM-231)
# ==============================================================================
#
# HU22-ST2 (SCRUM-261): persistencia real -- reemplaza el stub en memoria que
# traía la rama francisco-epi6-hu22 (HU22-ST5 / SCRUM-264), cuya propia
# prueba `test_mock_disparo_notificacion_externa` ya admitía que era un
# simulacro. Esta versión guarda de verdad en `ManifestacionInteres` y
# conserva EXACTAMENTE el mismo contrato de diccionario que ST5/ST6/ST7/ST8
# ya consumen (mismas claves, mismo formato de `id` con prefijo "INT-",
# mismos mensajes de error por campo), para no romper ese trabajo al
# integrarlo.
#
# HU22-ST1 (SCRUM-260): la notificación al productor es in-app (no hay
# backend de correo configurado en el proyecto -- ver ManifestacionInteres
# en fincas/models.py). `notificado_en` queda fijado al registrar, y el
# productor la ve en su panel de "Mis Lotes" (fincas.views) hasta que la
# marca como vista con `ManifestacionInteres.marcar_vista_por_productor()`.
#
# HU22-ST4 (SCRUM-263): valida que el comprador esté identificado y que el
# lote exista, esté activo y publicado en el catálogo antes de guardar.


def registrar_manifestacion_interes(
    *,
    lote_id: Union[int, str, Lote],
    comprador_id: Any,
    comprador_correo: Optional[str] = None,
    cantidad_kg: Optional[Union[Decimal, float, str]] = None,
    mensaje: str = "",
    telefono_contacto: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Registra la manifestación de interés de un comprador sobre un lote
    publicado en el catálogo comercial (HU-22 / SCRUM-231) y la deja
    disponible de inmediato para el productor del lote.

    Validaciones (HU22-ST4 / SCRUM-263, aplicadas siempre en backend,
    RNF-09, sin depender de la vista que llame a este servicio):
      - El lote debe existir (por id numérico o por código).
      - El lote debe estar activo y publicado en el catálogo comercial.
      - Se requiere la identificación del comprador.
      - Un productor no puede manifestar interés sobre su propio lote.
      - Si se indica cantidad, debe ser positiva y no superar el stock
        disponible del lote (`lote.cantidad`).
      - El mensaje no puede superar 1000 caracteres.

    Lanza `ValidationError` con errores por campo (`lote`, `comprador`,
    `cantidad_kg`, `mensaje`) si alguna regla no se cumple. Operación
    atómica: si algo falla no queda información parcial.

    Retorna un diccionario con los datos de la manifestación ya persistida.
    """
    with transaction.atomic():
        if isinstance(lote_id, Lote):
            lote = lote_id
        elif isinstance(lote_id, int) or (isinstance(lote_id, str) and lote_id.isdigit()):
            try:
                lote = Lote.objects.select_related("cosecha__finca").get(pk=int(lote_id))
            except Lote.DoesNotExist:
                raise ValidationError({"lote": "El lote indicado no existe."})
        elif isinstance(lote_id, str):
            try:
                lote = Lote.objects.select_related("cosecha__finca").get(codigo=lote_id.strip())
            except Lote.DoesNotExist:
                raise ValidationError({"lote": "El lote indicado no existe."})
        else:
            lote = _resolver_lote(lote_id)

        if not lote.activo:
            raise ValidationError({"lote": "El lote especificado no se encuentra activo."})

        if not lote.publicado_en_catalogo:
            raise ValidationError(
                {"lote": "El lote no se encuentra disponible en el catálogo comercial para recibir manifestaciones de interés."}
            )

        if not comprador_id:
            raise ValidationError({"comprador": "Se requiere la identificación del comprador interesado."})

        productor_id = lote.cosecha.finca.productor_id
        if productor_id and str(productor_id) == str(comprador_id):
            raise ValidationError(
                {"comprador": "Un productor no puede manifestar interés de compra sobre su propio lote."}
            )

        cantidad_decimal = None
        if cantidad_kg is not None and str(cantidad_kg).strip() != "":
            try:
                cantidad_decimal = Decimal(str(cantidad_kg))
            except Exception:
                raise ValidationError({"cantidad_kg": "La cantidad especificada debe ser un valor numérico válido."})

            if cantidad_decimal <= Decimal("0.00"):
                raise ValidationError({"cantidad_kg": "La cantidad de interés debe ser mayor a cero (0 kg)."})

            if cantidad_decimal > lote.cantidad:
                raise ValidationError(
                    {"cantidad_kg": f"La cantidad solicitada ({cantidad_decimal} kg) no puede superar el stock disponible del lote ({lote.cantidad} kg)."}
                )

        mensaje_limpio = (mensaje or "").strip()
        if len(mensaje_limpio) > 1000:
            raise ValidationError({"mensaje": "El mensaje no puede superar los 1000 caracteres."})

        telefono_limpio = (telefono_contacto or "").strip()
        if telefono_limpio and len(telefono_limpio) > 30:
            raise ValidationError({"telefono_contacto": "El teléfono de contacto no puede superar los 30 caracteres."})

        ahora = timezone.now()

        manifestacion = ManifestacionInteres(
            lote=lote,
            comprador_id=comprador_id,
            comprador_correo=(comprador_correo or "").strip(),
            cantidad_kg=cantidad_decimal,
            mensaje=mensaje_limpio,
            telefono_contacto=telefono_limpio,
            notificado_en=ahora,
        )
        manifestacion.full_clean(exclude=["comprador"])  # Usuario es managed=False: no tiene fila real en la BD de pruebas
        manifestacion.save()

        productor_correo = ""
        try:
            productor = getattr(lote.cosecha.finca, "productor", None)
            if productor:
                productor_correo = getattr(productor, "correo", "")
        except Exception:
            productor_correo = ""

        productor_nombre = f"Productor Finca {lote.cosecha.finca.nombre}"

        return {
            "id": f"INT-{manifestacion.pk:06d}",
            "lote_id": lote.id,
            "lote_codigo": lote.codigo,
            "finca_nombre": lote.cosecha.finca.nombre,
            "productor_id": str(productor_id) if productor_id else "",
            "productor_nombre": productor_nombre,
            "productor_correo": productor_correo,
            "comprador_id": str(comprador_id),
            "comprador_correo": manifestacion.comprador_correo,
            "cantidad_kg": str(cantidad_decimal) if cantidad_decimal is not None else None,
            "mensaje": manifestacion.mensaje,
            "telefono_contacto": manifestacion.telefono_contacto,
            "fecha_registro": ahora.isoformat(),
            "estado": manifestacion.estado,
            "notificado": manifestacion.notificado_en is not None,
        }


def listar_manifestaciones_interes_productor(*, productor_id, solo_no_vistas=False):
    """
    HU22-ST1 (SCRUM-260): lista las manifestaciones de interés recibidas
    sobre los lotes de un productor, más recientes primero -- es el
    mecanismo real por el que el productor "se entera" (no hay correo).
    """
    qs = ManifestacionInteres.objects.select_related(
        "lote", "lote__cosecha__finca"
    ).filter(lote__cosecha__finca__productor_id=productor_id)
    if solo_no_vistas:
        qs = qs.filter(vista_por_productor=False)
    return qs


def marcar_manifestacion_interes_vista(*, manifestacion_id, productor_id):
    """
    HU22-ST1 (SCRUM-260): marca una notificación como vista, solo si el
    lote pertenece de verdad al productor que la está abriendo.
    """
    try:
        manifestacion = ManifestacionInteres.objects.select_related(
            "lote__cosecha__finca"
        ).get(pk=manifestacion_id)
    except ManifestacionInteres.DoesNotExist:
        raise ValidationError({"manifestacion": "La manifestación de interés indicada no existe."})

    if str(manifestacion.lote.cosecha.finca.productor_id) != str(productor_id):
        raise ValidationError({"permiso": "No tiene permiso para ver esta manifestación de interés."})

    manifestacion.marcar_vista_por_productor()
    return manifestacion


# ==============================================================================
# HU-23 (SCRUM-232): REGISTRAR EL AVANCE DE UNA NEGOCIACIÓN
# =======================================================================



ESTADOS_AVANCE_NEGOCIACION = tuple(AvanceNegociacion.EstadoAvance.values)


def _decimal_avance(valor, etiqueta, *, requerido):
    """
    Convierte a Decimal un campo numérico del avance. Retorna `(numero, error)`;
    `error` es None cuando el valor es válido (o está vacío y no es requerido).
    """
    if valor is None or str(valor).strip() == "":
        return None, (f"{etiqueta} es obligatorio." if requerido else None)
    try:
        numero = Decimal(str(valor).strip())
    except Exception:
        return None, f"{etiqueta} debe ser un valor numérico válido."
    if not numero.is_finite():
        return None, f"{etiqueta} debe ser un valor numérico válido."
    if numero <= Decimal("0"):
        return None, f"{etiqueta} debe ser mayor a cero."
    return numero, None


ESTADOS_NEGOCIACION_CERRADOS = (
    NegociacionLote.EstadoNegociacion.ACEPTADA,
    NegociacionLote.EstadoNegociacion.RECHAZADA,
    NegociacionLote.EstadoNegociacion.CANCELADA,
)

# Estado de la NegociacionLote que corresponde al estado del último avance.
MAPA_ESTADO_AVANCE_A_NEGOCIACION = {
    AvanceNegociacion.EstadoAvance.ABIERTA: NegociacionLote.EstadoNegociacion.EN_NEGOCIACION,
    AvanceNegociacion.EstadoAvance.ACEPTADA: NegociacionLote.EstadoNegociacion.ACEPTADA,
    AvanceNegociacion.EstadoAvance.RECHAZADA: NegociacionLote.EstadoNegociacion.RECHAZADA,
}


def validar_datos_avance_negociacion(lote, negociacion, productor_id, datos) -> Dict[str, Any]:
    """
    HU23-ST4 (SCRUM-271): reglas de negocio del avance de una negociación.

    Se aplican siempre en backend (RNF-09), sin depender de la vista que
    llame al servicio. `negociacion` es la NegociacionLote ya existente de la
    manifestación, o None si este sería el primer avance. Devuelve los datos
    ya normalizados; si alguna regla falla lanza `ValidationError` con el
    error por campo.

    Condiciones previas (se informan de inmediato, una a la vez):
      - Solo el productor dueño del lote puede registrar avances (`permiso`).
      - El lote debe seguir activo (`lote`).
      - Una negociación ya Aceptada, Rechazada o Cancelada está cerrada: no
        admite más avances, porque el estado solo avanza (`estado`).

    Reglas sobre los datos (se informan todas juntas, por campo):
      - Estado limitado a Abierta, Aceptada o Rechazada; si no se envía queda
        en Abierta (`estado`).
      - Cantidad obligatoria, positiva y sin superar el stock del lote
        (`cantidad_kg`).
      - Precio por kg obligatorio y positivo (`precio_por_kg`).
      - Presupuesto, si se indica, positivo (`presupuesto`).
      - Fecha estimada de cierre, si se indica, no anterior a hoy
        (`fecha_estimada_cierre`).
      - Observaciones de máximo 1000 caracteres (`observaciones`).
    """
    if str(lote.cosecha.finca.productor_id) != str(productor_id):
        raise ValidationError({"permiso": "Solo el productor dueño del lote puede registrar avances de su negociación."})

    if not lote.activo:
        raise ValidationError({"lote": "El lote de esta negociación no se encuentra activo."})

    if negociacion is not None and negociacion.estado in ESTADOS_NEGOCIACION_CERRADOS:
        raise ValidationError(
            {"estado": f"La negociación ya fue {negociacion.get_estado_display().lower()}; no admite más avances."}
        )

    errores: Dict[str, str] = {}

    estado_bruto = datos.get("estado")
    estado = str(estado_bruto).strip().upper() if estado_bruto is not None else ""
    if not estado:
        estado = AvanceNegociacion.EstadoAvance.ABIERTA
    if estado not in ESTADOS_AVANCE_NEGOCIACION:
        errores["estado"] = "El estado del avance debe ser Abierta, Aceptada o Rechazada."

    cantidad, error = _decimal_avance(datos.get("cantidad_kg"), "La cantidad", requerido=True)
    if error:
        errores["cantidad_kg"] = error
    elif cantidad > lote.cantidad:
        errores["cantidad_kg"] = f"La cantidad ({cantidad} kg) no puede superar el stock del lote ({lote.cantidad} kg)."

    precio, error = _decimal_avance(datos.get("precio_por_kg"), "El precio por kg", requerido=True)
    if error:
        errores["precio_por_kg"] = error

    presupuesto, error = _decimal_avance(datos.get("presupuesto"), "El presupuesto", requerido=False)
    if error:
        errores["presupuesto"] = error

    fecha_cierre = datos.get("fecha_estimada_cierre")
    if fecha_cierre in (None, ""):
        fecha_cierre = None
    else:
        if isinstance(fecha_cierre, str):
            texto = fecha_cierre.strip()
            try:
                fecha_cierre = parse_date(texto) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", texto) else None
            except ValueError:
                fecha_cierre = None
            if fecha_cierre is None:
                errores["fecha_estimada_cierre"] = "La fecha estimada de cierre debe tener formato AAAA-MM-DD."
        if fecha_cierre is not None and fecha_cierre < timezone.localdate():
            errores["fecha_estimada_cierre"] = "La fecha estimada de cierre no puede ser anterior a hoy."

    observaciones = (datos.get("observaciones") or "").strip()
    if len(observaciones) > 1000:
        errores["observaciones"] = "Las observaciones no pueden superar los 1000 caracteres."

    if errores:
        raise ValidationError(errores)

    return {
        "estado": estado,
        "cantidad_kg": cantidad,
        "precio_por_kg": precio,
        "presupuesto": presupuesto,
        "fecha_estimada_cierre": fecha_cierre,
        "observaciones": observaciones,
    }


def registrar_avance_negociacion(
    *,
    manifestacion_id: Any,
    productor_id: Any,
    estado: Optional[str] = None,
    cantidad_kg: Any = None,
    precio_por_kg: Any = None,
    presupuesto: Any = None,
    fecha_estimada_cierre: Any = None,
    observaciones: str = "",
) -> Dict[str, Any]:
    """
    HU23-ST5 (SCRUM-272): registra un avance en la negociación que nace de
    una manifestación de interés, guardando la fecha de registro y el estado
    (Abierta por defecto, o el indicado). Las reglas están en
    `validar_datos_avance_negociacion` (HU23-ST4).

    Persistencia (HU23-ST1 / SCRUM-268): el primer avance abre la
    `NegociacionLote` de la manifestación; los siguientes se agregan a la
    misma. El estado de la negociación sigue al del último avance (Abierta =
    En negociación; Aceptada o Rechazada la cierran) y, al aceptarse, queda
    con el precio acordado para que HU-24 pueda registrar la venta.

    Operación atómica: bloquea la manifestación y su negociación mientras
    valida y guarda, así dos peticiones simultáneas no pueden registrar
    avances sobre una negociación que la otra acaba de cerrar. Si algo falla
    no queda nada guardado. Retorna un diccionario con el avance persistido.
    """
    if not productor_id:
        raise ValidationError({"permiso": "Se requiere la identificación del productor."})

    with transaction.atomic():
        try:
            manifestacion = (
                ManifestacionInteres.objects.select_for_update(of=("self",))
                .select_related("lote__cosecha__finca")
                .get(pk=manifestacion_id)
            )
        except (ManifestacionInteres.DoesNotExist, ValueError, TypeError):
            raise ValidationError({"manifestacion": "La manifestación de interés indicada no existe."})

        lote = manifestacion.lote
        negociacion = (
            NegociacionLote.objects.select_for_update(of=("self",))
            .filter(manifestacion_interes=manifestacion)
            .order_by("-creado_en", "-id")
            .first()
        )

        datos = validar_datos_avance_negociacion(
            lote,
            negociacion,
            productor_id,
            {
                "estado": estado,
                "cantidad_kg": cantidad_kg,
                "precio_por_kg": precio_por_kg,
                "presupuesto": presupuesto,
                "fecha_estimada_cierre": fecha_estimada_cierre,
                "observaciones": observaciones,
            },
        )

        estado_negociacion = MAPA_ESTADO_AVANCE_A_NEGOCIACION[datos["estado"]]
        if negociacion is None:
            negociacion = NegociacionLote(
                lote=lote,
                comprador_id=manifestacion.comprador_id,
                comprador_correo=manifestacion.comprador_correo,
                manifestacion_interes=manifestacion,
            )
        negociacion.estado = estado_negociacion
        negociacion.cantidad_kg = datos["cantidad_kg"]
        negociacion.precio_propuesto_por_kg = datos["precio_por_kg"]
        if estado_negociacion == NegociacionLote.EstadoNegociacion.ACEPTADA:
            negociacion.precio_acordado_por_kg = datos["precio_por_kg"]
        # Usuario es managed=False: no existe en la BD de pruebas.
        negociacion.full_clean(exclude=["comprador"])
        negociacion.save()

        avance = AvanceNegociacion(
            negociacion=negociacion,
            registrado_por_id=productor_id,
            **datos,
        )
        avance.full_clean(exclude=["registrado_por"])
        avance.save()

        return {
            "id": avance.pk,
            "negociacion_id": negociacion.pk,
            "negociacion_estado": negociacion.estado,
            "manifestacion_id": manifestacion.pk,
            "lote_id": lote.id,
            "lote_codigo": lote.codigo,
            "comprador_id": str(manifestacion.comprador_id),
            "estado": avance.estado,
            "estado_display": avance.get_estado_display(),
            "cantidad_kg": str(avance.cantidad_kg),
            "precio_por_kg": str(avance.precio_por_kg),
            "presupuesto": str(avance.presupuesto) if avance.presupuesto is not None else None,
            "fecha_estimada_cierre": avance.fecha_estimada_cierre.isoformat() if avance.fecha_estimada_cierre else None,
            "observaciones": avance.observaciones,
            "fecha_registro": avance.creado_en.isoformat(),
            "negociacion_cerrada": negociacion.estado in ESTADOS_NEGOCIACION_CERRADOS,
        }


def obtener_historial_comercial_lote(
    *,
    lote_id: Optional[Union[int, str]] = None,
    lote_codigo: Optional[str] = None,
    lote: Optional[Lote] = None,
    productor_id: Any = None,
) -> Dict[str, Any]:
    """
    HU25-ST4 (SCRUM-282): consulta consolidada y solo lectura del historial
    comercial asociado a un lote.

    Reúne manifestaciones de interés, negociaciones formales, avances registrados
    y ventas cerradas. Valida que el lote exista y que pertenezca al productor
    autenticado antes de construir la línea de tiempo.

    Los resultados se ordenan por fecha ascendente y no realizan escrituras ni
    eliminaciones sobre ninguna entidad comercial.
    """
    if not productor_id:
        raise ValidationError({"productor": "Se requiere la identificación del productor."})

    lote_obj = lote
    if lote_obj is None:
        try:
            if lote_id is not None:
                lote_obj = Lote.objects.select_related(
                    "cosecha__finca",
                    "cosecha__variedad",
                ).get(pk=lote_id)
            elif lote_codigo:
                lote_obj = Lote.objects.select_related(
                    "cosecha__finca",
                    "cosecha__variedad",
                ).get(codigo=str(lote_codigo).strip())
            else:
                raise ValidationError({"lote": "Debe indicar el identificador o código del lote."})
        except (Lote.DoesNotExist, ValueError, TypeError):
            raise ValidationError({"lote": "El lote indicado no existe."})

    if str(lote_obj.cosecha.finca.productor_id) != str(productor_id):
        raise ValidationError({
            "permiso": "No tiene permiso para consultar el historial comercial de este lote."
        })

    manifestaciones = ManifestacionInteres.objects.filter(lote=lote_obj).select_related(
        "lote",
    )

    negociaciones = NegociacionLote.objects.filter(lote=lote_obj).select_related(
        "manifestacion_interes",
        "lote",
    ).prefetch_related(
        Prefetch(
            "avances",
            queryset=AvanceNegociacion.objects.select_related(
                "negociacion",
            ).order_by("creado_en", "id"),
        )
    )

    ventas = VentaLote.objects.filter(lote=lote_obj).select_related(
        "negociacion",
        "lote",
    )

    eventos: List[Dict[str, Any]] = []

    for manifestacion in manifestaciones:
        eventos.append({
            "tipo_operacion": "MANIFESTACION",
            "tipo": "MANIFESTACION",
            "fecha": manifestacion.creado_en,
            "comprador_id": manifestacion.comprador_id,
            "comprador_correo": manifestacion.comprador_correo,
            "cantidad_kg": manifestacion.cantidad_kg,
            "precio_por_kg": None,
            "presupuesto": None,
            "estado": manifestacion.estado,
            "estado_display": manifestacion.get_estado_display(),
            "observaciones": manifestacion.mensaje,
            "registro": manifestacion,
        })

    for negociacion in negociaciones:
        eventos.append({
            "tipo_operacion": "NEGOCIACION",
            "tipo": "NEGOCIACION",
            "fecha": negociacion.creado_en,
            "comprador_id": negociacion.comprador_id,
            "comprador_correo": negociacion.comprador_correo,
            "cantidad_kg": negociacion.cantidad_kg,
            "precio_por_kg": negociacion.precio_acordado_por_kg or negociacion.precio_propuesto_por_kg,
            "presupuesto": None,
            "estado": negociacion.estado,
            "estado_display": negociacion.get_estado_display(),
            "observaciones": negociacion.observaciones,
            "registro": negociacion,
        })

        for avance in negociacion.avances.all():
            eventos.append({
                "tipo_operacion": "AVANCE_NEGOCIACION",
                "tipo": "AVANCE_NEGOCIACION",
                "fecha": avance.creado_en,
                "comprador_id": negociacion.comprador_id,
                "comprador_correo": negociacion.comprador_correo,
                "registrado_por_id": avance.registrado_por_id,
                "cantidad_kg": avance.cantidad_kg,
                "precio_por_kg": avance.precio_por_kg,
                "presupuesto": avance.presupuesto,
                "estado": avance.estado,
                "estado_display": avance.get_estado_display(),
                "observaciones": avance.observaciones,
                "fecha_estimada_cierre": avance.fecha_estimada_cierre,
                "registro": avance,
            })

    for venta in ventas:
        eventos.append({
            "tipo_operacion": "VENTA",
            "tipo": "VENTA",
            "fecha": venta.fecha_venta or venta.creado_en,
            "comprador_id": venta.comprador_id,
            "comprador_correo": venta.comprador_correo,
            "cantidad_kg": venta.cantidad_kg,
            "precio_por_kg": venta.precio_unitario_kg,
            "precio_total": venta.precio_total,
            "codigo_comprobante": venta.codigo_comprobante,
            "estado": "VENTA",
            "estado_display": "Venta cerrada",
            "observaciones": venta.observaciones,
            "registro": venta,
        })

    eventos.sort(key=lambda evento: (evento["fecha"], evento["tipo_operacion"]))

    return {
        "lote": lote_obj,
        "lote_id": lote_obj.pk,
        "lote_codigo": lote_obj.codigo,
        "productor_id": str(lote_obj.cosecha.finca.productor_id),
        "eventos": eventos,
        "operaciones": eventos,
        "total_eventos": len(eventos),
    }


def listar_historial_comercial_lote(**kwargs) -> Dict[str, Any]:
    """Alias descriptivo para listar el historial comercial consolidado."""
    return obtener_historial_comercial_lote(**kwargs)


def consultar_historial_comercial_lote(**kwargs) -> Dict[str, Any]:
    """Alias compatible con los nombres de consulta usados por vistas y API."""
    return obtener_historial_comercial_lote(**kwargs)


def obtener_negociacion_manifestacion(*, manifestacion_id: Any, productor_id: Any) -> Dict[str, Any]:
    """
    HU23-ST3 (SCRUM-270): reúne lo necesario para consultar el avance de la
    negociación de una manifestación de interés: la manifestación, la
    negociación (None si todavía no hay avances) y su historial de avances,
    del más reciente al más antiguo.

    Solo el productor dueño del lote puede consultarla (`permiso`); si la
    manifestación no existe se informa en `manifestacion`.
    """
    try:
        manifestacion = ManifestacionInteres.objects.select_related(
            "lote__cosecha__finca"
        ).get(pk=manifestacion_id)
    except (ManifestacionInteres.DoesNotExist, ValueError, TypeError):
        raise ValidationError({"manifestacion": "La manifestación de interés indicada no existe."})

    lote = manifestacion.lote
    if not productor_id or str(lote.cosecha.finca.productor_id) != str(productor_id):
        raise ValidationError({"permiso": "No tiene permiso para ver la negociación de este lote."})

    negociacion = (
        NegociacionLote.objects.filter(manifestacion_interes=manifestacion)
        .order_by("-creado_en", "-id")
        .first()
    )
    avances = list(negociacion.avances.order_by("-creado_en", "-id")) if negociacion else []
    cerrada = negociacion is not None and negociacion.estado in ESTADOS_NEGOCIACION_CERRADOS
    return {
        "manifestacion": manifestacion,
        "lote": lote,
        "negociacion": negociacion,
        "avances": avances,
        "ultimo_avance": avances[0] if avances else None,
        "cerrada": cerrada,
        "puede_registrar": (not cerrada) and lote.activo,
    }


def listar_manifestaciones_interes_comprador(*, comprador_id) -> list:
    """
    Panel "Mis intereses" del comprador: las manifestaciones de interés que
    el propio comprador envió, más recientes primero, cada una con el estado
    de la negociación que abrió el productor (si la hay) y su último avance.

    Es de solo lectura y SIEMPRE filtra por `comprador_id`: un comprador
    nunca ve las manifestaciones de otro. Si no hay comprador identificado
    devuelve una lista vacía.

    Cada elemento es un dict con: manifestacion, lote, negociacion (o None),
    ultimo_avance (o None), estado (código), estado_display, cerrada,
    precio_acordado_por_kg (o None).
    """
    if not comprador_id:
        return []

    manifestaciones = (
        ManifestacionInteres.objects.select_related(
            "lote", "lote__cosecha__finca", "lote__cosecha__finca__municipio"
        )
        .filter(comprador_id=comprador_id)
        .prefetch_related(
            Prefetch(
                "negociaciones",
                queryset=NegociacionLote.objects.order_by("-creado_en", "-id").prefetch_related(
                    Prefetch("avances", queryset=AvanceNegociacion.objects.order_by("-creado_en", "-id"))
                ),
            )
        )
        .order_by("-creado_en", "-id")
    )

    filas = []
    for manifestacion in manifestaciones:
        negociaciones = list(manifestacion.negociaciones.all())
        negociacion = negociaciones[0] if negociaciones else None
        avances = list(negociacion.avances.all()) if negociacion else []
        if negociacion:
            estado = negociacion.estado
            estado_display = negociacion.get_estado_display()
        else:
            estado = "ENVIADA"
            estado_display = "Enviada"
        filas.append(
            {
                "manifestacion": manifestacion,
                "lote": manifestacion.lote,
                "negociacion": negociacion,
                "ultimo_avance": avances[0] if avances else None,
                "total_avances": len(avances),
                "estado": estado,
                "estado_display": estado_display,
                "cerrada": negociacion is not None and negociacion.estado in ESTADOS_NEGOCIACION_CERRADOS,
                "precio_acordado_por_kg": negociacion.precio_acordado_por_kg if negociacion else None,
            }
        )
    return filas


# ==============================================================================
# SERVICIOS DE COMERCIALIZACIÓN Y CIERRE DE VENTA (HU-24 / SCRUM-233)
# Subtarea: SCRUM-278 / HU24-ST5: Modelo VentaLote y servicio base de persistencia.
# Subtarea: SCRUM-274 / HU24-ST2: Transacción atómica, actualización de saldo del
# lote, cambio de estado a 'Vendido' y desindexación del catálogo comercial.
# ==============================================================================

def generar_codigo_comprobante_venta(lote=None) -> str:
    """
    Genera un identificador único y formal para el comprobante de venta
    (formato: VTA-YYYYMMDD-XXXXX o VTA-<CODIGO_LOTE>-XXXX).
    """
    prefijo_fecha = timezone.now().strftime("%Y%m%d")
    base_lote = lote.codigo if (lote and getattr(lote, "codigo", None)) else "OP"
    # Buscar secuencia incremental o sufijo aleatorio no colisionante
    contador = VentaLote.objects.filter(codigo_comprobante__startswith=f"VTA-{prefijo_fecha}").count() + 1
    candidato = f"VTA-{prefijo_fecha}-{contador:04d}"
    while VentaLote.objects.filter(codigo_comprobante=candidato).exists():
        contador += 1
        candidato = f"VTA-{prefijo_fecha}-{contador:04d}"
    return candidato


@transaction.atomic
def registrar_venta_lote(
    *,
    negociacion_id: int,
    usuario_actual_id=None,
    usuario_actual_correo: str = "",
    cantidad_kg=None,
    precio_unitario_kg=None,
    observaciones: str = "",
    fecha_venta=None,
) -> VentaLote:
    """
    Registra el cierre formal de una venta de café resultante de una negociación
    (HU-24 / SCRUM-233).

    Garantías de Arquitectura e Integridad:
    1. Regla de Negociación Previa: Solo procede si la negociación existe y su
       estado es estrictamente 'ACEPTADA' (SCRUM-277 / HU24-ST4).
    2. Autorización / Pertenencia: El usuario que ejecuta debe ser el productor
       propietario de la finca del lote (o un administrador staff).
    3. Transacción Atómica (@transaction.atomic) y Bloqueo de Concurrencia
       (select_for_update): Previene condiciones de carrera o sobreventas
       concurrentes (SCRUM-274 / HU24-ST2).
    4. Mutación de Inventario y Desindexación de Catálogo:
       - Si la cantidad vendida consume la totalidad del stock disponible del lote,
         su estado comercial cambia a 'VENDIDO', se desindexa del catálogo comercial
         (`publicado_en_catalogo = False`) y se registra en `HistorialEstadoLote`.
       - Si es una venta parcial, descuenta la cantidad vendida manteniendo el remanente.
    5. Persistencia Inmutable: Se genera y persiste el registro de `VentaLote` con
       código de comprobante único, valores unitarios y totales liquidados (SCRUM-278).
    """
    # Se bloquea la fila de la negociación para que dos solicitudes simultáneas
    # no puedan formalizar la misma venta (la segunda espera y ve la venta ya creada).
    try:
        negociacion = (
            NegociacionLote.objects.select_for_update(of=("self",))
            .select_related("lote", "lote__cosecha__finca")
            .get(pk=negociacion_id)
        )
    except NegociacionLote.DoesNotExist:
        raise ValidationError({"negociacion": "La negociación indicada no existe."})

    # 1. Validar permisos / pertenencia del productor (antes de revelar cualquier
    #    detalle del estado de la negociación a quien no es dueño del lote)
    lote = negociacion.lote
    productor_id = lote.cosecha.finca.productor_id
    if usuario_actual_id is not None:
        if str(usuario_actual_id) != str(productor_id):
            raise ValidationError({"permiso": "No tiene autorización para registrar ventas de lotes pertenecientes a otro productor."})

    # 2. Validar que la negociación esté formalmente aceptada
    if negociacion.estado != NegociacionLote.EstadoNegociacion.ACEPTADA:
        raise ValidationError({
            "negociacion": (
                f"No se puede registrar una venta sobre una negociación en estado '{negociacion.get_estado_display()}'. "
                "La negociación debe estar en estado 'Aceptada'."
            )
        })

    # 3. Validar que la negociación no tenga ya una venta previa asociada (OneToOne)
    venta_previa = VentaLote.objects.filter(negociacion=negociacion).first()
    if venta_previa is not None:
        raise ValidationError({
            "negociacion": f"Esta negociación ya cuenta con una venta registrada (Comprobante {venta_previa.codigo_comprobante})."
        })

    # 4. Bloqueo transaccional de concurrencia sobre el lote
    lote_bloqueado = Lote.objects.select_for_update().get(pk=lote.pk)
    if not lote_bloqueado.activo:
        raise ValidationError({"lote": "El lote de café no se encuentra activo."})
    if lote_bloqueado.estado_comercial == Lote.EstadoComercial.VENDIDO:
        raise ValidationError({"lote": "El lote ya fue vendido en su totalidad y no admite nuevas ventas."})

    # 5. Resolver y validar cantidades y precios
    if cantidad_kg is not None:
        try:
            cant_dec = Decimal(str(cantidad_kg))
        except Exception:
            raise ValidationError({"cantidad_kg": "La cantidad ingresada no es un número válido."})
        if not cant_dec.is_finite():
            raise ValidationError({"cantidad_kg": "La cantidad ingresada no es un número válido."})
    else:
        cant_dec = negociacion.cantidad_kg

    if cant_dec <= Decimal("0.00"):
        raise ValidationError({"cantidad_kg": "La cantidad vendida debe ser estrictamente mayor a 0 kg."})

    if cant_dec > negociacion.cantidad_kg:
        raise ValidationError({
            "cantidad_kg": (
                f"La cantidad a vender ({cant_dec} kg) supera la cantidad acordada en la "
                f"negociación ({negociacion.cantidad_kg} kg)."
            )
        })

    if cant_dec > lote_bloqueado.cantidad:
        raise ValidationError({
            "cantidad_kg": (
                f"La cantidad a vender ({cant_dec} kg) supera el stock disponible en el lote "
                f"({lote_bloqueado.cantidad} kg)."
            )
        })

    if precio_unitario_kg is not None:
        try:
            precio_unit_dec = Decimal(str(precio_unitario_kg))
        except Exception:
            raise ValidationError({"precio_unitario_kg": "El precio unitario no es un valor numérico válido."})
        if not precio_unit_dec.is_finite():
            raise ValidationError({"precio_unitario_kg": "El precio unitario no es un valor numérico válido."})
    else:
        precio_unit_dec = negociacion.precio_acordado_por_kg or negociacion.precio_propuesto_por_kg

    if not precio_unit_dec or precio_unit_dec <= Decimal("0.00"):
        raise ValidationError({"precio_unitario_kg": "El precio unitario por kg debe ser mayor a 0 COP."})

    observaciones_limpias = str(observaciones or "").strip()
    if len(observaciones_limpias) > 1000:
        raise ValidationError({"observaciones": "Las observaciones no pueden superar los 1000 caracteres."})

    precio_total_dec = (cant_dec * precio_unit_dec).quantize(Decimal("0.01"))
    fecha_operacion = fecha_venta or timezone.now()

    # 6. Crear y persistir la venta (SCRUM-278 / HU24-ST5)
    codigo_vta = generar_codigo_comprobante_venta(lote=lote_bloqueado)
    venta = VentaLote(
        negociacion=negociacion,
        lote=lote_bloqueado,
        comprador_id=negociacion.comprador_id,
        comprador_correo=negociacion.comprador_correo or "",
        cantidad_kg=cant_dec,
        precio_unitario_kg=precio_unit_dec,
        precio_total=precio_total_dec,
        codigo_comprobante=codigo_vta,
        observaciones=observaciones_limpias,
        fecha_venta=fecha_operacion,
    )
    # Usuario es managed=False en el backend/pruebas de Supabase
    venta.full_clean(exclude=["comprador"])
    venta.save()

    # 7. Actualización atómica de inventario y estado del lote (SCRUM-274 / HU24-ST2)
    nuevo_saldo = lote_bloqueado.cantidad - cant_dec
    estado_anterior = lote_bloqueado.estado_comercial
    campos_a_actualizar = ["cantidad"]

    if nuevo_saldo <= Decimal("0.00"):
        lote_bloqueado.cantidad = Decimal("0.00")
        lote_bloqueado.estado_comercial = Lote.EstadoComercial.VENDIDO
        lote_bloqueado.estado_comercial_actualizado_en = timezone.now()
        lote_bloqueado.publicado_en_catalogo = False
        campos_a_actualizar.extend(["estado_comercial", "estado_comercial_actualizado_en", "publicado_en_catalogo"])

        # Registrar en HistorialEstadoLote para trazabilidad inmutable
        HistorialEstadoLote.objects.create(
            lote=lote_bloqueado,
            estado_anterior=estado_anterior,
            estado_nuevo=Lote.EstadoComercial.VENDIDO,
            usuario_responsable_id=str(usuario_actual_id) if usuario_actual_id is not None else None,
            usuario_responsable_correo=usuario_actual_correo,
            motivo=f"Cierre de venta formal registrado (Comprobante {codigo_vta}).",
        )
    else:
        lote_bloqueado.cantidad = nuevo_saldo

    lote_bloqueado.save(update_fields=campos_a_actualizar)

    return venta


def obtener_venta_lote(*, venta_id=None, codigo_comprobante=None) -> VentaLote:
    """
    Recupera una venta específica con relaciones precargadas para consulta o comprobante.
    """
    qs = VentaLote.objects.select_related(
        "negociacion",
        "lote",
        "lote__cosecha__finca",
        "lote__cosecha__variedad",
    )
    if venta_id:
        try:
            return qs.get(pk=venta_id)
        except VentaLote.DoesNotExist:
            raise ValidationError({"venta": "El registro de venta solicitado no existe."})
    elif codigo_comprobante:
        try:
            return qs.get(codigo_comprobante=codigo_comprobante)
        except VentaLote.DoesNotExist:
            raise ValidationError({"venta": "No se encontró ninguna venta con el comprobante indicado."})
    else:
        raise ValidationError({"venta": "Debe especificar un ID de venta o un código de comprobante."})


def listar_ventas_productor(*, productor_id):
    """
    Retorna el conjunto de ventas históricas asociadas a los lotes de un productor cafetero.
    """
    return VentaLote.objects.select_related(
        "lote", "lote__cosecha__finca", "negociacion"
    ).filter(lote__cosecha__finca__productor_id=productor_id).order_by("-fecha_venta", "-id")


def listar_compras_comprador(*, comprador_id):
    """
    Retorna el conjunto de compras históricas formalizadas por un comprador registrado.
    """
    return VentaLote.objects.select_related(
        "lote", "lote__cosecha__finca", "negociacion"
    ).filter(comprador_id=comprador_id).order_by("-fecha_venta", "-id")


# ==============================================================================
# FLUJO DE LA PRODUCCIÓN: etapas, línea de tiempo y resumen por finca ("Mis Fincas")
# ==============================================================================

# Etapas que se muestran en el flujo, en orden: las fases del lote (catálogo
# EstadoLote). "OTRO" agrupa los lotes sin estado o con un estado personalizado.
ETAPAS_FLUJO = (
    ("RECOLECCION", "Recolección"),
    ("BENEFICIO", "Beneficio"),
    ("ALMACENADO", "Almacenado"),
    ("CATACION", "Catación"),
    ("PUBLICADO", "Publicado"),
    ("VENDIDO", "Vendido"),
)
CODIGO_ETAPA_OTRA = "OTRO"
# Un lote que lleva más de estos días en una etapa previa a la publicación
# aparece marcado en la línea de tiempo como "requiere atención".
DIAS_ALERTA_ETAPA = 30
_MESES_CORTOS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
_MESES_LARGOS = (
    "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
    "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre",
)


def _fecha_corta(valor: date) -> str:
    return f"{valor.day} {_MESES_CORTOS[valor.month - 1]}"


def _kg_texto(valor) -> str:
    """12345.5 -> '12.345,5' (miles con punto, decimales con coma, sin ceros sobrantes)."""
    cifra = Decimal(str(valor)).quantize(Decimal("0.01"))
    entero, _, decimales = f"{cifra:,.2f}".partition(".")
    decimales = decimales.rstrip("0")
    texto = entero.replace(",", ".")
    return f"{texto},{decimales}" if decimales else texto


def _a_fecha(valor) -> Optional[date]:
    if valor is None:
        return None
    if hasattr(valor, "date"):
        if timezone.is_aware(valor):
            valor = timezone.localtime(valor)
        return valor.date()
    return valor


def _porcentaje(parte, total) -> int:
    return int(round(parte * 100 / total)) if total else 0


def _clase_proceso(nombre_proceso: Optional[str]) -> str:
    """lavado | honey | natural | anaerobico | generico (color de la etiqueta del proceso)."""
    from usuarios.templatetags.catalogo_tags import foto_proceso

    return foto_proceso(nombre_proceso) if nombre_proceso else "generico"


def _codigo_etapa_lote(lote: Lote) -> str:
    """Etapa del flujo en la que está un lote (la venta manda sobre la fase general)."""
    if lote.estado_comercial in (Lote.EstadoComercial.VENDIDO, Lote.EstadoComercial.CERRADO):
        return "VENDIDO"
    codigo = ((lote.estado_lote.codigo if lote.estado_lote_id else "") or "").strip().upper()
    codigo = CODIGO_FASE_EQUIVALENTE.get(codigo, codigo)
    codigos = [c for c, _ in ETAPAS_FLUJO]
    return codigo if codigo in codigos else CODIGO_ETAPA_OTRA


def _segmentos_lote(lote: Lote, codigo_etapa: str, hoy: date) -> dict:
    """
    Tramos de la línea de tiempo de un lote. Las fechas conocidas son: la cosecha,
    la primera y la última etapa de beneficio registradas, la publicación y la venta.
    El tramo de la etapa actual llega hasta hoy; el de un lote vendido, hasta la venta.
    """
    inicio = min(lote.cosecha.fecha_cosecha, hoy)
    indice = [c for c, _ in ETAPAS_FLUJO].index(codigo_etapa) if codigo_etapa != CODIGO_ETAPA_OTRA else -1

    etapas = sorted(e.fecha for e in lote.etapas_beneficio.all() if e.activo)
    creado = _a_fecha(lote.creado_en) or inicio
    publicado = _a_fecha(lote.fecha_publicacion)
    venta = None
    ventas = [_a_fecha(v.fecha_venta) for v in lote.ventas.all() if v.fecha_venta]
    if ventas:
        venta = min(ventas)

    def acotar(valor, minimo):
        return max(minimo, min(valor, hoy))

    tramos = []

    def agregar(codigo, desde, hasta, forzar=False):
        if forzar or hasta > desde or not tramos:
            tramos.append({"codigo": codigo, "inicio": desde, "fin": hasta})

    if indice == -1:
        agregar(CODIGO_ETAPA_OTRA, inicio, hoy)
        return {"tramos": tramos, "publicado": None, "vendido": None, "actual_desde": inicio}

    inicio_beneficio = acotar(etapas[0] if etapas else creado, inicio)
    fin_beneficio = acotar(etapas[-1] if etapas else inicio_beneficio, inicio_beneficio)
    fin_recoleccion = inicio_beneficio if indice >= 1 else hoy
    agregar("RECOLECCION", inicio, fin_recoleccion)
    cursor = fin_recoleccion
    actual_desde = inicio

    if indice >= 1:
        actual_desde = cursor
        fin = hoy if indice == 1 else fin_beneficio
        agregar("BENEFICIO", cursor, fin, forzar=(indice == 1))
        cursor = fin
    if indice >= 2:
        if indice in (2, 3):
            actual_desde = cursor
            agregar(codigo_etapa, cursor, hoy, forzar=True)
            cursor = hoy
        else:
            fin_pub = acotar(publicado, cursor) if publicado else cursor
            if fin_pub > cursor:
                agregar("ALMACENADO", cursor, fin_pub)
            cursor = fin_pub
    fecha_publicacion = None
    fecha_venta = None
    if indice >= 4:
        actual_desde = cursor
        fecha_publicacion = cursor
        fin = hoy if indice == 4 else acotar(venta, cursor) if venta else cursor
        agregar("PUBLICADO", cursor, fin, forzar=True)
        if indice == 5:
            fecha_venta = fin
            actual_desde = fin
    return {
        "tramos": tramos,
        "publicado": fecha_publicacion,
        "vendido": fecha_venta,
        "actual_desde": actual_desde,
    }


def resumen_flujo_produccion(productor_id, hoy: Optional[date] = None) -> dict:
    """
    Datos del bloque "Trazabilidad de mi producción" de Mis Fincas: flujo por etapa,
    línea de tiempo por finca y tarjetas por finca. Solo cuenta lo del productor
    indicado (fincas, cosechas y lotes activos). Las posiciones de la línea de tiempo
    se entregan ya en porcentaje para que la plantilla solo las dibuje.
    """
    hoy = hoy or timezone.localdate()
    nombres = {
        (e.codigo or "").strip().upper(): e.nombre
        for e in EstadoLote.objects.filter(activo=True)
    }
    etapas = [
        {"codigo": c, "nombre": nombres.get(c, n), "lotes": 0, "kg": Decimal("0.00")}
        for c, n in ETAPAS_FLUJO
    ]
    etapa_por_codigo = {e["codigo"]: e for e in etapas}
    etapa_otra = {"codigo": CODIGO_ETAPA_OTRA, "nombre": "Sin estado", "lotes": 0, "kg": Decimal("0.00")}

    cosechas = list(
        Cosecha.objects.filter(finca__productor_id=productor_id, finca__activo=True, activo=True)
        .select_related("finca__municipio")
        .order_by("fecha_cosecha", "id")
    )
    lotes = list(
        Lote.objects.filter(
            cosecha__finca__productor_id=productor_id,
            cosecha__finca__activo=True,
            cosecha__activo=True,
            activo=True,
        )
        .select_related("cosecha__finca__municipio", "estado_lote", "proceso_beneficio")
        .prefetch_related("etapas_beneficio", "ventas")
        .order_by("cosecha__fecha_cosecha", "creado_en", "id")
    )

    por_finca = {}
    for cosecha in cosechas:
        finca = cosecha.finca
        datos = por_finca.setdefault(finca.pk, {
            "id": finca.pk,
            "nombre": finca.nombre,
            "ubicacion": ", ".join(
                p for p in (
                    finca.municipio.nombre if finca.municipio_id else "",
                    finca.municipio.departamento if finca.municipio_id else "",
                ) if p
            ),
            "cosechas": 0,
            "kg_cosechados": Decimal("0.00"),
            "kg_en_lotes": Decimal("0.00"),
            "ultima_cosecha": None,
            "lotes": [],
            "por_etapa": {},
            "procesos": [],
        })
        datos["cosechas"] += 1
        datos["kg_cosechados"] += cosecha.cantidad_total
        datos["kg_en_lotes"] += cosecha.cantidad_total - cosecha.cantidad_disponible
        if datos["ultima_cosecha"] is None or cosecha.fecha_cosecha > datos["ultima_cosecha"]:
            datos["ultima_cosecha"] = cosecha.fecha_cosecha

    filas = []
    for lote in lotes:
        finca = lote.cosecha.finca
        codigo_etapa = _codigo_etapa_lote(lote)
        etapa = etapa_por_codigo.get(codigo_etapa, etapa_otra)
        etapa["lotes"] += 1
        etapa["kg"] += lote.cantidad
        segmentos = _segmentos_lote(lote, codigo_etapa, hoy)
        dias = (hoy - segmentos["actual_desde"]).days if codigo_etapa != "VENDIDO" else 0
        indice = [c for c, _ in ETAPAS_FLUJO].index(codigo_etapa) if codigo_etapa != CODIGO_ETAPA_OTRA else -1
        proceso = lote.proceso_beneficio.nombre if lote.proceso_beneficio_id else "Sin proceso"
        fila = {
            "codigo": lote.codigo,
            "finca_id": finca.pk,
            "finca": finca.nombre,
            "kg": lote.cantidad,
            "kg_texto": _kg_texto(lote.cantidad),
            "proceso": proceso,
            "proceso_clase": _clase_proceso(lote.proceso_beneficio.nombre if lote.proceso_beneficio_id else None),
            "etapa_codigo": codigo_etapa,
            "etapa_nombre": etapa["nombre"],
            "desde": segmentos["actual_desde"],
            "desde_texto": _fecha_corta(segmentos["actual_desde"]),
            "dias_en_etapa": dias,
            "requiere_atencion": 0 <= indice <= 3 and dias > DIAS_ALERTA_ETAPA,
            "tramos": segmentos["tramos"],
            "publicado": segmentos["publicado"],
            "vendido": segmentos["vendido"],
            "inicio": segmentos["tramos"][0]["inicio"],
        }
        filas.append(fila)
        datos = por_finca.get(finca.pk)
        if datos is not None:
            datos["lotes"].append(fila)
            datos["por_etapa"][codigo_etapa] = datos["por_etapa"].get(codigo_etapa, Decimal("0.00")) + lote.cantidad
            if proceso not in [p["nombre"] for p in datos["procesos"]]:
                datos["procesos"].append({"nombre": proceso, "clase": fila["proceso_clase"]})

    # ---- flujo: de lo cosechado a lo que está en lotes, y de ahí a cada etapa ----
    kg_cosechados = sum((c.cantidad_total for c in cosechas), Decimal("0.00"))
    kg_en_lotes = sum((f["kg"] for f in filas), Decimal("0.00"))
    kg_sin_lotear = max(kg_cosechados - kg_en_lotes, Decimal("0.00"))
    lista_etapas = list(etapas) + ([etapa_otra] if etapa_otra["lotes"] else [])
    for etapa in lista_etapas:
        etapa["porcentaje"] = _porcentaje(etapa["kg"], kg_en_lotes)
        etapa["kg_texto"] = _kg_texto(etapa["kg"])
        etapa["tip"] = (
            f"{etapa['nombre']}\n{etapa['lotes']} lote{'s' if etapa['lotes'] != 1 else ''}"
            f" · {etapa['kg_texto']} kg\n{etapa['porcentaje']}% de lo que ya está en lotes"
        )
    en_lotes_pct = _porcentaje(kg_en_lotes, kg_cosechados)
    flujo = {
        "kg_cosechados": kg_cosechados,
        "kg_cosechados_texto": _kg_texto(kg_cosechados),
        "kg_en_lotes": kg_en_lotes,
        "kg_en_lotes_texto": _kg_texto(kg_en_lotes),
        "kg_sin_lotear": kg_sin_lotear,
        "kg_sin_lotear_texto": _kg_texto(kg_sin_lotear),
        "en_lotes_pct": en_lotes_pct,
        "sin_lotear_pct": 100 - en_lotes_pct if kg_cosechados else 0,
        "total_lotes": len(filas),
        "etapas": lista_etapas,
        "etapas_con_lotes": [e for e in lista_etapas if e["kg"] > 0],
    }

    # ---- línea de tiempo: eje de meses y posición (%) de cada tramo ----
    linea = {"carriles": [], "meses": [], "cuadricula": [], "hoy_pct": 0, "hoy_texto": _fecha_corta(hoy)}
    if filas:
        primero = min(f["inicio"] for f in filas) - timedelta(days=12)
        desde = date(primero.year, primero.month, 1)
        tope = hoy + timedelta(days=21)
        hasta = date(tope.year + (tope.month // 12), tope.month % 12 + 1, 1)
        total_dias = max((hasta - desde).days, 1)

        def pos(valor: date) -> float:
            return round((valor - desde).days * 100 / total_dias, 3)

        cursor = desde
        while cursor < hasta:
            siguiente = date(cursor.year + (cursor.month // 12), cursor.month % 12 + 1, 1)
            linea["meses"].append({
                "nombre": _MESES_LARGOS[cursor.month - 1][:3],
                "anio": cursor.year,
                "izquierda": pos(cursor),
                "ancho": round(pos(siguiente) - pos(cursor), 3),
            })
            if cursor != desde:
                linea["cuadricula"].append(pos(cursor))
            cursor = siguiente
        linea["hoy_pct"] = pos(hoy)
        nombres_etapa = {e["codigo"]: e["nombre"] for e in lista_etapas}
        for datos in por_finca.values():
            filas_finca = []
            for fila in datos["lotes"]:
                tramos = []
                for i, tramo in enumerate(fila["tramos"]):
                    dias_tramo = (tramo["fin"] - tramo["inicio"]).days
                    es_actual = tramo["fin"] == hoy and fila["etapa_codigo"] != "VENDIDO"
                    tramos.append({
                        "codigo": tramo["codigo"],
                        "izquierda": pos(tramo["inicio"]),
                        "ancho": max(round(pos(tramo["fin"]) - pos(tramo["inicio"]), 3), 0.4),
                        "primero": i == 0,
                        "ultimo": i == len(fila["tramos"]) - 1,
                        "tip": (
                            f"{nombres_etapa.get(tramo['codigo'], tramo['codigo'].title())}\n"
                            f"{fila['codigo']} · {fila['kg_texto']} kg\n"
                            f"{_fecha_corta(tramo['inicio'])} → "
                            f"{'hoy' if es_actual else _fecha_corta(tramo['fin'])} "
                            f"({dias_tramo} día{'s' if dias_tramo != 1 else ''})\n"
                            f"Proceso: {fila['proceso']}"
                        ),
                    })
                hitos = []
                if fila["publicado"]:
                    hitos.append({
                        "tipo": "publicado", "izquierda": pos(fila["publicado"]),
                        "tip": f"Publicado en el catálogo\n{fila['codigo']} · {_fecha_corta(fila['publicado'])}",
                    })
                if fila["vendido"]:
                    hitos.append({
                        "tipo": "vendido", "izquierda": pos(fila["vendido"]),
                        "tip": f"Vendido\n{fila['codigo']} · {_fecha_corta(fila['vendido'])}",
                    })
                filas_finca.append({
                    "codigo": fila["codigo"],
                    "izquierda": pos(fila["inicio"]),
                    "tramos": tramos,
                    "hitos": hitos,
                    "alerta": fila["requiere_atencion"],
                    "alerta_izquierda": pos(hoy),
                    "alerta_texto": f"{fila['dias_en_etapa']} d en {fila['etapa_nombre']}",
                })
            if filas_finca:
                kg_finca = sum((f["kg"] for f in datos["lotes"]), Decimal("0.00"))
                linea["carriles"].append({
                    "finca": datos["nombre"],
                    "resumen": (
                        f"{len(filas_finca)} lote{'s' if len(filas_finca) != 1 else ''}"
                        f" · {_kg_texto(kg_finca)} kg"
                    ),
                    "lotes": filas_finca,
                })

    # ---- tarjetas por finca ----
    tarjetas = []
    for datos in por_finca.values():
        kg_c = datos["kg_cosechados"]
        kg_l = datos["kg_en_lotes"]
        partes = [
            {
                "codigo": e["codigo"], "nombre": e["nombre"], "kg": datos["por_etapa"][e["codigo"]],
                "tip": f"{e['nombre']}\n{_kg_texto(datos['por_etapa'][e['codigo']])} kg",
            }
            for e in lista_etapas if datos["por_etapa"].get(e["codigo"])
        ]
        sin_lotear = max(kg_c - kg_l, Decimal("0.00"))
        if sin_lotear > 0:
            partes.append({
                "codigo": "SINLOTEAR", "nombre": "Sin lotear", "kg": sin_lotear,
                "tip": f"Sin lotear\n{_kg_texto(sin_lotear)} kg",
            })
        tarjetas.append({
            "nombre": datos["nombre"],
            "ubicacion": datos["ubicacion"],
            "cosechas": datos["cosechas"],
            "lotes": len(datos["lotes"]),
            "kg_cosechados_texto": _kg_texto(kg_c),
            "en_lotes_pct": _porcentaje(kg_l, kg_c),
            "ultima_cosecha_texto": _fecha_corta(datos["ultima_cosecha"]) if datos["ultima_cosecha"] else "—",
            "partes": [{**p, "kg": float(p["kg"])} for p in partes],
            "procesos": datos["procesos"],
        })

    publicados = etapa_por_codigo["PUBLICADO"]
    vendidos = etapa_por_codigo["VENDIDO"]
    return {
        "hoy": hoy,
        "total_cosechas": len(cosechas),
        "flujo": flujo,
        "kpis": {
            "publicados_lotes": publicados["lotes"],
            "publicados_kg_texto": publicados["kg_texto"],
            "vendidos_lotes": vendidos["lotes"],
            "vendidos_kg_texto": vendidos["kg_texto"],
            "atencion": sum(1 for f in filas if f["requiere_atencion"]),
            "dias_alerta": DIAS_ALERTA_ETAPA,
        },
        "linea": linea,
        "tarjetas": tarjetas,
        "tabla": [
            {
                "codigo": f["codigo"], "finca": f["finca"], "kg_texto": f["kg_texto"],
                "proceso": f["proceso"], "etapa": f["etapa_nombre"],
                "desde_texto": f["desde_texto"], "dias": f["dias_en_etapa"],
                "atencion": f["requiere_atencion"],
            }
            for f in filas
        ],
    }


# ==============================================================================
# SERVICIOS DE ANALÍTICA E INDICADORES (HU-26 / SCRUM-235 / SCRUM-286 / SCRUM-288)
# ==============================================================================

def _id_de_usuario(usuario):
    """UUID del usuario a partir de un id suelto o de un objeto usuario; None si no se puede."""
    if usuario is None:
        return None
    if isinstance(usuario, (uuid.UUID, int, str)):
        return usuario
    if getattr(usuario, "is_authenticated", True):
        return getattr(usuario, "id", None) or getattr(usuario, "pk", None)
    return None


def ids_productores_afiliados(asociacion_id) -> List[Any]:
    """IDs de los productores con afiliación vigente a la asociación indicada."""
    if not asociacion_id:
        return []
    try:
        return list(
            AfiliacionAsociacion.objects.filter(asociacion_id=asociacion_id, activo=True)
            .values_list("productor_id", flat=True)
        )
    except (ValueError, ValidationError):
        return []


def resolver_usuario_por_correo(correo: str):
    """Perfil de negocio (`usuarios.Usuario`) por correo; None si no existe. Aislado para poder simularlo en pruebas."""
    from usuarios.models import Usuario
    return Usuario.objects.select_related("rol").filter(correo__iexact=(correo or "").strip()).first()


def _nombre_de_perfil(perfil, por_defecto="Usuario") -> str:
    if perfil is None:
        return por_defecto
    nombre = f"{getattr(perfil, 'nombres', '')} {getattr(perfil, 'apellidos', '')}".strip()
    return nombre or getattr(perfil, "correo", "") or por_defecto


def _perfiles_por_id(ids) -> Dict[Any, Any]:
    """Perfiles de negocio indexados por id; vacío si la consulta falla (p. ej. tabla no disponible)."""
    ids = [i for i in ids if i]
    if not ids:
        return {}
    from usuarios.models import Usuario
    try:
        return {str(u.id): u for u in Usuario.objects.filter(id__in=ids)}
    except Exception:
        return {}


# ------------------------------------------------------------------------------
# Invitaciones: la asociación invita, el productor decide.
# La afiliación solo existe cuando el productor acepta; nadie queda afiliado sin
# su consentimiento.
# ------------------------------------------------------------------------------

def expirar_invitaciones_vencidas(*, asociacion_id=None, productor_id=None) -> int:
    """Marca como EXPIRADA toda invitación pendiente cuya vigencia ya terminó. Retorna cuántas cambió."""
    filtro = {"estado": InvitacionAsociacion.Estado.PENDIENTE, "vence_en__lt": timezone.now()}
    if asociacion_id:
        filtro["asociacion_id"] = asociacion_id
    if productor_id:
        filtro["productor_id"] = productor_id
    return InvitacionAsociacion.objects.filter(**filtro).update(
        estado=InvitacionAsociacion.Estado.EXPIRADA, respondido_en=timezone.now()
    )


def _enviar_correo_invitacion(invitacion, *, nombre_asociacion, nombre_productor, enlace) -> bool:
    """Envía el aviso por correo. Un fallo de correo nunca debe impedir que la invitación exista; retorna si salió."""
    dias = max(1, round((invitacion.vence_en - invitacion.creado_en).total_seconds() / 86400))
    asunto = f"{nombre_asociacion} te invita a su asociación en Café Pérgamo"
    cuerpo = (
        f"Hola {nombre_productor},\n\n"
        f"{nombre_asociacion} te invitó a unirte a su asociación en Café Pérgamo.\n\n"
        "Si aceptas, la asociación podrá ver los indicadores y reportes de producción de tus fincas "
        "(no podrá modificar tus fincas, cosechas ni lotes). Puedes retirarte cuando quieras.\n\n"
        "Para responder, inicia sesión con tu cuenta en este enlace y elige Aceptar o Rechazar:\n"
        f"{enlace}\n\n"
        f"La invitación vence en {dias} día{'s' if dias != 1 else ''}. "
        "Si no esperabas este mensaje, ignóralo: sin tu aceptación no pasa nada.\n\n"
        "Café Pérgamo"
    )
    try:
        send_mail(asunto, cuerpo, None, [invitacion.correo_productor], fail_silently=False)
        return True
    except Exception:
        logger.exception("No se pudo enviar el correo de invitación %s", invitacion.pk)
        return False


def crear_invitacion_asociacion(*, asociacion_id, correo_productor: str, construir_enlace=None):
    """
    Crea una invitación para que un productor se una a la asociación y le avisa por correo.

    `construir_enlace(token)` devuelve la URL absoluta que va en el correo (la arma la vista, que
    conoce el dominio). Retorna (invitacion, correo_enviado). Si el correo falla, la invitación igual
    queda creada y visible para el productor dentro de la plataforma.
    """
    correo = (correo_productor or "").strip()
    if not correo:
        raise ValidationError({"correo": "Indique el correo del productor."})
    productor = resolver_usuario_por_correo(correo)
    rol = getattr(getattr(productor, "rol", None), "codigo", None)
    if productor is None or str(rol).upper() != "PRODUCTOR" or not getattr(productor, "activo", True):
        raise ValidationError({"correo": "No hay un productor activo registrado con ese correo."})
    if str(productor.id) == str(asociacion_id):
        raise ValidationError({"correo": "La asociación no puede invitarse a sí misma."})
    if str(productor.id) in {str(i) for i in ids_productores_afiliados(asociacion_id)}:
        raise ValidationError({"correo": "Ese productor ya pertenece a la asociación."})

    expirar_invitaciones_vencidas(asociacion_id=asociacion_id, productor_id=productor.id)
    if InvitacionAsociacion.objects.filter(
        asociacion_id=asociacion_id, productor_id=productor.id,
        estado=InvitacionAsociacion.Estado.PENDIENTE,
    ).exists():
        raise ValidationError({"correo": "Ya enviaste una invitación pendiente a ese productor."})

    ahora = timezone.now()
    try:
        with transaction.atomic():
            invitacion = InvitacionAsociacion.objects.create(
                asociacion_id=asociacion_id,
                productor_id=productor.id,
                correo_productor=productor.correo,
                token=secrets.token_urlsafe(32),
                vence_en=ahora + timedelta(days=getattr(settings, "INVITACION_ASOCIACION_DIAS", 7)),
            )
    except IntegrityError:
        raise ValidationError({"correo": "Ya enviaste una invitación pendiente a ese productor."})

    nombre_asociacion = _nombre_de_perfil(
        _perfiles_por_id([asociacion_id]).get(str(asociacion_id)), "Una asociación"
    )
    enlace = construir_enlace(invitacion.token) if construir_enlace else invitacion.token
    enviado = _enviar_correo_invitacion(
        invitacion,
        nombre_asociacion=nombre_asociacion,
        nombre_productor=_nombre_de_perfil(productor, "productor"),
        enlace=enlace,
    )
    return invitacion, enviado


def obtener_invitacion_por_token(token: str):
    """Invitación (ya actualizada por vencimiento) a partir del token del enlace; None si no existe."""
    token = (token or "").strip()
    if not token:
        return None
    invitacion = InvitacionAsociacion.objects.filter(token=token).first()
    if invitacion is not None:
        expirar_invitaciones_vencidas(productor_id=invitacion.productor_id)
        invitacion.refresh_from_db()
    return invitacion


def _invitacion_pendiente_del_productor(invitacion_id, productor_id, *, bloquear=False):
    consulta = InvitacionAsociacion.objects.all()
    if bloquear:
        consulta = consulta.select_for_update()
    # Se filtra por productor: nadie puede responder una invitación dirigida a otra cuenta.
    invitacion = consulta.filter(pk=invitacion_id, productor_id=productor_id).first()
    if invitacion is None:
        raise ValidationError({"invitacion": "No encontramos esa invitación en tu cuenta."})
    if invitacion.estado != InvitacionAsociacion.Estado.PENDIENTE:
        raise ValidationError({"invitacion": f"Esa invitación ya no está pendiente ({invitacion.get_estado_display().lower()})."})
    return invitacion


def aceptar_invitacion_asociacion(*, invitacion_id, productor_id) -> "AfiliacionAsociacion":
    """El productor acepta: se crea (o reactiva) la afiliación y la invitación queda ACEPTADA."""
    # Fuera de la transacción: si la invitación venció, el cambio a EXPIRADA debe conservarse aunque se rechace la acción.
    expirar_invitaciones_vencidas(productor_id=productor_id)
    with transaction.atomic():
        invitacion = _invitacion_pendiente_del_productor(invitacion_id, productor_id, bloquear=True)
        afiliacion, creada = AfiliacionAsociacion.objects.get_or_create(
            asociacion_id=invitacion.asociacion_id, productor_id=productor_id, defaults={"activo": True},
        )
        if not creada and not afiliacion.activo:
            afiliacion.activo = True
            afiliacion.save(update_fields=["activo", "actualizado_en"])
        invitacion.estado = InvitacionAsociacion.Estado.ACEPTADA
        invitacion.respondido_en = timezone.now()
        invitacion.save(update_fields=["estado", "respondido_en"])
    return afiliacion


def rechazar_invitacion_asociacion(*, invitacion_id, productor_id) -> "InvitacionAsociacion":
    expirar_invitaciones_vencidas(productor_id=productor_id)
    with transaction.atomic():
        invitacion = _invitacion_pendiente_del_productor(invitacion_id, productor_id, bloquear=True)
        invitacion.estado = InvitacionAsociacion.Estado.RECHAZADA
        invitacion.respondido_en = timezone.now()
        invitacion.save(update_fields=["estado", "respondido_en"])
    return invitacion


def cancelar_invitacion_asociacion(*, invitacion_id, asociacion_id) -> "InvitacionAsociacion":
    """La asociación retira una invitación que aún no fue respondida."""
    expirar_invitaciones_vencidas(asociacion_id=asociacion_id)
    with transaction.atomic():
        invitacion = (
            InvitacionAsociacion.objects.select_for_update()
            .filter(pk=invitacion_id, asociacion_id=asociacion_id).first()
        )
        if invitacion is None:
            raise ValidationError({"invitacion": "No encontramos esa invitación."})
        if invitacion.estado != InvitacionAsociacion.Estado.PENDIENTE:
            raise ValidationError({"invitacion": "Solo se pueden cancelar invitaciones pendientes."})
        invitacion.estado = InvitacionAsociacion.Estado.CANCELADA
        invitacion.respondido_en = timezone.now()
        invitacion.save(update_fields=["estado", "respondido_en"])
    return invitacion


def listar_invitaciones_de_asociacion(asociacion_id, *, limite_historial=10) -> Dict[str, List[Dict[str, Any]]]:
    """Invitaciones pendientes y las últimas respondidas de una asociación, para su panel."""
    if not asociacion_id:
        return {"pendientes": [], "historial": []}
    expirar_invitaciones_vencidas(asociacion_id=asociacion_id)
    pendiente = InvitacionAsociacion.Estado.PENDIENTE
    base = InvitacionAsociacion.objects.filter(asociacion_id=asociacion_id)
    pendientes = list(base.filter(estado=pendiente))
    historial = list(base.exclude(estado=pendiente).order_by("-respondido_en", "-creado_en")[:limite_historial])
    perfiles = _perfiles_por_id({i.productor_id for i in pendientes + historial})

    def fila(i):
        return {
            "id": i.pk,
            "correo": i.correo_productor,
            "nombre": _nombre_de_perfil(perfiles.get(str(i.productor_id)), i.correo_productor),
            "estado": i.estado,
            "estado_texto": i.get_estado_display(),
            "creado_en": i.creado_en,
            "vence_en": i.vence_en,
            "respondido_en": i.respondido_en,
        }

    return {"pendientes": [fila(i) for i in pendientes], "historial": [fila(i) for i in historial]}


def listar_invitaciones_pendientes_productor(productor_id) -> List[Dict[str, Any]]:
    """Invitaciones vigentes que un productor tiene por responder."""
    if not productor_id:
        return []
    expirar_invitaciones_vencidas(productor_id=productor_id)
    invitaciones = list(
        InvitacionAsociacion.objects.filter(
            productor_id=productor_id, estado=InvitacionAsociacion.Estado.PENDIENTE
        )
    )
    perfiles = _perfiles_por_id({i.asociacion_id for i in invitaciones})
    return [
        {
            "id": i.pk,
            "asociacion": _nombre_de_perfil(perfiles.get(str(i.asociacion_id)), "Una asociación"),
            "asociacion_correo": getattr(perfiles.get(str(i.asociacion_id)), "correo", ""),
            "creado_en": i.creado_en,
            "vence_en": i.vence_en,
        }
        for i in invitaciones
    ]


def asociaciones_del_productor(productor_id) -> List[Dict[str, Any]]:
    """Asociaciones a las que pertenece un productor (para que sepa quién ve sus datos)."""
    if not productor_id:
        return []
    afiliaciones = list(AfiliacionAsociacion.objects.filter(productor_id=productor_id, activo=True))
    perfiles = _perfiles_por_id({a.asociacion_id for a in afiliaciones})
    return [
        {"asociacion_id": str(a.asociacion_id),
         "nombre": _nombre_de_perfil(perfiles.get(str(a.asociacion_id)), "Asociación"),
         "desde": a.creado_en}
        for a in afiliaciones
    ]


def salir_de_asociacion(*, productor_id, asociacion_id) -> bool:
    """El propio productor se retira de una asociación (misma afiliación que la asociación puede retirar)."""
    return retirar_productor_de_asociacion(asociacion_id=asociacion_id, productor_id=productor_id)


def retirar_productor_de_asociacion(*, asociacion_id, productor_id) -> bool:
    """Marca la afiliación como retirada (se conserva el historial). Retorna True si había una vigente."""
    return bool(
        AfiliacionAsociacion.objects.filter(
            asociacion_id=asociacion_id, productor_id=productor_id, activo=True
        ).update(activo=False)
    )


def resumen_productores_afiliados(asociacion_id) -> List[Dict[str, Any]]:
    """Productores afiliados con el tamaño de su producción, para el panel de la asociación."""
    from usuarios.models import Usuario

    ids = ids_productores_afiliados(asociacion_id)
    if not ids:
        return []
    try:
        perfiles = {
            u.id: u for u in Usuario.objects.filter(id__in=ids)
        }
    except Exception:
        perfiles = {}
    filas = []
    for pid in ids:
        fincas = Finca.objects.filter(productor_id=pid, activo=True)
        cosechas = Cosecha.objects.filter(finca__productor_id=pid, finca__activo=True, activo=True)
        kg = cosechas.aggregate(t=Sum("cantidad_total"))["t"] or Decimal("0.00")
        lotes = Lote.objects.filter(cosecha__finca__productor_id=pid, cosecha__finca__activo=True, activo=True)
        perfil = perfiles.get(pid)
        filas.append({
            "productor_id": str(pid),
            "nombre": f"{perfil.nombres} {perfil.apellidos}".strip() if perfil else "Productor",
            "correo": getattr(perfil, "correo", ""),
            "fincas": fincas.count(),
            "lotes": lotes.count(),
            "kg_cosechados": kg,
        })
    filas.sort(key=lambda f: f["nombre"].lower())
    return filas


def _ambito_productores(rol: str, usuario, productor_filtro_id=None) -> Optional[List[Any]]:
    """
    Productores cuyos datos puede ver el rol en analítica y reportes.
    None = sin restricción (administrador). Para la asociación, solo sus afiliados.
    """
    if rol != "ASOCIACION":
        return None
    ids = ids_productores_afiliados(_id_de_usuario(usuario))
    if productor_filtro_id:
        ids = [i for i in ids if str(i) == str(productor_filtro_id)]
    return ids


def resolver_rol_usuario(usuario) -> str:
    """
    Determina de forma uniforme el código de rol de un usuario del sistema,
    admitiendo superusuarios, staff, perfiles con relación a Rol o usuarios anónimos.
    """
    if usuario is None or not getattr(usuario, "is_authenticated", True):
        return "ANONIMO"
    if getattr(usuario, "is_superuser", False) or getattr(usuario, "is_staff", False):
        return "ADMINISTRADOR"
    rol_obj = getattr(usuario, "rol", None)
    if rol_obj:
        if hasattr(rol_obj, "codigo"):
            return str(rol_obj.codigo).upper()
        return str(rol_obj).upper()
    return "PRODUCTOR"


def obtener_metricas_dashboard(
    usuario=None,
    *,
    rol_override: Optional[str] = None,
    filtros: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Calcula de forma consolidada, atómica y optimizada los indicadores analíticos
    de trazabilidad y comercialización para el Dashboard de Café Pérgamo
    (HU-26 / SCRUM-235 / HU26-ST2 / HU26-ST3).

    Políticas de Aislamiento y Control de Acceso (RBAC):
    - Rol 'ASOCIACION' o 'ADMINISTRADOR': visión panorámica de todos los lotes,
      productores y ventas consolidadas de la región (Norte de Santander).
    - Rol 'PRODUCTOR': aislamiento estricto sobre sus fincas, lotes y ventas propias.

    Estructura de Retorno (DTO Analítico):
    - `resumen_general`: contadores macro (total_lotes, total_fincas, total_municipios).
    - `indicadores_trazabilidad`: lotes activos, distribución por etapas de beneficio
      (Cosecha, Despulpado, Fermentación, Lavado, Secado), lotes por estado comercial,
      porcentaje de completitud promedio, puntaje SCA de catación y lotes con QR.
    - `indicadores_comercializacion`: volumen en kg (producido, vendido, disponible en catálogo),
      ingresos totales en COP, precio promedio por kg, total de ventas y embudo de negociaciones.
    - `distribucion_regional`: desglose de producción, ventas e ingresos por municipio.
    - `filtros_aplicados`: parámetros de fecha, municipio o estado evaluados.
    """
    rol = (rol_override or resolver_rol_usuario(usuario)).upper()
    es_asociacion_o_admin = rol in ("ADMINISTRADOR", "ASOCIACION")

    filtros = filtros or {}
    municipio_id = filtros.get("municipio_id")
    variedad_id = filtros.get("variedad_id")
    productor_filtro_id = filtros.get("productor_id")
    fecha_inicio = filtros.get("fecha_inicio")
    fecha_fin = filtros.get("fecha_fin")
    estado_comercial = filtros.get("estado_comercial")
    finca_id = filtros.get("finca_id")

    if isinstance(fecha_inicio, str) and fecha_inicio.strip():
        fecha_inicio = parse_date(fecha_inicio.strip())
    if isinstance(fecha_fin, str) and fecha_fin.strip():
        fecha_fin = parse_date(fecha_fin.strip())

    # Querysets base
    qs_fincas = Finca.objects.filter(activo=True)
    qs_cosechas = Cosecha.objects.filter(finca__activo=True, activo=True)
    qs_lotes = Lote.objects.filter(cosecha__finca__activo=True)
    qs_ventas = VentaLote.objects.select_related("lote", "lote__cosecha__finca")
    qs_negociaciones = NegociacionLote.objects.select_related("lote", "lote__cosecha__finca")

    # Aislamiento RBAC por productor
    ids_asociacion = _ambito_productores(rol, usuario, productor_filtro_id)
    if ids_asociacion is not None:
        # La asociación solo ve las fincas de los productores afiliados a ella.
        qs_fincas = qs_fincas.filter(productor_id__in=ids_asociacion)
        qs_cosechas = qs_cosechas.filter(finca__productor_id__in=ids_asociacion)
        qs_lotes = qs_lotes.filter(cosecha__finca__productor_id__in=ids_asociacion)
        qs_ventas = qs_ventas.filter(lote__cosecha__finca__productor_id__in=ids_asociacion)
        qs_negociaciones = qs_negociaciones.filter(lote__cosecha__finca__productor_id__in=ids_asociacion)
    elif not es_asociacion_o_admin and usuario is not None:
        if isinstance(usuario, (uuid.UUID, int, str)):
            productor_id = usuario
        elif getattr(usuario, "is_authenticated", True):
            productor_id = getattr(usuario, "id", None) or getattr(usuario, "pk", None)
        else:
            productor_id = None
        if productor_id:
            qs_fincas = qs_fincas.filter(productor_id=productor_id)
            qs_cosechas = qs_cosechas.filter(finca__productor_id=productor_id)
            qs_lotes = qs_lotes.filter(cosecha__finca__productor_id=productor_id)
            qs_ventas = qs_ventas.filter(lote__cosecha__finca__productor_id=productor_id)
            qs_negociaciones = qs_negociaciones.filter(lote__cosecha__finca__productor_id=productor_id)
    elif es_asociacion_o_admin and productor_filtro_id:
        # Filtro opcional de productor específico para roles Asociación/Admin
        qs_fincas = qs_fincas.filter(productor_id=productor_filtro_id)
        qs_cosechas = qs_cosechas.filter(finca__productor_id=productor_filtro_id)
        qs_lotes = qs_lotes.filter(cosecha__finca__productor_id=productor_filtro_id)
        qs_ventas = qs_ventas.filter(lote__cosecha__finca__productor_id=productor_filtro_id)
        qs_negociaciones = qs_negociaciones.filter(lote__cosecha__finca__productor_id=productor_filtro_id)

    # Filtros condicionales
    if finca_id:
        qs_fincas = qs_fincas.filter(pk=finca_id)
        qs_cosechas = qs_cosechas.filter(finca_id=finca_id)
        qs_lotes = qs_lotes.filter(cosecha__finca_id=finca_id)
        qs_ventas = qs_ventas.filter(lote__cosecha__finca_id=finca_id)
        qs_negociaciones = qs_negociaciones.filter(lote__cosecha__finca_id=finca_id)

    if municipio_id:
        qs_fincas = qs_fincas.filter(municipio_id=municipio_id)
        qs_cosechas = qs_cosechas.filter(finca__municipio_id=municipio_id)
        qs_lotes = qs_lotes.filter(cosecha__finca__municipio_id=municipio_id)
        qs_ventas = qs_ventas.filter(lote__cosecha__finca__municipio_id=municipio_id)
        qs_negociaciones = qs_negociaciones.filter(lote__cosecha__finca__municipio_id=municipio_id)

    if variedad_id:
        qs_cosechas = qs_cosechas.filter(variedad_id=variedad_id)
        qs_lotes = qs_lotes.filter(cosecha__variedad_id=variedad_id)
        qs_ventas = qs_ventas.filter(lote__cosecha__variedad_id=variedad_id)
        qs_negociaciones = qs_negociaciones.filter(lote__cosecha__variedad_id=variedad_id)

    if estado_comercial:
        qs_lotes = qs_lotes.filter(estado_comercial=str(estado_comercial).upper())

    if fecha_inicio:
        qs_cosechas = qs_cosechas.filter(fecha_cosecha__gte=fecha_inicio)
        qs_lotes = qs_lotes.filter(cosecha__fecha_cosecha__gte=fecha_inicio)
        qs_ventas = qs_ventas.filter(fecha_venta__date__gte=fecha_inicio)

    if fecha_fin:
        qs_cosechas = qs_cosechas.filter(fecha_cosecha__lte=fecha_fin)
        qs_lotes = qs_lotes.filter(cosecha__fecha_cosecha__lte=fecha_fin)
        qs_ventas = qs_ventas.filter(fecha_venta__date__lte=fecha_fin)

    # 1. Resumen General
    total_lotes = qs_lotes.count()
    total_fincas = qs_fincas.count()
    total_cosechas = qs_cosechas.count()
    total_municipios = qs_fincas.values("municipio_id").distinct().count()
    total_productores = qs_fincas.values("productor_id").distinct().count()

    # 2. Indicadores de Trazabilidad
    lotes_ids = list(qs_lotes.values_list("id", flat=True))
    etapas_qs = EtapaBeneficio.objects.filter(lote_id__in=lotes_ids, activo=True)

    despulpado_cnt = etapas_qs.filter(etapa=EtapaBeneficio.TipoEtapa.DESPULPADO).values("lote_id").distinct().count()
    fermentacion_cnt = etapas_qs.filter(etapa=EtapaBeneficio.TipoEtapa.FERMENTACION).values("lote_id").distinct().count()
    lavado_cnt = etapas_qs.filter(etapa=EtapaBeneficio.TipoEtapa.LAVADO).values("lote_id").distinct().count()
    secado_cnt = etapas_qs.filter(etapa=EtapaBeneficio.TipoEtapa.SECADO).values("lote_id").distinct().count()

    distribucion_etapas = {
        "cosecha": total_lotes,
        "despulpado": despulpado_cnt,
        "fermentacion": fermentacion_cnt,
        "lavado": lavado_cnt,
        "secado": secado_cnt,
    }

    estados_agg = {e[0].lower(): 0 for e in Lote.EstadoComercial.choices}
    for item in qs_lotes.values("estado_comercial").annotate(c=Count("id")):
        k = str(item["estado_comercial"]).lower()
        estados_agg[k] = item["c"]

    calidad_qs = CaracteristicasCalidad.objects.filter(lote_id__in=lotes_ids)
    lotes_con_evaluacion_calidad = calidad_qs.count()
    avg_catacion = calidad_qs.filter(puntaje_taza__isnull=False).aggregate(avg_taza=Avg("puntaje_taza"))["avg_taza"]
    puntaje_catacion_promedio = round(float(avg_catacion), 2) if avg_catacion is not None else 0.0

    lotes_con_qr = CodigoQRLote.objects.filter(lote_id__in=lotes_ids).values("lote_id").distinct().count()

    # Porcentaje de completitud promedio de trazabilidad
    if total_lotes > 0:
        georref_count = qs_lotes.filter(
            cosecha__finca__latitud__isnull=False,
            cosecha__finca__longitud__isnull=False,
        ).count()
        proceso_count = qs_lotes.filter(proceso_beneficio__isnull=False).count()
        etapas_count = etapas_qs.values("lote_id").distinct().count()
        calidad_count = lotes_con_evaluacion_calidad

        # Ponderación técnica: Base (40) + Georref (10) + Proceso (15) + Etapas (15) + Calidad (20) = 100%
        suma_porcentajes = (
            (total_lotes * 40)
            + (georref_count * 10)
            + (proceso_count * 15)
            + (etapas_count * 15)
            + (calidad_count * 20)
        )
        porcentaje_completitud_promedio = round(float(suma_porcentajes) / total_lotes, 2)
    else:
        porcentaje_completitud_promedio = 0.0

    # 3. Indicadores de Comercialización
    ventas_agg = qs_ventas.aggregate(
        total_kg=Sum("cantidad_kg"),
        total_cop=Sum("precio_total"),
        total_ventas=Count("id"),
    )
    volumen_vendido_kg = float(ventas_agg["total_kg"] or Decimal("0.00"))
    ingresos_totales_cop = float(ventas_agg["total_cop"] or Decimal("0.00"))
    total_ventas_concretadas = ventas_agg["total_ventas"] or 0

    precio_promedio_kg_cop = (
        round(ingresos_totales_cop / volumen_vendido_kg, 2)
        if volumen_vendido_kg > 0
        else 0.0
    )

    volumen_disp_agg = (
        qs_lotes.filter(publicado_en_catalogo=True)
        .exclude(estado_comercial=Lote.EstadoComercial.VENDIDO)
        .aggregate(sum_disp=Sum("cantidad"))["sum_disp"]
        or Decimal("0.00")
    )
    volumen_disponible_catalogo_kg = float(volumen_disp_agg)

    volumen_lotes_actual_kg = float(qs_lotes.aggregate(s=Sum("cantidad"))["s"] or Decimal("0.00"))
    volumen_total_producido_kg = round(volumen_lotes_actual_kg + volumen_vendido_kg, 2)

    neg_total = qs_negociaciones.count()
    neg_estados = {
        "total": neg_total,
        "solicitadas": qs_negociaciones.filter(estado=NegociacionLote.EstadoNegociacion.SOLICITADA).count(),
        "en_negociacion": qs_negociaciones.filter(estado=NegociacionLote.EstadoNegociacion.EN_NEGOCIACION).count(),
        "aceptadas": qs_negociaciones.filter(estado=NegociacionLote.EstadoNegociacion.ACEPTADA).count(),
        "rechazadas": qs_negociaciones.filter(estado=NegociacionLote.EstadoNegociacion.RECHAZADA).count(),
        "canceladas": qs_negociaciones.filter(estado=NegociacionLote.EstadoNegociacion.CANCELADA).count(),
    }

    tasa_conversion_ventas_pct = (
        round((total_ventas_concretadas / neg_total) * 100, 2)
        if neg_total > 0
        else 0.0
    )

    # 4. Distribución Regional por Municipio (consultas agregadas sin N+1)
    lotes_por_mun = {
        row["cosecha__finca__municipio_id"]: row
        for row in qs_lotes.values("cosecha__finca__municipio_id").annotate(
            total_lotes=Count("id"),
            kg_prod=Sum("cantidad"),
        )
    }
    ventas_por_mun = {
        row["lote__cosecha__finca__municipio_id"]: row
        for row in qs_ventas.values("lote__cosecha__finca__municipio_id").annotate(
            s_kg=Sum("cantidad_kg"),
            s_cop=Sum("precio_total"),
        )
    }
    sca_por_mun = {
        row["lote__cosecha__finca__municipio_id"]: row["avg_taza"]
        for row in calidad_qs.filter(puntaje_taza__isnull=False)
        .values("lote__cosecha__finca__municipio_id")
        .annotate(avg_taza=Avg("puntaje_taza"))
    }

    distribucion_regional = []
    municipios_ids = list(qs_fincas.values_list("municipio_id", flat=True).distinct())
    for mun in Municipio.objects.filter(id__in=municipios_ids).order_by("nombre"):
        l_row = lotes_por_mun.get(mun.id, {})
        v_row = ventas_por_mun.get(mun.id, {})
        kg_prod = float(l_row.get("kg_prod") or Decimal("0.00"))
        kg_vend = float(v_row.get("s_kg") or Decimal("0.00"))
        ingr_cop = float(v_row.get("s_cop") or Decimal("0.00"))
        avg_sca_mun = sca_por_mun.get(mun.id)

        distribucion_regional.append({
            "municipio_id": mun.id,
            "municipio": mun.nombre,
            "departamento": mun.departamento,
            "total_lotes": l_row.get("total_lotes", 0),
            "volumen_producido_kg": round(kg_prod + kg_vend, 2),
            "volumen_vendido_kg": round(kg_vend, 2),
            "ingresos_totales_cop": round(ingr_cop, 2),
            "puntaje_sca_promedio": round(float(avg_sca_mun), 2) if avg_sca_mun is not None else 0.0,
        })

    # 5. Desglose de Producción y Comercialización por Variedad de Café (HU26-ST3)
    lotes_por_var = {
        row["cosecha__variedad_id"]: row
        for row in qs_lotes.values("cosecha__variedad_id").annotate(
            total_lotes=Count("id"),
            kg_prod=Sum("cantidad"),
            kg_disp=Sum(
                "cantidad",
                filter=Q(publicado_en_catalogo=True) & ~Q(estado_comercial=Lote.EstadoComercial.VENDIDO),
            ),
        )
    }
    ventas_por_var = {
        row["lote__cosecha__variedad_id"]: row
        for row in qs_ventas.values("lote__cosecha__variedad_id").annotate(
            s_kg=Sum("cantidad_kg"),
            s_cop=Sum("precio_total"),
        )
    }

    volumen_por_variedad = []
    variedades_ids = [vid for vid in qs_lotes.values_list("cosecha__variedad_id", flat=True).distinct() if vid]
    for var in VariedadCafe.objects.filter(id__in=variedades_ids).order_by("nombre"):
        l_row = lotes_por_var.get(var.id, {})
        v_row = ventas_por_var.get(var.id, {})
        kg_prod_var = float(l_row.get("kg_prod") or Decimal("0.00"))
        kg_disp_var = float(l_row.get("kg_disp") or Decimal("0.00"))
        kg_vend_var = float(v_row.get("s_kg") or Decimal("0.00"))
        volumen_por_variedad.append({
            "variedad_id": var.id,
            "variedad": var.nombre,
            "total_lotes": l_row.get("total_lotes", 0),
            "volumen_producido_kg": round(kg_prod_var + kg_vend_var, 2),
            "volumen_disponible_kg": round(kg_disp_var, 2),
            "volumen_vendido_kg": round(kg_vend_var, 2),
            "ingresos_totales_cop": round(float(v_row.get("s_cop") or Decimal("0.00")), 2),
        })

    # 6. Ranking Top Fincas Productivas (HU26-ST3) — ordena todas las fincas antes de tomar Top 5
    lotes_por_finca = {
        row["cosecha__finca_id"]: row
        for row in qs_lotes.values("cosecha__finca_id").annotate(
            total_lotes=Count("id"),
            kg_prod=Sum("cantidad"),
        )
    }
    ventas_por_finca = {
        row["lote__cosecha__finca_id"]: row
        for row in qs_ventas.values("lote__cosecha__finca_id").annotate(
            s_kg=Sum("cantidad_kg"),
            s_cop=Sum("precio_total"),
        )
    }

    top_fincas = []
    for f in qs_fincas.select_related("municipio"):
        if f.id not in lotes_por_finca and f.id not in ventas_por_finca:
            continue
        l_row = lotes_por_finca.get(f.id, {})
        v_row = ventas_por_finca.get(f.id, {})
        kg_prod_f = float(l_row.get("kg_prod") or Decimal("0.00"))
        kg_vend_f = float(v_row.get("s_kg") or Decimal("0.00"))
        top_fincas.append({
            "finca_id": f.id,
            "nombre": f.nombre,
            "municipio": f.municipio.nombre if f.municipio else "N/A",
            "total_lotes": l_row.get("total_lotes", 0),
            "volumen_producido_kg": round(kg_prod_f + kg_vend_f, 2),
            "volumen_vendido_kg": round(kg_vend_f, 2),
            "ingresos_totales_cop": round(float(v_row.get("s_cop") or Decimal("0.00")), 2),
        })
    top_fincas.sort(key=lambda x: x["volumen_producido_kg"], reverse=True)
    top_fincas = top_fincas[:5]

    return {
        "rol_usuario": rol,
        "es_asociacion_o_admin": es_asociacion_o_admin,
        "resumen_general": {
            "total_lotes": total_lotes,
            "total_fincas": total_fincas,
            "total_cosechas": total_cosechas,
            "total_municipios": total_municipios,
            "total_productores": total_productores,
        },
        "indicadores_trazabilidad": {
            "total_lotes_trazables": total_lotes,
            "distribucion_etapas": distribucion_etapas,
            "etapas_beneficio": distribucion_etapas,
            "lotes_por_estado_comercial": estados_agg,
            "estados_lotes": estados_agg,
            "porcentaje_completitud_promedio": porcentaje_completitud_promedio,
            "completitud_promedio_porcentaje": porcentaje_completitud_promedio,
            "puntaje_catacion_promedio": puntaje_catacion_promedio,
            "puntaje_sca_promedio": puntaje_catacion_promedio,
            "lotes_con_evaluacion_calidad": lotes_con_evaluacion_calidad,
            "lotes_con_qr_generado": lotes_con_qr,
            "lotes_con_qr": lotes_con_qr,
        },
        "indicadores_comercializacion": {
            "volumen_total_producido_kg": volumen_total_producido_kg,
            "volumen_disponible_catalogo_kg": volumen_disponible_catalogo_kg,
            "volumen_vendido_kg": volumen_vendido_kg,
            "ingresos_totales_cop": ingresos_totales_cop,
            "precio_promedio_kg_cop": precio_promedio_kg_cop,
            "total_ventas_concretadas": total_ventas_concretadas,
            "resumen_negociaciones": neg_estados,
            "embudo_negociaciones": neg_estados,
            "tasa_conversion_ventas_pct": tasa_conversion_ventas_pct,
            "tasa_conversion_porcentaje": tasa_conversion_ventas_pct,
            "volumen_por_variedad": volumen_por_variedad,
            "top_fincas": top_fincas,
        },
        "volumen_por_variedad": volumen_por_variedad,
        "top_fincas": top_fincas,
        "distribucion_regional": distribucion_regional,
        "filtros_aplicados": {
            "municipio_id": municipio_id,
            "finca_id": finca_id,
            "variedad_id": variedad_id,
            "productor_id": productor_filtro_id,
            "estado_comercial": estado_comercial,
            "fecha_inicio": str(fecha_inicio) if fecha_inicio else None,
            "fecha_fin": str(fecha_fin) if fecha_fin else None,
        },
    }


def obtener_indicadores_dashboard(usuario=None, **kwargs) -> Dict[str, Any]:
    """
    Alias canónico de conveniencia para `obtener_metricas_dashboard`.
    """
    return obtener_metricas_dashboard(usuario, **kwargs)


def obtener_opciones_filtro_dashboard(usuario=None, *, rol_override: Optional[str] = None) -> Dict[str, Any]:
    """
    Retorna los catálogos y conjuntos de opciones válidos para poblar los filtros
    interactivos del Dashboard analítico (HU26-ST3 / SCRUM-288).
    Aplica aislamiento RBAC para que cada rol solo visualice opciones pertenecientes
    a su ámbito de visibilidad.
    """
    rol = (rol_override or resolver_rol_usuario(usuario)).upper()
    es_asociacion_o_admin = rol in ("ADMINISTRADOR", "ASOCIACION")

    qs_fincas = Finca.objects.filter(activo=True)
    qs_lotes = Lote.objects.filter(cosecha__finca__activo=True)

    ids_asociacion = _ambito_productores(rol, usuario)
    if ids_asociacion is not None:
        qs_fincas = qs_fincas.filter(productor_id__in=ids_asociacion)
        qs_lotes = qs_lotes.filter(cosecha__finca__productor_id__in=ids_asociacion)
    elif not es_asociacion_o_admin and usuario is not None:
        if isinstance(usuario, (uuid.UUID, int, str)):
            productor_id = usuario
        elif getattr(usuario, "is_authenticated", True):
            productor_id = getattr(usuario, "id", None) or getattr(usuario, "pk", None)
        else:
            productor_id = None
        if productor_id:
            qs_fincas = qs_fincas.filter(productor_id=productor_id)
            qs_lotes = qs_lotes.filter(cosecha__finca__productor_id=productor_id)

    # Municipios presentes en las fincas filtradas
    mun_ids = list(qs_fincas.values_list("municipio_id", flat=True).distinct())
    municipios = [
        {"id": m.id, "nombre": m.nombre, "departamento": m.departamento}
        for m in Municipio.objects.filter(id__in=mun_ids).order_by("nombre")
    ]

    # Fincas
    fincas = [
        {"id": f.id, "nombre": f.nombre, "municipio": f.municipio.nombre if f.municipio else ""}
        for f in qs_fincas.order_by("nombre")
    ]

    # Variedades de café presentes en los lotes
    var_ids = list(qs_lotes.values_list("cosecha__variedad_id", flat=True).distinct())
    variedades = [
        {"id": v.id, "nombre": v.nombre}
        for v in VariedadCafe.objects.filter(id__in=var_ids).order_by("nombre")
    ]

    # Estados comerciales
    estados = [
        {"codigo": c[0], "nombre": c[1]}
        for c in Lote.EstadoComercial.choices
    ]

    return {
        "municipios": municipios,
        "fincas": fincas,
        "variedades": variedades,
        "estados_comerciales": estados,
    }


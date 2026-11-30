"""
Vistas del módulo de Fincas y Georreferenciación - CAFÉ PÉRGAMO
Subtarea: SCRUM-95 / HU07-ST1: Diseñar el campo opcional de coordenadas para georreferenciación.
Subtarea: SCRUM-96: Guardar georreferenciación en backend.
Subtarea: SCRUM-91 / HU06-ST3: Crear formulario de registro de finca(s) en la interfaz.
Subtarea: SCRUM-89 / HU06-ST4: Validar campos obligatorios y consistencia de datos del registro.
Subtarea: SCRUM-90 / HU06-ST5: Implementar servicio/API para registrar fincas.
Subtarea: SCRUM-92 / HU06-ST6: Listar fincas registradas por productor.
Subtarea: SCRUM-142 / HU13-ST2: Implementar servicio/API para registrar lotes.
Subtarea: SCRUM-144 / HU13: Crear formulario o pantalla de registro de lotes.
Subtarea: SCRUM-145 / HU013-ST4: Validar cantidad disponible antes de crear el lote
(aplicada en services.crear_lote(), usada tanto por la vista web como por la API).
Subtarea: SCRUM-146 / HU013-ST5: Actualizar trazabilidad de la cosecha al crear lotes
(idem, el descuento del saldo vive en services.crear_lote()).
Subtarea: SCRUM-155 / HU15-ST1: Implementar persistencia de características
físicas y de calidad del lote.
Subtarea: SCRUM-148 / HU14-ST1: Diseñar la interfaz para capturar etapas de beneficio.
Subtarea: SCRUM-149 / HU14-ST2: Mostrar el historial de beneficio del lote.
Subtarea: SCRUM-150 / HU14-ST4: la vista usa services.registrar_etapa_beneficio.
Nota: incluye también una vista de registro de cosechas, complemento necesario para
poder usar el formulario de lotes de principio a fin (ver nota en fincas/forms.py).
Nota: incluye además una vista de listado "Mis Lotes" con filtro por finca -- pedida
directamente por el productor al revisar HU-13 en local: HU-14 (etapas de beneficio)
mostrará el historial de beneficio más adelante, pero un lote ya registrado debía
poder consultarse ahora, no solo en el siguiente sprint.
"""

from decimal import Decimal
import json
import logging
from typing import Optional
from urllib.parse import urlencode

logger = logging.getLogger(__name__)

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count, Prefetch, Q
from django.http import Http404, HttpResponse, HttpResponseForbidden, HttpResponseNotAllowed, JsonResponse
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import api_view, authentication_classes, permission_classes
from rest_framework.permissions import AllowAny
from .throttling import limitar_consultas_publicas
from rest_framework.response import Response

from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import InvalidToken, TokenError

from .busqueda import ejecutar_busqueda_global
from .reportes import (
    generar_reporte_lotes_excel,
    generar_reporte_lotes_pdf,
    obtener_datos_reporte_lotes,
)

from .forms import (
    CaracteristicasCalidadForm,
    CosechaRegistroForm,
    AvanceNegociacionForm,
    CambiarEstadoLoteForm,
    EtapaBeneficioForm,
    FincaRegistroForm,
    FincaModelForm,
    LoteRegistroForm,
    MunicipioForm,
)
from .models import (
    BitacoraFichaDigital,
    BitacoraPublicacionLote,
    CaracteristicasCalidad,
    CodigoQRLote,
    Cosecha,
    EtapaBeneficio,
    Finca,
    Lote,
    Municipio,
)
from .permissions import rol_puede_administrar_catalogos
from .serializers import (
    BitacoraPublicacionLoteSerializer,
    CaracteristicasCalidadSerializer,
    CatalogoLoteSerializer,
    CosechaCreateSerializer,
    CosechaSerializer,
    AvanceNegociacionInputSerializer,
    FichaDigitalSerializer,
    FincaGeorreferenciacionSerializer,
    LoteDespublicarInputSerializer,
    LotePublicarInputSerializer,
    LoteSerializer,
    ManifestacionInteresInputSerializer,
    MunicipioSerializer,
    VentaLoteInputSerializer,
    VentaLoteSerializer,
)
from .services import (
    actualizar_visibilidad_codigo_qr,
    crear_cosecha,
    crear_caracteristicas_calidad,
    crear_lote,
    crear_municipio,
    despublicar_lote_de_catalogo,
    editar_municipio,
    filtrar_catalogo_lotes,
    generar_snapshot_trazabilidad,
    inactivar_municipio,
    normalizar_filtros_catalogo,
    obtener_bytes_descarga_qr_lote,
    obtener_ficha_consolidada_lote,
    publicar_lote_en_catalogo,
    reactivar_municipio,
    listar_manifestaciones_interes_comprador,
    listar_manifestaciones_interes_productor,
    marcar_manifestacion_interes_vista,
    registrar_auditoria_ficha_digital,
    registrar_etapa_beneficio,
    registrar_venta_lote,
    obtener_venta_lote,
    resumen_panel_productor,
    resumen_flujo_produccion,
    obtener_historial_comercial_lote,
    obtener_metricas_dashboard,
    obtener_opciones_filtro_dashboard,
    resumen_trazabilidad_productor,
    cambiar_estado_lote,
    lote_esta_en_beneficio,
    registrar_manifestacion_interes,
    obtener_negociacion_manifestacion,
    registrar_avance_negociacion,
    aceptar_invitacion_asociacion,
    asociaciones_del_productor,
    cancelar_invitacion_asociacion,
    crear_invitacion_asociacion,
    listar_invitaciones_de_asociacion,
    listar_invitaciones_pendientes_productor,
    obtener_invitacion_por_token,
    rechazar_invitacion_asociacion,
    salir_de_asociacion,
    evaluar_acceso_lote,
    resumen_productores_afiliados,
    retirar_productor_de_asociacion,
    resolver_lote_desde_qr,
    sanitizar_ficha_por_visibilidad,
    sincronizar_o_generar_qr_lote,
    toggle_estado_municipio,
    validar_lote_para_publicacion,
    construir_alerta_trazabilidad_lote,
    verificar_permiso_visibilidad_qr,
)
from usuarios.models import Usuario
from usuarios import permissions as usuarios_permissions
from usuarios.permissions import permiso_requerido_sesion


def _resolver_productor_id(request):
    """
    Resuelve el id real (UUID) del perfil de negocio (usuarios.Usuario) de
    quien hace la petición, sin importar si llegó autenticado por sesión
    de Django (flujo web normal -- ver usuarios/views.py:492, el mismo
    patrón que usuarios/permissions.py) o por JWT (API -- ver
    usuarios/serializers.py: CustomTokenObtainPairSerializer, que incluye
    el claim 'email' en el token).

    Nunca inventa un UUID al azar: si no puede identificar a nadie,
    devuelve None para que la vista decida qué hacer. Antes, el código de
    esta vista hacía `isinstance(request.user, Usuario)` -- una condición
    que nunca es verdadera, porque `request.user` siempre es la fila
    "espejo" de `auth_user`, no el perfil de negocio -- y cuando eso
    fallaba, caía a `uuid.uuid4()`: un productor inventado que la
    restricción FK real `fincas_productor_id_fkey` en Supabase rechaza.
    """
    usuario_id = request.session.get("usuario_id")
    if usuario_id:
        return str(usuario_id)

    if getattr(request, "user", None) and request.user.is_authenticated and getattr(request.user, "email", None):
        try:
            usuario = Usuario.objects.filter(correo=request.user.email).first()
            if usuario:
                return str(usuario.id)
        except Exception:
            pass

    token = getattr(request, "auth", None)
    correo = None
    if token is not None:
        try:
            correo = token.get("email")
        except AttributeError:
            correo = None

    if correo:
        usuario = Usuario.objects.filter(correo=correo).first()
        if usuario:
            return str(usuario.id)

    return None


def _puede_modificar_calidad(request, lote) -> bool:
    """
    Autoriza cambios de calidad al catador, al administrador o al productor
    dueño del lote.

    El código de rol proviene del JWT; la propiedad se valida contra el
    productor de la finca y nunca contra un identificador enviado en el body.
    """
    token = getattr(request, "auth", None)
    role_code = ""
    if token is not None:
        role_code = (token.get("role_code", "") or "").upper()
    if not role_code:
        role_code = (request.session.get("rol", "") or "").upper()

    if role_code in {"CATADOR", "ADMINISTRADOR", "ADMIN"}:
        return True

    if role_code != "PRODUCTOR":
        return False

    productor_id = request.session.get("usuario_id")
    if productor_id:
        return str(productor_id) == str(lote.cosecha.finca.productor_id)

    correo = token.get("email", "") if token is not None else ""
    if not correo:
        return False

    perfil = Usuario.objects.filter(correo__iexact=correo).first()
    return bool(perfil and str(perfil.id) == str(lote.cosecha.finca.productor_id))


@permiso_requerido_sesion("fincas.crear")
def registrar_finca_view(request):
    """
    Vista web para captura y persistencia de fincas (SCRUM-96 / HU06-ST3).

    Criterios de Aceptación (DoD):
    - La vista persiste las coordenadas en BD o almacena NULL si no se ingresaron.
    - El municipio se selecciona del catálogo (HU06-ST3); si no hay uno
      válido seleccionado, el formulario lo rechaza (HU06-ST4 / SCRUM-89).
    - La finca se asocia al productor realmente autenticado en sesión --
      nunca a un UUID inventado.
    """
    if request.method == "POST":
        form = FincaRegistroForm(request.POST)
        if form.is_valid():
            productor_id = _resolver_productor_id(request)
            if not productor_id:
                messages.error(
                    request,
                    "Debe iniciar sesión con su cuenta de productor para registrar una finca."
                )
                return redirect(f"{reverse('login')}?next={request.path}")

            nombre = form.cleaned_data["nombre"].strip()
            municipio_obj = form.cleaned_data["municipio"]
            vereda = form.cleaned_data.get("vereda")
            vereda = vereda.strip() if vereda else ""
            latitud = form.cleaned_data.get("latitud")
            longitud = form.cleaned_data.get("longitud")

            # Persistencia en base de datos (SCRUM-96)
            finca = Finca.objects.create(
                nombre=nombre,
                municipio=municipio_obj,
                vereda=vereda,
                latitud=latitud,      # Decimal o None (NULL en BD)
                longitud=longitud,    # Decimal o None (NULL en BD)
                productor_id=productor_id,
            )

            if finca.tiene_georreferenciacion:
                messages.success(
                    request,
                    f"Finca '{finca.nombre}' registrada exitosamente con georreferenciación: ({finca.latitud}, {finca.longitud})."
                )
            else:
                messages.success(
                    request,
                    f"Finca '{finca.nombre}' registrada exitosamente sin coordenadas de georreferenciación (almacenadas como NULL)."
                )

            return redirect("finca_registro")
        else:
            messages.error(
                request,
                "Por favor revise los errores señalados en el formulario antes de continuar."
            )
    else:
        form = FincaRegistroForm()

    # Listado de últimas fincas registradas para retroalimentación visual en la vista
    ultimas_fincas = Finca.objects.all().order_by("-creado_en")[:5]

    return render(
        request,
        "fincas/registro_finca.html",
        {"form": form, "ultimas_fincas": ultimas_fincas},
    )


@api_view(["POST"])
def api_crear_finca_view(request):
    """
    Endpoint REST para registrar fincas con georreferenciación
    (SCRUM-96 / SCRUM-90 / HU06-ST5).
    POST /fincas/api/

    Criterio de Aceptación de HU06-ST5: "Controlador POST que asigna
    automáticamente request.user y guarda la finca" -- por eso el
    productor NUNCA se toma de un campo del body que el cliente podría
    falsificar: `_resolver_productor_id(request)` lo deduce del usuario
    realmente autenticado (sesión o JWT) y se lo pasa a `serializer.save()`
    como `productor_id`, igual que `registrar_finca_view` hace para la
    versión web del mismo flujo.

    Hereda la autenticación/autorización por defecto del proyecto
    (JWTAuthentication + IsAuthenticated, ver settings.REST_FRAMEWORK) en
    vez del `@permission_classes([AllowAny])` original: antes cualquiera,
    sin identificarse, podía registrar fincas -- y el productor se
    resolvía con un UUID aleatorio que la restricción FK real de Supabase
    (`fincas_productor_id_fkey`) habría rechazado en producción.
    """
    serializer = FincaGeorreferenciacionSerializer(data=request.data)
    if serializer.is_valid():
        productor_id = _resolver_productor_id(request)
        if not productor_id:
            return Response(
                {"error": "No se pudo identificar al productor autenticado."},
                status=status.HTTP_401_UNAUTHORIZED,
            )
        finca = serializer.save(productor_id=productor_id)
        return Response(
            FincaGeorreferenciacionSerializer(finca).data,
            status=status.HTTP_201_CREATED,
        )
    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(["GET", "PATCH"])
def api_detalle_finca_view(request, pk):
    """
    Endpoint REST para consultar o actualizar la georreferenciación de una finca.
    GET / PATCH /fincas/api/<pk>/

    Igual que `api_crear_finca_view`, ya no es `AllowAny`: requiere un
    JWT válido (autenticación por defecto del proyecto).
    """
    finca = get_object_or_404(Finca, pk=pk)

    if request.method == "GET":
        return Response(FincaGeorreferenciacionSerializer(finca).data)

    serializer = FincaGeorreferenciacionSerializer(finca, data=request.data, partial=True)
    if serializer.is_valid():
        finca_actualizada = serializer.save()
        return Response(FincaGeorreferenciacionSerializer(finca_actualizada).data)
    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

@api_view(["GET", "POST"])
@authentication_classes([JWTAuthentication, SessionAuthentication])
@permission_classes([AllowAny])
def api_municipios_coleccion_view(request):
    """
    Endpoint REST para listar y crear municipios del catálogo (SCRUM-112).
    - GET: Lista municipios. Filtros opcionales: ?q=... (búsqueda), ?departamento=..., ?activo=true/false.
    - POST: Crea un nuevo municipio. Requiere rol autorizado (ADMINISTRADOR o ASOCIACION).
    """
    if request.method == "GET":
        queryset = Municipio.objects.all().order_by("departamento", "nombre")

        q = request.query_params.get("q", "").strip()
        if q:
            queryset = queryset.filter(nombre__icontains=q)

        departamento = request.query_params.get("departamento", "").strip()
        if departamento:
            queryset = queryset.filter(departamento__icontains=departamento)

        activo_param = request.query_params.get("activo")
        if activo_param is not None:
            if activo_param.lower() in ("true", "1"):
                queryset = queryset.filter(activo=True)
            elif activo_param.lower() in ("false", "0"):
                queryset = queryset.filter(activo=False)

        serializer = MunicipioSerializer(queryset, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    # POST: Crear municipio
    auth = JWTAuthentication()
    token = getattr(request, "auth", None)
    user_auth = None
    if token is None:
        try:
            res = auth.authenticate(request)
            if res is not None:
                user_auth, token = res
                request.user = user_auth
                request.auth = token
        except (InvalidToken, TokenError):
            pass

    # Determinar si el usuario está autenticado (vía JWT, sesión o superuser)
    usuario_autenticado = getattr(request.user, "is_authenticated", False) or (token is not None)
    if not usuario_autenticado:
        return Response(
            {"error": "Se requiere un token de autenticación válido."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    # Determinar código de rol
    role_code = ""
    if token and hasattr(token, "get"):
        role_code = token.get("role_code", "") or ""
    if not role_code and hasattr(request, "session"):
        role_code = request.session.get("rol", "")
    if not role_code and hasattr(request.user, "rol") and hasattr(request.user.rol, "codigo"):
        role_code = request.user.rol.codigo

    es_super = getattr(request.user, "is_superuser", False)

    if not es_super and (not role_code or not rol_puede_administrar_catalogos(role_code)):
        return Response(
            {"error": "No tiene permiso para acceder a este recurso."},
            status=status.HTTP_403_FORBIDDEN,
        )

    serializer = MunicipioSerializer(data=request.data)
    if serializer.is_valid():
        municipio = serializer.save()
        return Response(MunicipioSerializer(municipio).data, status=status.HTTP_201_CREATED)
    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(["GET", "PUT", "PATCH"])
@authentication_classes([JWTAuthentication, SessionAuthentication])
@permission_classes([AllowAny])
def api_municipio_detalle_view(request, pk):
    """
    Endpoint REST para consultar y editar municipios del catálogo (SCRUM-110).
    - GET: Obtiene la información detallada de un municipio (200 OK o 404 Not Found).
    - PUT / PATCH: Actualiza los campos de un municipio. Requiere rol autorizado (ADMINISTRADOR o ASOCIACION).
      Valida reglas de negocio (unicidad en departamento, campos no vacíos).
      Retorna 200 OK con los datos actualizados, 401 si no hay token, 403 si el rol no tiene permisos,
      404 si el municipio no existe o 400 Bad Request si los datos son inválidos.
    """
    try:
        municipio = Municipio.objects.get(pk=pk)
    except Municipio.DoesNotExist:
        return Response(
            {"error": "Municipio no encontrado."},
            status=status.HTTP_404_NOT_FOUND,
        )

    if request.method == "GET":
        serializer = MunicipioSerializer(municipio)
        return Response(serializer.data, status=status.HTTP_200_OK)

    # PUT / PATCH: Editar municipio
    auth = JWTAuthentication()
    token = getattr(request, "auth", None)
    if token is None:
        try:
            res = auth.authenticate(request)
            if res is not None:
                user_auth, token = res
                request.user = user_auth
                request.auth = token
        except (InvalidToken, TokenError):
            pass

    usuario_autenticado = getattr(request.user, "is_authenticated", False) or (token is not None)
    if not usuario_autenticado:
        return Response(
            {"error": "Se requiere un token de autenticación válido."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    role_code = ""
    if token and hasattr(token, "get"):
        role_code = token.get("role_code", "") or ""
    if not role_code and hasattr(request, "session"):
        role_code = request.session.get("rol", "")
    if not role_code and hasattr(request.user, "rol") and hasattr(request.user.rol, "codigo"):
        role_code = request.user.rol.codigo

    es_super = getattr(request.user, "is_superuser", False)

    if not es_super and (not role_code or not rol_puede_administrar_catalogos(role_code)):
        return Response(
            {"error": "No tiene permiso para acceder a este recurso."},
            status=status.HTTP_403_FORBIDDEN,
        )

    partial = (request.method == "PATCH")
    serializer = MunicipioSerializer(municipio, data=request.data, partial=partial)
    if serializer.is_valid():
        municipio_actualizado = serializer.save()
        return Response(MunicipioSerializer(municipio_actualizado).data, status=status.HTTP_200_OK)
    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@api_view(["POST"])
@authentication_classes([JWTAuthentication, SessionAuthentication])
@permission_classes([AllowAny])
def api_municipio_toggle_activo_view(request, pk):
    """
    Endpoint REST para inactivar o reactivar lógicamente un municipio (SCRUM-113 / HU09-ST4).
    POST /fincas/api/municipios/<pk>/toggle-activo/
    POST /fincas/api/municipios/<pk>/inactivar/

    Requiere rol autorizado (ADMINISTRADOR o ASOCIACION).
    Garantiza la preservación de fincas asociadas (integridad referencial histórica).
    """
    try:
        municipio = Municipio.objects.get(pk=pk)
    except Municipio.DoesNotExist:
        return Response(
            {"error": "Municipio no encontrado."},
            status=status.HTTP_404_NOT_FOUND,
        )

    auth = JWTAuthentication()
    token = getattr(request, "auth", None)
    if token is None:
        try:
            res = auth.authenticate(request)
            if res is not None:
                user_auth, token = res
                request.user = user_auth
                request.auth = token
        except (InvalidToken, TokenError):
            pass

    usuario_autenticado = getattr(request.user, "is_authenticated", False) or (token is not None)
    if not usuario_autenticado:
        return Response(
            {"error": "Se requiere un token de autenticación válido."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    role_code = ""
    if token and hasattr(token, "get"):
        role_code = token.get("role_code", "") or ""
    if not role_code and hasattr(request, "session"):
        role_code = request.session.get("rol", "")
    if not role_code and hasattr(request.user, "rol") and hasattr(request.user.rol, "codigo"):
        role_code = request.user.rol.codigo

    es_super = getattr(request.user, "is_superuser", False)

    if not es_super and (not role_code or not rol_puede_administrar_catalogos(role_code)):
        return Response(
            {"error": "No tiene permiso para acceder a este recurso."},
            status=status.HTTP_403_FORBIDDEN,
        )

    from .services import toggle_estado_municipio, inactivar_municipio, reactivar_municipio

    activo_deseado = request.data.get("activo") if hasattr(request, "data") and isinstance(request.data, dict) else None
    if activo_deseado is not None:
        if bool(activo_deseado):
            municipio_res, mensaje = reactivar_municipio(municipio)
        else:
            municipio_res, mensaje = inactivar_municipio(municipio)
    else:
        municipio_res, mensaje = toggle_estado_municipio(municipio)

    data = MunicipioSerializer(municipio_res).data
    data["mensaje"] = mensaje
    return Response(data, status=status.HTTP_200_OK)


# ==============================================================================
# Vistas Web de Administración del Catálogo de Municipios (HU-09 / SCRUM-111)
# ==============================================================================

@permiso_requerido_sesion(
    "catalogos_maestros.consultar",
    forbidden_on_denied=True,
)
def admin_municipios_view(request):
    """
    Pantalla web principal de administración del catálogo de municipios (SCRUM-111).
    - Permite consultar municipios con filtros combinados por búsqueda de texto, departamento y estado.
    - Presenta métricas clave del catálogo y fincas vinculadas.
    - Ofrece acciones para crear, editar e inactivar/activar territorios según permisos RBAC.
    """
    # El productor solo ve los municipios donde tiene fincas activas y cuenta solo las
    # suyas; los demás roles (p. ej. administrador) ven y cuentan todo el catálogo.
    es_productor = getattr(request, "session", {}).get("rol") == "PRODUCTOR"
    if es_productor:
        productor_id = _resolver_productor_id(request)
        fincas_propias = Finca.objects.filter(
            productor_id=productor_id, activo=True, municipio__isnull=False
        ) if productor_id else Finca.objects.none()
        catalogo = Municipio.objects.filter(
            pk__in=fincas_propias.values_list("municipio_id", flat=True)
        )
        queryset = catalogo.annotate(
            total_fincas=Count(
                "fincas",
                filter=Q(fincas__productor_id=productor_id, fincas__activo=True),
            )
        )
    else:
        fincas_propias = Finca.objects.filter(municipio__isnull=False)
        catalogo = Municipio.objects.all()
        queryset = catalogo.annotate(total_fincas=Count("fincas"))
    queryset = queryset.order_by("departamento", "nombre")

    q = request.GET.get("q", "").strip()
    if q:
        queryset = queryset.filter(Q(nombre__icontains=q) | Q(codigo__icontains=q))

    filtro_dep = request.GET.get("departamento", "").strip()
    if filtro_dep:
        queryset = queryset.filter(departamento__iexact=filtro_dep)

    filtro_estado = request.GET.get("estado", "").strip().lower()
    if filtro_estado in ("activos", "activas"):
        queryset = queryset.filter(activo=True)
    elif filtro_estado in ("inactivos", "inactivas"):
        queryset = queryset.filter(activo=False)
    else:
        filtro_estado = ""

    total_municipios = catalogo.count()
    activos = catalogo.filter(activo=True).count()
    inactivos = catalogo.filter(activo=False).count()
    total_fincas = fincas_propias.count()

    departamentos = (
        catalogo.values_list("departamento", flat=True)
        .distinct()
        .order_by("departamento")
    )

    form_crear = MunicipioForm()

    return render(
        request,
        "fincas/admin_municipios.html",
        {
            "municipios": queryset,
            "total_municipios": total_municipios,
            "metricas": {
                "total": total_municipios,
                "activos": activos,
                "inactivos": inactivos,
                "total_fincas": total_fincas,
            },
            "departamentos": departamentos,
            "query_q": q,
            "filtro_dep": filtro_dep,
            "filtro_estado": filtro_estado,
            "form_crear": form_crear,
            "es_vista_productor": es_productor,
        },
    )


@permiso_requerido_sesion(
    "catalogos_maestros.administrar",
    forbidden_on_denied=True,
)
def crear_municipio_web_view(request):
    """
    Procesa la creación web de un nuevo municipio en el catálogo (SCRUM-111 / SCRUM-112).
    Aplica Service Layer con validación completa y feedback mediante messages.
    """
    if request.method == "POST":
        form = MunicipioForm(request.POST)
        if form.is_valid():
            nombre = form.cleaned_data["nombre"]
            departamento = form.cleaned_data["departamento"]
            codigo = form.cleaned_data.get("codigo")
            activo = form.cleaned_data.get("activo", True)

            try:
                municipio = crear_municipio(
                    nombre=nombre,
                    departamento=departamento,
                    codigo=codigo,
                    activo=activo,
                )
                messages.success(
                    request,
                    f"Municipio «{municipio.nombre}» registrado exitosamente con código {municipio.codigo}.",
                )
                return redirect("admin_municipios")
            except Exception as e:
                messages.error(request, f"Error al registrar el municipio: {e}")
        else:
            messages.error(request, "Por favor revise los errores señalados en el formulario.")
    else:
        form = MunicipioForm()

    return render(request, "fincas/crear_municipio.html", {"form": form})


@permiso_requerido_sesion(
    "catalogos_maestros.administrar",
    forbidden_on_denied=True,
)
def editar_municipio_web_view(request, pk):
    """
    Muestra y procesa el formulario de edición de un municipio existente (SCRUM-111 / SCRUM-110).
    """
    municipio = get_object_or_404(Municipio, pk=pk)

    if request.method == "POST":
        form = MunicipioForm(request.POST, instance=municipio)
        if form.is_valid():
            try:
                municipio_actualizado = editar_municipio(
                    municipio,
                    nombre=form.cleaned_data["nombre"],
                    departamento=form.cleaned_data["departamento"],
                    codigo=form.cleaned_data.get("codigo"),
                    activo=form.cleaned_data.get("activo"),
                )
                messages.success(
                    request,
                    f"Municipio «{municipio_actualizado.nombre}» actualizado exitosamente.",
                )
                return redirect("admin_municipios")
            except Exception as e:
                messages.error(request, f"Error al actualizar el municipio: {e}")
        else:
            messages.error(request, "Por favor revise los errores señalados en el formulario.")
    else:
        form = MunicipioForm(instance=municipio)

    total_fincas = municipio.total_fincas_asociadas

    return render(
        request,
        "fincas/editar_municipio.html",
        {
            "form": form,
            "municipio": municipio,
            "total_fincas": total_fincas,
        },
    )


@permiso_requerido_sesion(
    "catalogos_maestros.administrar",
    forbidden_on_denied=True,
)
def alternar_estado_municipio_web_view(request, pk):
    """
    Activa o inactiva lógicamente un municipio desde la interfaz web (SCRUM-111 / SCRUM-113).
    Preserva intacta la integridad referencial con fincas asociadas.
    """
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    municipio = get_object_or_404(Municipio, pk=pk)
    municipio_res, mensaje = toggle_estado_municipio(municipio)

    messages.success(request, mensaje)
    return redirect("admin_municipios")


@permiso_requerido_sesion("fincas.consultar")
def mis_fincas_view(request):
    """
    Vista web "Mis Fincas" (SCRUM-92 / HU06-ST6).

    Criterio de Aceptación (DoD): "Implementar la consulta o vista que
    permita visualizar las fincas ya asociadas a cada productor."

    Punto clave de seguridad (también cubre el criterio de "aislamiento
    entre usuarios" de SCRUM-93 / HU06-ST7): el listado SIEMPRE se filtra
    por el productor realmente autenticado (`_resolver_productor_id`), que
    es el mismo helper que ya usan `registrar_finca_view` y
    `api_crear_finca_view`. Nunca se expone aquí el catálogo completo de
    fincas de todos los productores -- cada quien ve únicamente las suyas.
    """
    if _resolver_rol_codigo(request).upper() == "ASOCIACION":
        # La asociación no tiene fincas propias: su espacio es el de sus productores afiliados.
        return redirect("panel_asociacion")

    productor_id = _resolver_productor_id(request)
    if not productor_id:
        messages.error(
            request,
            "Debe iniciar sesión con su cuenta de productor para ver sus fincas."
        )
        return redirect(f"{reverse('login')}?next={request.path}")

    fincas = (
        Finca.objects.filter(productor_id=productor_id, activo=True)
        .select_related("municipio")
        .annotate(num_cosechas=Count("cosechas", filter=Q(cosechas__activo=True)))
        .order_by("-creado_en")
    )

    # Subconjunto georreferenciado, serializado para el mapa (fincas sin
    # coordenadas simplemente no se pintan como marcador, pero sí aparecen
    # en el listado de tarjetas de la plantilla).
    fincas_geo = [
        {
            "nombre": finca.nombre,
            "municipio": finca.municipio.nombre,
            "vereda": finca.vereda or "",
            "lat": finca.latitud,
            "lng": finca.longitud,
        }
        for finca in fincas
        if finca.tiene_georreferenciacion
    ]

    trazabilidad = resumen_trazabilidad_productor(productor_id)

    return render(
        request,
        "fincas/mis_fincas.html",
        {
            "fincas": fincas,
            "fincas_geo": fincas_geo,
            "trazabilidad": trazabilidad,
            "produccion": resumen_flujo_produccion(productor_id),
            "panel": resumen_panel_productor(productor_id, trazabilidad),
            "invitaciones_pendientes": len(listar_invitaciones_pendientes_productor(productor_id)),
        },
    )


@api_view(["POST"])
def api_crear_cosecha_view(request):
    """
    Endpoint REST para registrar cosechas de café (HU-12 / SCRUM-137).
    POST /fincas/api/cosechas/
    Body: {
        "finca": <id>,
        "variedad": <id opcional>,
        "fecha_cosecha": "YYYY-MM-DD",
        "cantidad_total": <decimal>
    }

    Criterios de aceptación aplicados:
    1. La finca y la variedad deben ser válidas (SCRUM-140):
       - Identifica al productor autenticado (_resolver_productor_id).
       - Verifica que la finca pertenezca a su cuenta (aislamiento).
       - Valida existencia y estado activo de finca y variedad.
    2. Las cantidades deben ser mayores a cero (cantidad_total > 0).
    3. Se inicializa cantidad_disponible = cantidad_total (vía crear_cosecha).
    """
    productor_id = _resolver_productor_id(request)
    if not productor_id:
        return Response(
            {"error": "No se pudo identificar al productor autenticado."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    serializer = CosechaCreateSerializer(data=request.data)
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    finca_id = serializer.validated_data["finca"]
    variedad_id = serializer.validated_data.get("variedad")
    fecha_cosecha = serializer.validated_data["fecha_cosecha"]
    cantidad_total = serializer.validated_data["cantidad_total"]

    try:
        finca = Finca.objects.get(pk=finca_id)
    except (Finca.DoesNotExist, ValueError, TypeError):
        return Response(
            {"finca": ["La finca indicada no existe."]},
            status=status.HTTP_404_NOT_FOUND,
        )

    if str(finca.productor_id) != str(productor_id):
        return Response(
            {"error": "La finca indicada no pertenece a su cuenta de productor."},
            status=status.HTTP_403_FORBIDDEN,
        )

    try:
        cosecha = crear_cosecha(
            finca_id=finca_id,
            fecha_cosecha=fecha_cosecha,
            cantidad_total=cantidad_total,
            variedad_id=variedad_id,
            productor_id=productor_id,
        )
    except ValidationError as exc:
        detalle = exc.message_dict if hasattr(exc, "message_dict") else {"error": exc.messages}
        return Response(detalle, status=status.HTTP_400_BAD_REQUEST)

    return Response(CosechaSerializer(cosecha).data, status=status.HTTP_201_CREATED)


@api_view(["POST"])
def api_crear_lote_view(request):
    """
    Endpoint REST para registrar lotes de café a partir de una cosecha
    existente (HU13-ST2 / SCRUM-142).
    POST /fincas/api/lotes/
    Body: {"cosecha": <id>, "cantidad": <decimal>, "codigo": <str opcional>}

    Igual que `api_crear_finca_view`, el productor se resuelve del
    usuario realmente autenticado (`_resolver_productor_id`), nunca de un
    campo del body. Además se verifica que la cosecha indicada pertenezca
    a una finca de ESE productor (aislamiento entre usuarios, mismo
    criterio que ya se exige en HU06-ST6/ST7): nadie puede crear lotes a
    partir de la cosecha de otro productor.

    Toda la lógica de negocio (código único, cantidad vs. saldo
    disponible, descuento transaccional) vive en `services.crear_lote`;
    esta vista solo identifica al productor, autoriza y traduce el
    resultado a una respuesta HTTP.
    """
    productor_id = _resolver_productor_id(request)
    if not productor_id:
        return Response(
            {"error": "No se pudo identificar al productor autenticado."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    cosecha_id = request.data.get("cosecha") or request.data.get("cosecha_id")
    if not cosecha_id:
        return Response(
            {"cosecha": ["Este campo es obligatorio."]},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        cosecha = Cosecha.objects.select_related("finca").get(pk=cosecha_id)
    except (Cosecha.DoesNotExist, ValueError, TypeError):
        return Response(
            {"cosecha": ["La cosecha indicada no existe."]},
            status=status.HTTP_404_NOT_FOUND,
        )

    if str(cosecha.finca.productor_id) != str(productor_id):
        return Response(
            {"error": "La cosecha indicada no pertenece a su cuenta de productor."},
            status=status.HTTP_403_FORBIDDEN,
        )

    try:
        lote = crear_lote(
            cosecha_id=cosecha_id,
            cantidad=request.data.get("cantidad"),
            codigo=request.data.get("codigo"),
            proceso_beneficio_id=request.data.get("proceso_beneficio_id"),
            estado_lote_id=request.data.get("estado_lote_id"),
            etapa_beneficio=request.data.get("etapa_beneficio") or None,
            fecha_etapa=request.data.get("fecha_etapa") or None,
        )
    except ValidationError as exc:
        detalle = exc.message_dict if hasattr(exc, "message_dict") else {"error": exc.messages}
        return Response(detalle, status=status.HTTP_400_BAD_REQUEST)

    return Response(LoteSerializer(lote).data, status=status.HTTP_201_CREATED)


def _serializar_evento_historial_comercial(evento):
    """Convierte un evento del historial consolidado a valores JSON seguros."""
    fecha = evento["fecha"]
    if hasattr(fecha, "isoformat"):
        fecha = fecha.isoformat()

    fecha_estimada_cierre = evento.get("fecha_estimada_cierre")
    if fecha_estimada_cierre is not None and hasattr(fecha_estimada_cierre, "isoformat"):
        fecha_estimada_cierre = fecha_estimada_cierre.isoformat()

    cantidad_kg = evento.get("cantidad_kg")
    precio_por_kg = evento.get("precio_por_kg")
    presupuesto = evento.get("presupuesto")
    precio_total = evento.get("precio_total")

    return {
        "tipo_operacion": evento["tipo_operacion"],
        "tipo": evento["tipo"],
        "fecha": fecha,
        "comprador_id": str(evento["comprador_id"]),
        "comprador_correo": evento.get("comprador_correo", ""),
        "registrado_por_id": (
            str(evento["registrado_por_id"])
            if evento.get("registrado_por_id") is not None
            else None
        ),
        "cantidad_kg": str(cantidad_kg) if cantidad_kg is not None else None,
        "precio_por_kg": str(precio_por_kg) if precio_por_kg is not None else None,
        "presupuesto": str(presupuesto) if presupuesto is not None else None,
        "precio_total": str(precio_total) if precio_total is not None else None,
        "codigo_comprobante": evento.get("codigo_comprobante"),
        "estado": evento["estado"],
        "estado_display": evento["estado_display"],
        "observaciones": evento.get("observaciones", ""),
        "fecha_estimada_cierre": fecha_estimada_cierre,
    }


@api_view(["GET"])
@authentication_classes([JWTAuthentication, SessionAuthentication])
@permission_classes([AllowAny])
def api_historial_comercial_lote_view(request, pk):
    """
    HU25-ST2 (SCRUM-280): consulta GET de la línea de tiempo comercial de un lote.
    Solo el productor dueño puede consultar el historial de su lote.
    """
    productor_id = _resolver_productor_id(request)
    if not productor_id:
        return Response(
            {"error": "Debe autenticarse como productor para consultar el historial comercial."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    rol = _resolver_rol_codigo(request)
    if rol and str(rol).upper() != "PRODUCTOR":
        return Response(
            {"error": "Acceso denegado.", "detalles": {"permiso": "Solo el rol Productor puede consultar este historial."}},
            status=status.HTTP_403_FORBIDDEN,
        )

    try:
        resultado = obtener_historial_comercial_lote(
            lote_id=pk,
            productor_id=productor_id,
        )
    except ValidationError as exc:
        detalles = exc.message_dict if hasattr(exc, "message_dict") else {"error": str(exc)}
        if "permiso" in detalles:
            return Response(
                {"error": "Acceso denegado.", "detalles": detalles},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(
            {"error": "Lote no encontrado.", "detalles": detalles},
            status=status.HTTP_404_NOT_FOUND,
        )

    eventos = [
        _serializar_evento_historial_comercial(evento)
        for evento in resultado["eventos"]
    ]
    return Response(
        {
            "lote_id": resultado["lote_id"],
            "lote_codigo": resultado["lote_codigo"],
            "productor_id": resultado["productor_id"],
            "total_eventos": len(eventos),
            "eventos": eventos,
        },
        status=status.HTTP_200_OK,
    )


@api_view(["GET"])
@permission_classes([AllowAny])
@limitar_consultas_publicas
def api_consultar_lote_view(request, pk):
    """
    Consulta el estado comercial actual y su última actualización.
    Pasa por la puerta de acceso del QR (baja, QR inactivo, visibilidad PRIVADA) y
    solo el productor dueño ve quién hizo el último cambio de estado.
    """
    try:
        lote = (
            Lote.objects.select_related("cosecha__finca", "proceso_beneficio", "estado_lote", "codigo_qr")
            .prefetch_related("historial_estados_comerciales")
            .get(pk=pk)
        )
    except Lote.DoesNotExist:
        return Response(
            {"error": "El lote indicado no existe."},
            status=status.HTTP_404_NOT_FOUND,
        )

    acceso = evaluar_acceso_lote(lote, _resolver_productor_id(request), rol=_resolver_rol_codigo(request))
    if not acceso["permitido"]:
        if acceso["status"] == 404:
            return Response({"error": "El lote indicado no existe."}, status=status.HTTP_404_NOT_FOUND)
        return Response(
            {"error": acceso["motivo"], "acceso_restringido": True},
            status=status.HTTP_403_FORBIDDEN,
        )

    data = LoteSerializer(lote).data
    ultimo_historial = lote.historial_estados_comerciales.first()
    if ultimo_historial:
        cambio = {
            "estado_anterior": ultimo_historial.estado_anterior,
            "estado_nuevo": ultimo_historial.estado_nuevo,
            "fecha": ultimo_historial.creado_en,
            "motivo": ultimo_historial.motivo,
        }
        if acceso["es_propietario"]:
            cambio["usuario_responsable_id"] = ultimo_historial.usuario_responsable_id
            cambio["usuario_responsable_correo"] = ultimo_historial.usuario_responsable_correo
        data["ultimo_cambio_estado"] = cambio
    else:
        data["ultimo_cambio_estado"] = None
    return Response(data, status=status.HTTP_200_OK)


@api_view(["GET", "POST", "PUT", "PATCH"])
def api_caracteristicas_calidad_view(request, lote_id):
    """
    CRUD REST de las características de calidad de un lote (HU15-ST1).

    La URL anidada garantiza que la relación se resuelva desde un lote
    existente y evita aceptar un lote arbitrario en el cuerpo de la petición.
    """
    try:
        lote = Lote.objects.get(pk=lote_id)
    except (Lote.DoesNotExist, ValueError, TypeError):
        return Response(
            {"lote": ["El lote indicado no existe."]},
            status=status.HTTP_404_NOT_FOUND,
        )

    caracteristicas = CaracteristicasCalidad.objects.filter(lote=lote).first()

    if request.method == "GET":
        if caracteristicas is None:
            return Response(
                {"detail": "El lote no tiene características de calidad registradas."},
                status=status.HTTP_404_NOT_FOUND,
            )
        return Response(CaracteristicasCalidadSerializer(caracteristicas).data)

    if not _puede_modificar_calidad(request, lote):
        return Response(
            {"detail": "Solo el productor dueño del lote o un catador puede modificar su información de calidad."},
            status=status.HTTP_403_FORBIDDEN,
        )

    if request.method == "POST":
        if caracteristicas is not None:
            return Response(
                {"lote": ["El lote ya tiene características de calidad registradas."]},
                status=status.HTTP_400_BAD_REQUEST,
            )
        serializer = CaracteristicasCalidadSerializer(
            data=request.data,
            context={"lote": lote},
        )
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    if caracteristicas is None:
        return Response(
            {"detail": "El lote no tiene características de calidad registradas."},
            status=status.HTTP_404_NOT_FOUND,
        )

    serializer = CaracteristicasCalidadSerializer(
        caracteristicas,
        data=request.data,
        partial=request.method == "PATCH",
    )
    if serializer.is_valid():
        serializer.save()
        return Response(serializer.data)
    return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


@permiso_requerido_sesion("cosechas.crear")
def registrar_cosecha_view(request):
    """
    Vista web de registro de cosechas (complemento de HU-13, ver nota en
    el docstring del módulo y en `fincas/forms.py`). El productor solo
    puede registrar cosechas de SUS PROPIAS fincas -- el queryset del
    formulario ya viene limitado por `productor_id`, y `clean_finca()`
    lo vuelve a verificar por si el POST fue manipulado.
    """
    productor_id = _resolver_productor_id(request)
    if not productor_id:
        messages.error(
            request,
            "Debe iniciar sesión con su cuenta de productor para registrar una cosecha."
        )
        return redirect(f"{reverse('login')}?next={request.path}")

    tiene_fincas = Finca.objects.filter(productor_id=productor_id, activo=True).exists()
    if not tiene_fincas:
        messages.warning(
            request,
            "Debe registrar al menos una finca antes de poder registrar una cosecha."
        )
        return redirect("mis_fincas")

    if request.method == "POST":
        form = CosechaRegistroForm(request.POST, productor_id=productor_id)
        if form.is_valid():
            cosecha = form.save()
            messages.success(
                request,
                f"Cosecha registrada exitosamente para la finca '{cosecha.finca.nombre}' "
                f"({cosecha.cantidad_total} kg)."
            )
            return redirect("cosecha_registro")
        else:
            messages.error(
                request,
                "Por favor revise los errores señalados en el formulario antes de continuar."
            )
    else:
        form = CosechaRegistroForm(productor_id=productor_id)

    ultimas_cosechas = (
        Cosecha.objects.filter(finca__productor_id=productor_id)
        .select_related("finca", "variedad")
        .order_by("-creado_en")[:5]
    )

    return render(
        request,
        "fincas/registro_cosecha.html",
        {"form": form, "ultimas_cosechas": ultimas_cosechas},
    )


@permiso_requerido_sesion("lotes.crear")
def registrar_lote_view(request):
    """
    Vista web de registro de lotes (HU13-ST4 / SCRUM-144): formulario
    para que el productor seleccione una de sus cosechas con saldo
    disponible, ingrese el código del lote (opcional) y la cantidad.

    Toda la lógica de negocio (código único, cantidad vs. saldo
    disponible, descuento transaccional automático) vive en
    `services.crear_lote` -- la misma función que usa
    `api_crear_lote_view` -- así que el flujo web y el flujo API nunca
    pueden quedar desincronizados en las reglas que aplican.
    """
    productor_id = _resolver_productor_id(request)
    if not productor_id:
        messages.error(
            request,
            "Debe iniciar sesión con su cuenta de productor para registrar un lote."
        )
        return redirect(f"{reverse('login')}?next={request.path}")

    tiene_cosechas_con_saldo = Cosecha.objects.filter(
        finca__productor_id=productor_id, activo=True, cantidad_disponible__gt=0
    ).exists()
    if not tiene_cosechas_con_saldo:
        messages.warning(
            request,
            "Debe registrar una cosecha con saldo disponible antes de poder crear lotes."
        )
        return redirect("cosecha_registro")

    if request.method == "POST":
        form = LoteRegistroForm(request.POST, productor_id=productor_id)
        if form.is_valid():
            cosecha = form.cleaned_data["cosecha"]
            try:
                lote = crear_lote(
                    cosecha_id=cosecha.pk,
                    cantidad=form.cleaned_data["cantidad"],
                    codigo=form.cleaned_data.get("codigo") or None,
                )
            except ValidationError as exc:
                # Traduce los errores de negocio de crear_lote() (que no
                # conoce nada de formularios web) a errores de campo del
                # formulario, para que se muestren igual que cualquier
                # otro error de validación.
                errores = exc.message_dict if hasattr(exc, "message_dict") else {"__all__": exc.messages}
                for campo, lista_errores in errores.items():
                    destino = campo if campo in form.fields else None
                    for error in lista_errores:
                        form.add_error(destino, error)
                messages.error(
                    request,
                    "Por favor revise los errores señalados en el formulario antes de continuar."
                )
            else:
                messages.success(
                    request,
                    f"Lote '{lote.codigo}' registrado exitosamente ({lote.cantidad} kg)."
                )
                return redirect("lote_registro")
        else:
            messages.error(
                request,
                "Por favor revise los errores señalados en el formulario antes de continuar."
            )
    else:
        form = LoteRegistroForm(productor_id=productor_id)

    ultimos_lotes = (
        Lote.objects.filter(cosecha__finca__productor_id=productor_id)
        .select_related("cosecha", "cosecha__finca")
        .order_by("-creado_en")[:5]
    )

    return render(
        request,
        "fincas/registro_lote.html",
        {"form": form, "ultimos_lotes": ultimos_lotes},
    )


@permiso_requerido_sesion("lotes.consultar")
def mis_lotes_view(request):
    """
    Vista web de listado de lotes del productor autenticado, con filtro
    opcional por finca vía `?finca=<id>` (petición directa del usuario al
    revisar HU-13 en local: no hay todavía ninguna pantalla para consultar
    los lotes que ya se registraron, aunque las "etapas de beneficio" -- el
    historial de qué pasa después del lote -- quedaron para otro sprint).

    Aislamiento entre productores: el queryset base ya está filtrado por
    `cosecha__finca__productor_id=productor_id`, así que un `?finca=<id>`
    que apunte a la finca de OTRO productor nunca puede filtrar lotes
    ajenos -- el AND de ambos filtros simplemente no devuelve nada, sin
    necesidad de un chequeo de error aparte.
    """
    if _resolver_rol_codigo(request).upper() == "ASOCIACION":
        return redirect("panel_asociacion")

    productor_id = _resolver_productor_id(request)
    if not productor_id:
        messages.error(
            request,
            "Debe iniciar sesión con su cuenta de productor para ver sus lotes."
        )
        return redirect(f"{reverse('login')}?next={request.path}")

    lotes = (
        Lote.objects.filter(cosecha__finca__productor_id=productor_id)
        .select_related(
            "cosecha",
            "cosecha__finca",
            "cosecha__finca__municipio",
            "cosecha__variedad",
            "proceso_beneficio",
            "estado_lote",
            "caracteristicas_calidad",
            "codigo_qr",
        )
        .prefetch_related(
            Prefetch(
                "etapas_beneficio",
                queryset=EtapaBeneficio.objects.filter(activo=True),
                to_attr="etapas_activas",
            )
        )
        .order_by("-creado_en")
    )

    fincas_productor = Finca.objects.filter(
        productor_id=productor_id, activo=True
    ).order_by("nombre")

    finca_id_raw = request.GET.get("finca", "").strip()
    finca_seleccionada = None
    if finca_id_raw:
        try:
            finca_id = int(finca_id_raw)
        except (TypeError, ValueError):
            messages.warning(request, "El filtro de finca no es válido; se muestran todos los lotes.")
        else:
            lotes = lotes.filter(cosecha__finca_id=finca_id)
            finca_seleccionada = fincas_productor.filter(pk=finca_id).first()

    # Precalculamos el estado de publicación, validación y QR para la interfaz
    lotes_info = []
    for lote in lotes:
        es_valido, errores_val = validar_lote_para_publicacion(lote)
        alerta_trazabilidad = construir_alerta_trazabilidad_lote(lote)
        qr_obj = getattr(lote, "codigo_qr", None)
        if not qr_obj:
            try:
                qr_obj = sincronizar_o_generar_qr_lote(lote)
            except Exception:
                qr_obj = None
        lotes_info.append({
            "lote": lote,
            "codigo_qr": qr_obj,
            "puede_publicar": es_valido,
            "errores_publicacion": errores_val,
            "alerta_trazabilidad": alerta_trazabilidad,
        })

    return render(
        request,
        "fincas/mis_lotes.html",
        {
            "lotes_info": lotes_info,
            "lotes": lotes,
            "fincas": fincas_productor,
            "finca_seleccionada": finca_seleccionada,
            "finca_id_filtro": finca_id_raw,
            "total_interes_sin_ver": listar_manifestaciones_interes_productor(
                productor_id=productor_id, solo_no_vistas=True
            ).count(),
        },
    )


@permiso_requerido_sesion("lotes.consultar")
def manifestaciones_interes_productor_view(request):
    """
    HU22-ST1 (SCRUM-260): panel del productor para ver las manifestaciones
    de interes que ha recibido sobre sus lotes -- el mecanismo real de
    notificacion in-app, ya que el proyecto no tiene correo (EMAIL_BACKEND)
    configurado. Usa el mismo permiso que 'Mis Lotes' (lotes.consultar): ver
    quien se interesa en tus lotes es parte de consultar tus propios lotes.
    """
    productor_id = _resolver_productor_id(request)
    if not productor_id:
        messages.error(
            request,
            "Debe iniciar sesión con su cuenta de productor para ver sus manifestaciones de interés."
        )
        return redirect(f"{reverse('login')}?next={request.path}")

    manifestaciones = listar_manifestaciones_interes_productor(productor_id=productor_id)

    return render(
        request,
        "fincas/manifestaciones_interes.html",
        {"manifestaciones": manifestaciones},
    )


@permiso_requerido_sesion("manifestaciones_interes.consultar_propias")
def mis_intereses_comprador_view(request):
    """
    Panel "Mis intereses" del comprador: las manifestaciones de interés que
    él mismo envió y cómo van las negociaciones que abrió el productor
    (HU-22 / HU-23, vista de solo lectura del lado del comprador).

    Solo muestra lo suyo: el servicio filtra por el comprador de la sesión.
    """
    comprador_id = _resolver_productor_id(request)
    if not comprador_id:
        messages.error(request, "Debe iniciar sesión con su cuenta de comprador para ver sus intereses.")
        return redirect(f"{reverse('login')}?next={request.path}")

    intereses = listar_manifestaciones_interes_comprador(comprador_id=comprador_id)
    return render(
        request,
        "fincas/mis_intereses.html",
        {
            "intereses": intereses,
            "total_en_curso": sum(1 for i in intereses if not i["cerrada"]),
            "total_aceptadas": sum(1 for i in intereses if i["estado"] == "ACEPTADA"),
        },
    )


@permiso_requerido_sesion("lotes.consultar")
def marcar_manifestacion_interes_vista_web_view(request, pk):
    """
    Acción web para que el productor marque una manifestación de interés
    como vista (HU22-ST1 / SCRUM-260), validando siempre que el lote sea
    realmente suyo antes de permitirlo (lo hace el propio servicio).
    """
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    productor_id = _resolver_productor_id(request)
    if not productor_id:
        messages.error(request, "Debe iniciar sesión para realizar esta acción.")
        return redirect("login")

    try:
        marcar_manifestacion_interes_vista(manifestacion_id=pk, productor_id=productor_id)
    except ValidationError as exc:
        msg_dict = exc.message_dict if hasattr(exc, "message_dict") else {}
        if msg_dict:
            primer_error = next(iter(msg_dict.values()))[0]
            messages.error(request, primer_error)
        else:
            messages.error(request, f"No se pudo actualizar la manifestación: {exc}")

    return redirect("mis_manifestaciones_interes")
# =============================================================================
# API REST FICHA DIGITAL CONSOLIDADA POR LOTE (HU-17 / SCRUM-167)
# =============================================================================

def _auditar_consulta_lote(**kwargs):
    """Registra la auditoría sin romper la consulta, pero dejando rastro si la auditoría falla."""
    try:
        registrar_auditoria_ficha_digital(**kwargs)
    except Exception:
        logger.warning("No se pudo registrar la auditoría de consulta de ficha.", exc_info=True)


def _lote_para_acceso(lote_id):
    return (
        Lote.objects.select_related("cosecha__finca", "codigo_qr")
        .filter(id=lote_id)
        .first()
    )


@api_view(["GET"])
@permission_classes([AllowAny])
@limitar_consultas_publicas
def api_consultar_ficha_digital_view(request, codigo=None):
    """
    Endpoint REST para consultar la ficha digital consolidada de un lote (HU-17 / SCRUM-167).
    GET /fincas/api/lotes/<str:codigo>/ficha/
    GET /fincas/api/v1/lotes/<str:codigo>/ficha/

    Es de consulta pública, pero pasa por la misma puerta de acceso que el QR:
    respeta la visibilidad PRIVADA, la baja del lote y la desactivación del QR, y
    entrega a terceros la ficha sin datos personales ni coordenadas exactas.
    """
    if not codigo or not str(codigo).strip():
        return Response(
            {"error": "Debe especificar un código o identificador de lote válido."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    codigo_limpio = str(codigo).strip()
    try:
        ficha_data = obtener_ficha_consolidada_lote(codigo_limpio)
    except ValidationError as exc:
        msg = (
            exc.message_dict.get("lote", ["Lote no encontrado"])[0]
            if hasattr(exc, "message_dict") and "lote" in exc.message_dict
            else "Lote no encontrado"
        )
        return Response({"error": msg}, status=status.HTTP_404_NOT_FOUND)
    except Exception:
        logger.exception("Error al consolidar la ficha digital del lote %s", codigo_limpio)
        return Response(
            {"error": "Error al procesar la ficha digital."},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    lote_obj = _lote_para_acceso(ficha_data["id"])
    if lote_obj is None:
        return Response({"error": "Lote no encontrado"}, status=status.HTTP_404_NOT_FOUND)
    acceso = evaluar_acceso_lote(lote_obj, _resolver_productor_id(request), rol=_resolver_rol_codigo(request))
    if not acceso["permitido"]:
        _auditar_consulta_lote(
            lote=lote_obj,
            tipo_evento=BitacoraFichaDigital.TIPO_CONSULTA_API,
            request=request,
            es_consistente=False,
            usuario_identificador="Consulta API / Acceso denegado",
            detalles={"canal": "api_rest_bloqueo", "motivo": acceso["motivo"], "ruta": request.path},
        )
        if acceso["status"] == 404:
            return Response({"error": "Lote no encontrado"}, status=status.HTTP_404_NOT_FOUND)
        return Response(
            {"error": acceso["motivo"], "acceso_restringido": True},
            status=status.HTTP_403_FORBIDDEN,
        )

    ficha_data = sanitizar_ficha_por_visibilidad(
        ficha_data, acceso["qr"], es_propietario=acceso["es_propietario"]
    )

    serializer = FichaDigitalSerializer(data=ficha_data)
    if not serializer.is_valid():
        logger.error("Ficha consolidada inconsistente: %s", serializer.errors)
        return Response(
            {"error": "Inconsistencia interna en los datos de la ficha consolidada."},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    # Registrar auditoría de consulta API / QR (HU-17 / ST7 - SCRUM-172)
    _auditar_consulta_lote(
        lote=lote_obj,
        tipo_evento=BitacoraFichaDigital.TIPO_CONSULTA_API,
        request=request,
        completitud_porcentaje=ficha_data.get("completitud_porcentaje", 0),
        es_consistente=ficha_data.get("es_consistente", True),
        detalles={"canal": "api_rest", "ruta": request.path},
    )

    return Response(serializer.data, status=status.HTTP_200_OK)


# =============================================================================
# VISTA WEB FICHA DIGITAL CONSOLIDADA POR LOTE (HU-17 / SCRUM-168)
# =============================================================================

def _redirigir_login_si_qr_sin_sesion(request, requiere_sesion_qr: bool):
    """
    Exige sesión iniciada al escanear rutas de código QR, enviando al usuario
    al login con `?next=` sin mostrar ni filtrar datos de trazabilidad.
    """
    if requiere_sesion_qr and not _resolver_productor_id(request):
        query = urlencode({"next": request.get_full_path()})
        return redirect(f"{reverse('login')}?{query}")
    return None


@limitar_consultas_publicas
def ficha_digital_web_view(request, codigo=None, requiere_sesion_qr: bool = False):
    """
    Vista web de la Ficha Digital Consolidada por Lote (HU-17 / SCRUM-168).
    Cualquier interesado puede consultarla desde el catálogo cuando el lote y su
    visibilidad lo permiten; en las rutas de escaneo QR (`/trazabilidad/lote/...`)
    exige sesión iniciada y redirige al login si el visitante es anónimo.
    """
    redir = _redirigir_login_si_qr_sin_sesion(request, requiere_sesion_qr)
    if redir is not None:
        return redir

    if not codigo or not str(codigo).strip():
        return render(request, "fincas/ficha_digital_error.html", {"codigo": ""}, status=400)

    codigo_limpio = str(codigo).strip()
    try:
        ficha = obtener_ficha_consolidada_lote(codigo_limpio)
    except ValidationError:
        return render(request, "fincas/ficha_digital_error.html", {"codigo": codigo_limpio}, status=404)
    except Exception:
        logger.exception("Error al consolidar la ficha digital del lote %s", codigo_limpio)
        return render(
            request,
            "fincas/ficha_digital_error.html",
            {"codigo": codigo_limpio, "error_detalle": "No se pudo procesar la ficha digital."},
            status=500,
        )

    lote_obj = _lote_para_acceso(ficha["id"])
    if lote_obj is None:
        return render(request, "fincas/ficha_digital_error.html", {"codigo": codigo_limpio}, status=404)

    acceso = evaluar_acceso_lote(lote_obj, _resolver_productor_id(request), rol=_resolver_rol_codigo(request))
    if not acceso["permitido"]:
        _auditar_consulta_lote(
            lote=lote_obj,
            tipo_evento=BitacoraFichaDigital.TIPO_CONSULTA_WEB,
            request=request,
            es_consistente=False,
            detalles={"canal": "web_bloqueo", "motivo": acceso["motivo"], "ruta": request.path},
        )
        if acceso["status"] == 404:
            return render(request, "fincas/ficha_digital_error.html", {"codigo": codigo_limpio}, status=404)
        return render(
            request,
            "fincas/ficha_digital_privada.html",
            {"lote": lote_obj, "codigo_qr": acceso["qr"], "motivo": acceso["motivo"]},
            status=403,
        )

    ficha = sanitizar_ficha_por_visibilidad(ficha, acceso["qr"], es_propietario=acceso["es_propietario"])

    # Registrar auditoría de consulta Web / QR (HU-17 / ST7 - SCRUM-172)
    _auditar_consulta_lote(
        lote=lote_obj,
        tipo_evento=BitacoraFichaDigital.TIPO_CONSULTA_WEB,
        request=request,
        completitud_porcentaje=ficha.get("completitud_porcentaje", 0),
        es_consistente=ficha.get("es_consistente", True),
        detalles={"canal": "web", "ruta": request.path},
    )

    return render(
        request,
        "fincas/ficha_digital.html",
        {"ficha": ficha, "codigo_qr": acceso["qr"]},
    )


@limitar_consultas_publicas
def escanear_qr_web_view(request, identificador=None, requiere_sesion_qr: bool = False):
    """
    Vista web de acceso directo y escaneo de código QR hacia la Ficha Digital
    (HU18-ST3 / SCRUM-177, HU18-ST4 / SCRUM-178).
    Ruta: /trazabilidad/qr/<identificador>/ y /fincas/qr/<identificador>/
    Exige sesión iniciada en rutas QR (redirigiendo al login si es anónimo),
    resuelve el lote asociado al QR (sin crear registros nuevos), evalúa el acceso y
    renderiza la ficha, registrando la auditoría de escaneo.
    """
    redir = _redirigir_login_si_qr_sin_sesion(request, requiere_sesion_qr)
    if redir is not None:
        return redir

    if not identificador or not str(identificador).strip():
        return render(
            request,
            "fincas/ficha_digital_error.html",
            {"codigo": "", "error_detalle": "Identificador de código QR no especificado."},
            status=400,
        )

    identificador_limpio = str(identificador).strip()
    try:
        qr_obj, lote_obj = resolver_lote_desde_qr(identificador_limpio, aprovisionar=False)
        ficha = obtener_ficha_consolidada_lote(lote_obj)
    except ValidationError as exc:
        msg = (
            exc.message_dict.get("qr", exc.message_dict.get("lote", ["Código QR no encontrado"]))[0]
            if hasattr(exc, "message_dict")
            else "Código QR no encontrado"
        )
        return render(
            request,
            "fincas/ficha_digital_error.html",
            {"codigo": identificador_limpio, "error_detalle": msg},
            status=404,
        )
    except Exception:
        logger.exception("Error al resolver el código QR %s", identificador_limpio)
        return render(
            request,
            "fincas/ficha_digital_error.html",
            {"codigo": identificador_limpio, "error_detalle": "No se pudo procesar el código QR."},
            status=500,
        )

    # Control de acceso y visibilidad del QR (HU18-ST4 / SCRUM-178)
    acceso = evaluar_acceso_lote(lote_obj, _resolver_productor_id(request), rol=_resolver_rol_codigo(request))
    es_propietario = acceso["es_propietario"]
    if not acceso["permitido"]:
        _auditar_consulta_lote(
            lote=lote_obj,
            tipo_evento=BitacoraFichaDigital.TIPO_CONSULTA_WEB,
            request=request,
            es_consistente=False,
            usuario_identificador="Público / Intento Acceso Privado",
            detalles={
                "canal": "escaneo_qr_bloqueo_privado",
                "identificador_qr": qr_obj.identificador,
                "motivo": acceso["motivo"],
                "ruta": request.path,
            },
        )
        if acceso["status"] == 404:
            return render(
                request,
                "fincas/ficha_digital_error.html",
                {"codigo": identificador_limpio, "error_detalle": acceso["motivo"]},
                status=404,
            )
        return render(
            request,
            "fincas/ficha_digital_privada.html",
            {"lote": lote_obj, "codigo_qr": qr_obj, "motivo": acceso["motivo"]},
            status=403,
        )

    ficha = sanitizar_ficha_por_visibilidad(ficha, qr_obj, es_propietario=es_propietario)

    # Registrar auditoría de escaneo QR Web exitoso (HU-18 / SCRUM-177)
    _auditar_consulta_lote(
        lote=lote_obj,
        tipo_evento=BitacoraFichaDigital.TIPO_CONSULTA_WEB,
        request=request,
        completitud_porcentaje=ficha.get("completitud_porcentaje", 0),
        es_consistente=ficha.get("es_consistente", True),
        usuario_identificador="Propietario / Escaneo QR" if es_propietario else "Público / Escaneo QR",
        detalles={
            "canal": "escaneo_qr",
            "identificador_qr": qr_obj.identificador,
            "nivel_visibilidad": qr_obj.nivel_visibilidad,
            "es_propietario": es_propietario,
            "ruta": request.path,
        },
    )

    return render(
        request,
        "fincas/ficha_digital.html",
        {
            "ficha": ficha,
            "codigo_qr": qr_obj,
            "es_escaneo_qr": True,
            "es_propietario": es_propietario,
        },
    )


@api_view(["GET"])
@permission_classes([AllowAny])
@limitar_consultas_publicas
def api_consultar_ficha_desde_qr_view(request, identificador=None):
    """
    Endpoint REST para consultar la ficha digital consolidada a partir del escaneo de su Código QR
    (HU18-ST3 / SCRUM-177, HU18-ST4 / SCRUM-178).
    GET /fincas/api/qr/<identificador>/
    GET /api/v1/qr/<identificador>/
    GET /fincas/api/qr/<identificador>/ficha/
    """
    if not identificador or not str(identificador).strip():
        return Response(
            {"error": "El identificador del código QR es obligatorio."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    identificador_limpio = str(identificador).strip()
    try:
        qr_obj, lote_obj = resolver_lote_desde_qr(identificador_limpio, aprovisionar=False)
    except ValidationError as exc:
        msg = (
            exc.message_dict.get("qr", exc.message_dict.get("lote", ["Código QR no encontrado"]))[0]
            if hasattr(exc, "message_dict")
            else "Código QR no encontrado"
        )
        return Response({"error": msg}, status=status.HTTP_404_NOT_FOUND)
    except Exception:
        logger.exception("Error al resolver el código QR %s", identificador_limpio)
        return Response(
            {"error": "Error al procesar el código QR."},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    # Control de acceso y visibilidad del QR (HU18-ST4 / SCRUM-178)
    acceso = evaluar_acceso_lote(lote_obj, _resolver_productor_id(request), rol=_resolver_rol_codigo(request))
    es_propietario = acceso["es_propietario"]
    if not acceso["permitido"]:
        _auditar_consulta_lote(
            lote=lote_obj,
            tipo_evento=BitacoraFichaDigital.TIPO_CONSULTA_API,
            request=request,
            es_consistente=False,
            usuario_identificador="Consulta API / Intento Acceso Privado",
            detalles={
                "canal": "api_qr_bloqueo_privado",
                "identificador_qr": qr_obj.identificador,
                "motivo": acceso["motivo"],
                "ruta": request.path,
            },
        )
        if acceso["status"] == 404:
            return Response({"error": acceso["motivo"]}, status=status.HTTP_404_NOT_FOUND)
        return Response(
            {
                "error": acceso["motivo"],
                "codigo": lote_obj.codigo,
                "identificador_qr": qr_obj.identificador,
                "nivel_visibilidad": qr_obj.nivel_visibilidad,
                "acceso_restringido": True,
            },
            status=status.HTTP_403_FORBIDDEN,
        )

    try:
        ficha_data = obtener_ficha_consolidada_lote(lote_obj)
        ficha_data = sanitizar_ficha_por_visibilidad(ficha_data, qr_obj, es_propietario=es_propietario)
    except Exception:
        logger.exception("Error al consolidar la ficha del QR %s", qr_obj.identificador)
        return Response(
            {"error": "Error al consolidar la ficha digital."},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    serializer = FichaDigitalSerializer(data=ficha_data)
    if not serializer.is_valid():
        logger.error("Ficha consolidada inconsistente: %s", serializer.errors)
        return Response(
            {"error": "Inconsistencia interna en los datos de la ficha consolidada."},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )

    # Registrar auditoría de consulta API / QR (HU-17 / SCRUM-172 & HU-18 / SCRUM-177)
    _auditar_consulta_lote(
        lote=lote_obj,
        tipo_evento=BitacoraFichaDigital.TIPO_CONSULTA_API,
        request=request,
        completitud_porcentaje=ficha_data.get("completitud_porcentaje", 0),
        es_consistente=ficha_data.get("es_consistente", True),
        usuario_identificador="Productor Propietario" if es_propietario else "Consulta API / Escaneo QR",
        detalles={
            "canal": "api_qr",
            "identificador_qr": qr_obj.identificador,
            "nivel_visibilidad": qr_obj.nivel_visibilidad,
            "es_propietario": es_propietario,
            "ruta": request.path,
        },
    )

    resultado = serializer.data
    resultado["es_propietario"] = es_propietario
    resultado["codigo_qr"] = {
        "identificador": qr_obj.identificador,
        "nivel_visibilidad": qr_obj.nivel_visibilidad,
        "payload_url": qr_obj.payload_url,
        "activo": qr_obj.activo,
        "imagen_base64": qr_obj.imagen_base64,
    }

    return Response(resultado, status=status.HTTP_200_OK)


@api_view(["POST", "PATCH"])
def api_actualizar_visibilidad_qr_view(request, pk):
    """
    Endpoint REST para modificar el nivel de visibilidad (PUBLICA / PRIVADA) del QR de un lote
    (HU18-ST4 / SCRUM-178).
    POST /fincas/api/lotes/<pk>/qr/visibilidad/
    Body: {"nivel_visibilidad": "PRIVADA" | "PUBLICA"}
    """
    productor_id = _resolver_productor_id(request)
    if not productor_id:
        return Response(
            {"error": "No se pudo identificar al productor autenticado."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    try:
        lote = Lote.objects.select_related("cosecha__finca").get(pk=pk)
    except Lote.DoesNotExist:
        return Response({"error": "El lote indicado no existe."}, status=status.HTTP_404_NOT_FOUND)

    if str(lote.cosecha.finca.productor_id) != str(productor_id):
        return Response(
            {"error": "No tiene permisos para modificar la visibilidad de este lote."},
            status=status.HTTP_403_FORBIDDEN,
        )

    nuevo_nivel = request.data.get("nivel_visibilidad")
    if not nuevo_nivel:
        return Response(
            {"nivel_visibilidad": ["Este campo es obligatorio. Opciones: PUBLICA, PRIVADA."]},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        qr = actualizar_visibilidad_codigo_qr(lote_o_id=lote, nuevo_nivel=nuevo_nivel)
    except ValidationError as exc:
        msg = (
            exc.message_dict.get("nivel_visibilidad", [str(exc)])[0]
            if hasattr(exc, "message_dict")
            else str(exc)
        )
        return Response({"error": msg}, status=status.HTTP_400_BAD_REQUEST)

    return Response(
        {
            "mensaje": f"Nivel de visibilidad actualizado exitosamente a '{qr.nivel_visibilidad}'.",
            "identificador_qr": qr.identificador,
            "nivel_visibilidad": qr.nivel_visibilidad,
            "codigo_lote": lote.codigo,
        },
        status=status.HTTP_200_OK,
    )


def cambiar_visibilidad_qr_web_view(request, pk):
    """
    Vista web para conmutar el nivel de visibilidad (PUBLICA / PRIVADA) del QR de un lote
    (HU18-ST4 / SCRUM-178).
    POST /fincas/lotes/<pk>/qr/visibilidad/
    """
    productor_id = _resolver_productor_id(request)
    if not productor_id:
        messages.error(request, "Debe iniciar sesión para modificar la visibilidad del lote.")
        return redirect("login")

    try:
        lote = Lote.objects.select_related("cosecha__finca").get(pk=pk)
    except Lote.DoesNotExist:
        messages.error(request, "El lote indicado no existe.")
        return redirect("mis_lotes")

    if str(lote.cosecha.finca.productor_id) != str(productor_id):
        messages.error(request, "No tiene permisos para modificar la configuración de este lote.")
        return redirect("mis_lotes")

    if request.method == "POST":
        nuevo_nivel = request.POST.get("nivel_visibilidad")
        if not nuevo_nivel:
            actual = lote.codigo_qr.nivel_visibilidad if lote.tiene_codigo_qr else CodigoQRLote.VISIBILIDAD_PUBLICA
            nuevo_nivel = CodigoQRLote.VISIBILIDAD_PRIVADA if actual == CodigoQRLote.VISIBILIDAD_PUBLICA else CodigoQRLote.VISIBILIDAD_PUBLICA

        try:
            qr = actualizar_visibilidad_codigo_qr(lote_o_id=lote, nuevo_nivel=nuevo_nivel)
            messages.success(
                request,
                f"Visibilidad del Código QR para el lote '{lote.codigo}' actualizada a '{qr.get_nivel_visibilidad_display()}'."
            )
        except ValidationError as exc:
            messages.error(request, str(exc))

    return redirect(request.META.get("HTTP_REFERER") or "mis_lotes")


@limitar_consultas_publicas
def descargar_qr_lote_view(request, pk=None, identificador=None):
    """
    Descarga el archivo de imagen PNG en alta definición del código QR del lote (HU18-ST7 / SCRUM-180).
    GET /fincas/lotes/<pk>/qr/descargar/
    GET /fincas/qr/<identificador>/descargar/
    """
    productor_id = _resolver_productor_id(request)
    lote = None
    qr = None

    if pk is not None:
        lote = get_object_or_404(
            Lote.objects.select_related("cosecha__finca", "codigo_qr"),
            pk=pk,
            activo=True,
        )
        qr = getattr(lote, "codigo_qr", None)
        if not qr:
            # Solo el dueño puede provocar la creación de un QR; un tercero no escribe en la BD.
            if str(lote.cosecha.finca.productor_id) != str(productor_id or ""):
                raise Http404("Código QR no encontrado.")
            qr = sincronizar_o_generar_qr_lote(lote)
    elif identificador is not None:
        try:
            qr, lote = resolver_lote_desde_qr(identificador, aprovisionar=False)
        except ValidationError:
            raise Http404("Código QR no encontrado.")
    else:
        raise Http404("Parámetros insuficientes para resolver el código QR.")

    acceso = evaluar_acceso_lote(lote, productor_id, rol=_resolver_rol_codigo(request))
    if not acceso["permitido"]:
        if acceso["status"] == 404:
            raise Http404("Código QR no encontrado.")
        return HttpResponseForbidden(
            f"Acceso denegado: El código QR de este lote tiene visibilidad privada. {acceso['motivo']}"
        )

    png_bytes, nombre_archivo, qr_obj, lote_obj = obtener_bytes_descarga_qr_lote(lote)
    response = HttpResponse(png_bytes, content_type="image/png")
    response["Content-Disposition"] = f'attachment; filename="{nombre_archivo}"'
    return response


def imprimir_etiqueta_qr_view(request, pk):
    """
    Vista web optimizada para impresión de etiquetas de rotulado físico para sacos de café
    con código QR de trazabilidad y datos agronómicos (HU18-ST7 / SCRUM-180).
    GET /fincas/lotes/<pk>/qr/imprimir/
    """
    productor_id = _resolver_productor_id(request)
    lote = get_object_or_404(
        Lote.objects.select_related(
            "cosecha",
            "cosecha__finca",
            "cosecha__finca__municipio",
            "cosecha__variedad",
            "proceso_beneficio",
            "caracteristicas_calidad",
            "codigo_qr",
        ),
        pk=pk,
        activo=True,
    )
    qr = getattr(lote, "codigo_qr", None)
    if not qr:
        if str(lote.cosecha.finca.productor_id) != str(productor_id or ""):
            raise Http404("Código QR no encontrado.")
        qr = sincronizar_o_generar_qr_lote(lote)

    acceso = evaluar_acceso_lote(lote, productor_id, rol=_resolver_rol_codigo(request))
    es_propietario = acceso["es_propietario"]
    if not acceso["permitido"]:
        if acceso["status"] == 404:
            raise Http404("Código QR no encontrado.")
        return render(
            request,
            "fincas/ficha_digital_privada.html",
            {
                "lote": lote,
                "codigo_qr": qr,
                "motivo": acceso["motivo"],
            },
            status=403,
        )

    return render(
        request,
        "fincas/etiqueta_qr_lote.html",
        {
            "lote": lote,
            "codigo_qr": qr,
            "es_propietario": es_propietario,
        },
    )



def _resolver_usuario_correo(request) -> Optional[str]:
    """Resuelve el correo del usuario autenticado vía sesión o JWT."""
    correo_sesion = request.session.get("correo") or request.session.get("usuario_email")
    if correo_sesion:
        return str(correo_sesion)

    token = getattr(request, "auth", None)
    if token is not None:
        try:
            email_claim = token.get("email")
            if email_claim:
                return str(email_claim)
        except AttributeError:
            pass

    user = getattr(request, "user", None)
    if user and getattr(user, "email", None):
        return user.email
    return None


# ==============================================================================
# ENDPOINTS REST DE PUBLICACIÓN EN CATÁLOGO PÚBLICO (HU-19 / SCRUM-228)
# ==============================================================================

@api_view(["POST"])
def api_publicar_lote_view(request, pk):
    """
    Endpoint REST para publicar un lote en el catálogo público comercial
    (HU19-ST1 / SCRUM-239, HU19-ST2 / SCRUM-240, HU19-ST5 / SCRUM-242).
    POST /fincas/api/lotes/<pk>/publicar/
    Body opcional: {"precio_referencial": <decimal>, "observaciones": <str>}
    """
    productor_id = _resolver_productor_id(request)
    if not productor_id:
        return Response(
            {"error": "No se pudo identificar al productor autenticado."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    serializer = LotePublicarInputSerializer(data=request.data or {})
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    precio_referencial = serializer.validated_data.get("precio_referencial")
    observaciones = serializer.validated_data.get("observaciones", "")
    correo = _resolver_usuario_correo(request)

    try:
        lote = publicar_lote_en_catalogo(
            lote_id=pk,
            productor_id=productor_id,
            precio_referencial=precio_referencial,
            realizado_por_id=productor_id,
            realizado_por_correo=correo,
            observaciones=observaciones,
        )
    except ValidationError as exc:
        msg_dict = exc.message_dict if hasattr(exc, "message_dict") else {}
        if "permiso" in msg_dict:
            return Response({"error": msg_dict["permiso"][0]}, status=status.HTTP_403_FORBIDDEN)
        if "lote" in msg_dict:
            return Response({"error": msg_dict["lote"][0]}, status=status.HTTP_404_NOT_FOUND)
        if "publicacion" in msg_dict:
            lote = Lote.objects.select_related(
                "cosecha",
                "cosecha__finca",
                "cosecha__finca__municipio",
                "cosecha__variedad",
                "proceso_beneficio",
            ).get(pk=pk)
            alerta = construir_alerta_trazabilidad_lote(lote)
            return Response(
                {
                    "error": "El lote no cumple con la información mínima requerida para publicarse.",
                    "detalles": msg_dict["publicacion"],
                    "tipo": "TRAZABILIDAD_INCOMPLETA",
                    "porcentaje": alerta["porcentaje"],
                    "alertas": alerta["alertas"],
                    "puede_publicar": False,
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        detalle = msg_dict if msg_dict else {"error": exc.messages}
        return Response(detalle, status=status.HTTP_400_BAD_REQUEST)

    return Response(
        {
            "mensaje": f"El lote '{lote.codigo}' ha sido publicado exitosamente en el catálogo público.",
            "lote": LoteSerializer(lote).data,
        },
        status=status.HTTP_200_OK,
    )


@api_view(["POST"])
def api_despublicar_lote_view(request, pk):
    """
    Endpoint REST para retirar un lote del catálogo público comercial
    (HU19-ST1 / SCRUM-239, HU19-ST3 / SCRUM-243).
    POST /fincas/api/lotes/<pk>/despublicar/
    Body opcional: {"motivo": <str>}
    """
    productor_id = _resolver_productor_id(request)
    if not productor_id:
        return Response(
            {"error": "No se pudo identificar al productor autenticado."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    serializer = LoteDespublicarInputSerializer(data=request.data or {})
    if not serializer.is_valid():
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    motivo = serializer.validated_data.get("motivo", "")
    correo = _resolver_usuario_correo(request)

    try:
        lote = despublicar_lote_de_catalogo(
            lote_id=pk,
            productor_id=productor_id,
            realizado_por_id=productor_id,
            realizado_por_correo=correo,
            motivo=motivo,
        )
    except ValidationError as exc:
        msg_dict = exc.message_dict if hasattr(exc, "message_dict") else {}
        if "permiso" in msg_dict:
            return Response({"error": msg_dict["permiso"][0]}, status=status.HTTP_403_FORBIDDEN)
        if "lote" in msg_dict:
            return Response({"error": msg_dict["lote"][0]}, status=status.HTTP_404_NOT_FOUND)
        detalle = msg_dict if msg_dict else {"error": exc.messages}
        return Response(detalle, status=status.HTTP_400_BAD_REQUEST)

    return Response(
        {
            "mensaje": f"El lote '{lote.codigo}' ha sido retirado del catálogo público.",
            "lote": LoteSerializer(lote).data,
        },
        status=status.HTTP_200_OK,
    )


@api_view(["GET"])
def api_validar_publicacion_lote_view(request, pk):
    """
    Endpoint REST para consultar la verificación de información mínima
    requerida de un lote previo a su publicación (HU19-ST4 / SCRUM-241).
    GET /fincas/api/lotes/<pk>/validar-publicacion/
    """
    productor_id = _resolver_productor_id(request)
    if not productor_id:
        return Response(
            {"error": "No se pudo identificar al productor autenticado."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    try:
        lote = (
            Lote.objects.select_related(
                "cosecha__finca__municipio",
                "cosecha__variedad",
                "proceso_beneficio",
                "caracteristicas_calidad",
            )
            .get(pk=pk)
        )
    except Lote.DoesNotExist:
        return Response({"error": "El lote indicado no existe."}, status=status.HTTP_404_NOT_FOUND)

    finca = getattr(getattr(lote, "cosecha", None), "finca", None)
    if not finca or str(finca.productor_id) != str(productor_id):
        return Response(
            {"error": "No tiene permisos para consultar este lote."},
            status=status.HTTP_403_FORBIDDEN,
        )

    alerta = construir_alerta_trazabilidad_lote(lote)
    return Response(
        {
            "lote_id": lote.id,
            "codigo": lote.codigo,
            "publicado_en_catalogo": lote.publicado_en_catalogo,
            "puede_publicar": alerta["puede_publicar"],
            "porcentaje": alerta["porcentaje"],
            "tipo": alerta["tipo"],
            "errores": alerta["campos_faltantes"],
            "alertas": alerta["alertas"],
        },
        status=status.HTTP_200_OK,
    )


# ==============================================================================
# VISTAS WEB DE ETAPAS DE BENEFICIO DEL LOTE (HU-14 / SCRUM-18)
# ==============================================================================

def _obtener_lote_del_productor(productor_id, pk):
    """
    Devuelve el lote `pk` solo si pertenece a una finca del productor; si
    es de otro productor responde 404, igual que si no existiera, para no
    revelar lotes ajenos.
    """
    return get_object_or_404(
        Lote.objects.select_related(
            "cosecha",
            "cosecha__finca",
            "cosecha__finca__municipio",
            "cosecha__variedad",
            "proceso_beneficio",
            "estado_lote",
            "codigo_qr",
        ),
        pk=pk,
        cosecha__finca__productor_id=productor_id,
    )


def detalle_lote_view(request, pk):
    """
    Detalle de un lote con su historial de beneficio y visualización de Código QR
    (HU14-ST2 / SCRUM-149, HU18-ST6 / SCRUM-179):
    Todas las etapas registradas, en orden cronológico, y módulo visual del Código QR
    asociado con conmutador de visibilidad e información de trazabilidad.
    """
    productor_id = _resolver_productor_id(request)
    if not productor_id:
        messages.error(
            request,
            "Debe iniciar sesión con su cuenta de productor para consultar el lote."
        )
        return redirect(f"{reverse('login')}?next={request.path}")

    lote = _obtener_lote_del_productor(productor_id, pk)
    qr_obj = getattr(lote, "codigo_qr", None)
    if not qr_obj:
        try:
            qr_obj = sincronizar_o_generar_qr_lote(lote)
        except Exception:
            qr_obj = None

    # El orden cronológico lo define EtapaBeneficio.Meta.ordering; se
    # repite aquí para que el historial no dependa de un cambio en Meta.
    etapas = lote.etapas_beneficio.filter(activo=True).order_by("fecha", "creado_en", "id")
    historial_comercial = obtener_historial_comercial_lote(
        lote=lote,
        productor_id=productor_id,
    )
    alerta_trazabilidad = construir_alerta_trazabilidad_lote(lote)

    return render(
        request,
        "fincas/detalle_lote.html",
        {
            "lote": lote,
            "codigo_qr": qr_obj,
            "etapas": etapas,
            "historial_comercial": historial_comercial["eventos"],
            "alerta_trazabilidad": alerta_trazabilidad,
        },
    )


def registrar_calidad_lote_view(request, pk):
    """Formulario web para crear o editar la calidad de un lote (HU15-ST2)."""
    productor_id = _resolver_productor_id(request)
    if not productor_id and not request.session.get("rol"):
        messages.error(request, "Debe iniciar sesión para registrar la calidad del lote.")
        return redirect(f"{reverse('login')}?next={request.path}")

    lote = get_object_or_404(
        Lote.objects.select_related("cosecha__finca"),
        pk=pk,
    )
    if not _puede_modificar_calidad(request, lote):
        return HttpResponse("No tiene permiso para modificar la calidad de este lote.", status=403)

    calidad = CaracteristicasCalidad.objects.filter(lote=lote).first()
    if request.method == "POST":
        form = CaracteristicasCalidadForm(request.POST, instance=calidad)
        if form.is_valid():
            registro = form.save(commit=False)
            registro.lote = lote
            registro.full_clean()
            registro.save()
            messages.success(request, "La información de calidad del lote fue guardada correctamente.")
            return redirect("lote_calidad", pk=lote.pk)
    else:
        form = CaracteristicasCalidadForm(instance=calidad)

    return render(
        request,
        "fincas/registro_calidad_lote.html",
        {"form": form, "lote": lote, "calidad": calidad},
    )


@permiso_requerido_sesion("trazabilidad.registrar_etapa")
def registrar_etapa_beneficio_view(request, pk):
    """
    Formulario web para registrar una nueva etapa de beneficio sobre un
    lote (HU14-ST1 / SCRUM-148). El lote viene fijado por la URL y se
    muestra en el encabezado del formulario, así el productor siempre
    sabe a qué lote le está registrando la etapa.
    """
    productor_id = _resolver_productor_id(request)
    if not productor_id:
        messages.error(
            request,
            "Debe iniciar sesión con su cuenta de productor para registrar etapas de beneficio."
        )
        return redirect(f"{reverse('login')}?next={request.path}")

    lote = _obtener_lote_del_productor(productor_id, pk)

    if not lote_esta_en_beneficio(lote):
        messages.warning(
            request,
            "Las etapas de beneficio solo se registran cuando el lote está 'En Beneficio'. "
            "Cambie primero el estado del lote."
        )
        return redirect("lote_cambiar_estado", pk=lote.pk)

    if request.method == "POST":
        form = EtapaBeneficioForm(request.POST)
        if form.is_valid():
            try:
                etapa = registrar_etapa_beneficio(
                    lote_o_id=lote,
                    etapa=form.cleaned_data["etapa"],
                    fecha=form.cleaned_data["fecha"],
                    observaciones=form.cleaned_data.get("observaciones", ""),
                    productor_id=productor_id,
                )
            except ValidationError as exc:
                # Igual que en registrar_lote_view: los errores de negocio
                # del servicio se muestran como errores del formulario.
                errores = exc.message_dict if hasattr(exc, "message_dict") else {"__all__": exc.messages}
                for campo, lista_errores in errores.items():
                    destino = campo if campo in form.fields else None
                    for error in lista_errores:
                        form.add_error(destino, error)
                messages.error(
                    request,
                    "Por favor revise los errores señalados en el formulario antes de continuar."
                )
            else:
                messages.success(
                    request,
                    f"Etapa '{etapa.get_etapa_display()}' registrada exitosamente "
                    f"para el lote '{lote.codigo}'."
                )
                return redirect("lote_detalle", pk=lote.pk)
        else:
            messages.error(
                request,
                "Por favor revise los errores señalados en el formulario antes de continuar."
            )
    else:
        form = EtapaBeneficioForm()

    return render(
        request,
        "fincas/registro_etapa_beneficio.html",
        {"form": form, "lote": lote},
    )


@permiso_requerido_sesion("trazabilidad.registrar_etapa")
def cambiar_estado_lote_view(request, pk):
    """
    Cambia el estado general de un lote del productor. Si el nuevo estado es
    'En Beneficio', el formulario pide además la etapa de beneficio exacta
    (despulpado, fermentación, lavado o secado) y su fecha.
    """
    productor_id = _resolver_productor_id(request)
    if not productor_id:
        messages.error(request, "Debe iniciar sesión con su cuenta de productor para cambiar el estado de un lote.")
        return redirect(f"{reverse('login')}?next={request.path}")

    lote = _obtener_lote_del_productor(productor_id, pk)

    if request.method == "POST":
        form = CambiarEstadoLoteForm(request.POST, lote=lote)
        if form.is_valid():
            try:
                lote = cambiar_estado_lote(
                    lote_o_id=lote,
                    estado_lote_id=form.cleaned_data["estado_lote"].pk,
                    etapa_beneficio=form.cleaned_data.get("etapa_beneficio") or None,
                    fecha_etapa=form.cleaned_data.get("fecha_etapa"),
                    observaciones=form.cleaned_data.get("observaciones", ""),
                    productor_id=productor_id,
                    proceso_beneficio_id=(
                        form.cleaned_data["proceso_beneficio"].pk
                        if form.cleaned_data.get("proceso_beneficio") else None
                    ),
                )
            except ValidationError as exc:
                errores = exc.message_dict if hasattr(exc, "message_dict") else {"__all__": exc.messages}
                for campo, lista_errores in errores.items():
                    destino = campo if campo in form.fields else None
                    for error in lista_errores:
                        form.add_error(destino, error)
                messages.error(
                    request,
                    "Por favor revise los errores señalados en el formulario antes de continuar."
                )
            else:
                messages.success(
                    request,
                    f"El lote '{lote.codigo}' ahora está en el estado '{lote.estado_lote.nombre}'."
                )
                return redirect("lote_detalle", pk=lote.pk)
        else:
            messages.error(
                request,
                "Por favor revise los errores señalados en el formulario antes de continuar."
            )
    else:
        form = CambiarEstadoLoteForm(initial={"estado_lote": lote.estado_lote_id}, lote=lote)

    return render(request, "fincas/cambiar_estado_lote.html", {"form": form, "lote": lote})


# ==============================================================================
# VISTAS WEB DE PUBLICACIÓN Y DESPUBLICACIÓN EN CATÁLOGO (HU-19 / SCRUM-228)
# ==============================================================================

@permiso_requerido_sesion("catalogo.publicar_lote")
def publicar_lote_web_view(request, pk):
    """
    Acción web para publicar un lote desde la pantalla 'Mis Lotes'
    (HU19-ST1 / SCRUM-239, HU19-ST5 / SCRUM-242).
    """
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    productor_id = _resolver_productor_id(request)
    if not productor_id:
        messages.error(request, "Debe iniciar sesión para realizar esta acción.")
        return redirect("login")

    precio_raw = request.POST.get("precio_referencial", "").strip()
    observaciones = request.POST.get("observaciones", "").strip()
    precio_referencial = Decimal(precio_raw) if precio_raw else None
    correo = _resolver_usuario_correo(request)

    try:
        lote = publicar_lote_en_catalogo(
            lote_id=pk,
            productor_id=productor_id,
            precio_referencial=precio_referencial,
            realizado_por_id=productor_id,
            realizado_por_correo=correo,
            observaciones=observaciones,
        )
        messages.success(
            request,
            f"¡El lote '{lote.codigo}' ha sido publicado exitosamente en el catálogo público comercial!"
        )
    except ValidationError as exc:
        msg_dict = exc.message_dict if hasattr(exc, "message_dict") else {}
        if "publicacion" in msg_dict:
            detalles_str = " | ".join(msg_dict["publicacion"])
            messages.error(
                request,
                f"No se pudo publicar el lote. Información mínima incompleta: {detalles_str}"
            )
        elif "precio_referencial" in msg_dict:
            messages.error(request, f"Error en precio referencial: {msg_dict['precio_referencial'][0]}")
        elif "permiso" in msg_dict:
            messages.error(request, msg_dict["permiso"][0])
        else:
            messages.error(request, f"No se pudo publicar el lote: {exc}")

    return redirect("mis_lotes")


@permiso_requerido_sesion("catalogo.publicar_lote")
def despublicar_lote_web_view(request, pk):
    """
    Acción web para retirar un lote del catálogo público
    (HU19-ST1 / SCRUM-239, HU19-ST3 / SCRUM-243).
    """
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    productor_id = _resolver_productor_id(request)
    if not productor_id:
        messages.error(request, "Debe iniciar sesión para realizar esta acción.")
        return redirect("login")

    motivo = request.POST.get("motivo", "").strip()
    correo = _resolver_usuario_correo(request)

    try:
        lote = despublicar_lote_de_catalogo(
            lote_id=pk,
            productor_id=productor_id,
            realizado_por_id=productor_id,
            realizado_por_correo=correo,
            motivo=motivo,
        )
        messages.info(
            request,
            f"El lote '{lote.codigo}' ha sido retirado del catálogo público comercial."
        )
    except ValidationError as exc:
        messages.error(request, f"No se pudo retirar el lote del catálogo: {exc}")

    return redirect("mis_lotes")


# ==============================================================================
# API REST DEL CATÁLOGO FILTRABLE (HU-20 / SCRUM-229)
# ==============================================================================

MENSAJE_CATALOGO_SIN_RESULTADOS_FILTRADO = (
    "No hay lotes disponibles que cumplan todos los filtros seleccionados. "
    "Pruebe quitando alguno de los filtros."
)
MENSAJE_CATALOGO_VACIO = "Aún no hay lotes publicados en el catálogo comercial."


@api_view(["GET"])
@authentication_classes([])
@permission_classes([AllowAny])
def api_catalogo_view(request):
    """
    Endpoint REST público del catálogo comercial con filtros combinados
    (SCRUM-250 / HU20-ST3, SCRUM-249 / HU20-ST5, SCRUM-253 / HU20-ST8).

    GET /fincas/api/catalogo/?municipio=<id>&variedad=<id>&proceso=<id>&puntaje_min=<0-100>&q=<texto>

    - Todos los parámetros son opcionales y se combinan con AND.
    - Solo devuelve lotes disponibles (publicados, activos, con cantidad > 0).
    - 400 si algún parámetro es inválido (ej. municipio=abc, puntaje_min=150):
      un cliente de API debe enterarse de que su filtro no se aplicó, en vez
      de recibir silenciosamente el catálogo completo.
    - Sin autenticación: es la vitrina pública para compradores, y un token
      vencido en la cabecera no debe impedir consultarla.
    """
    filtros, errores = normalizar_filtros_catalogo(request.query_params)
    if errores:
        return Response(
            {"error": "Parámetros de filtro inválidos.", "detalles": errores},
            status=status.HTTP_400_BAD_REQUEST,
        )

    lotes = filtrar_catalogo_lotes(**filtros)
    datos = CatalogoLoteSerializer(lotes, many=True).data

    respuesta = {
        "total": len(datos),
        "filtros_aplicados": {
            campo: str(valor) if isinstance(valor, Decimal) else valor
            for campo, valor in filtros.items()
        },
        "resultados": datos,
    }
    if not datos:
        respuesta["mensaje"] = (
            MENSAJE_CATALOGO_SIN_RESULTADOS_FILTRADO if filtros else MENSAJE_CATALOGO_VACIO
        )
    return Response(respuesta, status=status.HTTP_200_OK)


# ==============================================================================
# MANIFESTACIÓN DE INTERÉS SOBRE UN LOTE (HU-22 / SCRUM-231 / SCRUM-264)
# ==============================================================================


def manifestar_interes_lote_web_view(request, pk):
    """
    Controlador web para que un comprador manifieste interés formal sobre un lote
    específico publicado en el catálogo o desde su ficha de detalle (HU22-ST5 / SCRUM-264).

    HU22 (seguimiento): valida el permiso RBAC real (manifestaciones_interes.crear)
    -- antes solo exigia comprador_id resuelto, asi que cualquier usuario
    autenticado (incluido un productor) podia manifestar interes. Se valida
    aqui dentro (en vez de con el decorador generico @permiso_requerido_sesion,
    que siempre redirige) porque esta vista tambien debe responder 401/403 en
    JSON a peticiones AJAX, no solo redirigir como el resto de vistas web.

    Soporta peticiones POST estándar de formularios HTML y peticiones asíncronas
    AJAX / Fetch devolviendo JSON con formato estandarizado.
    """
    if request.method != "POST":
        return HttpResponseNotAllowed(["POST"])

    es_ajax = (
        request.headers.get("x-requested-with") == "XMLHttpRequest"
        or "application/json" in request.headers.get("accept", "").lower()
        or request.content_type == "application/json"
    )

    comprador_id = _resolver_productor_id(request)
    if not comprador_id:
        if es_ajax:
            return JsonResponse(
                {"ok": False, "error": "Debe iniciar sesión para manifestar interés en este lote."},
                status=401,
            )
        messages.error(request, "Debe iniciar sesión como comprador para manifestar interés en este lote.")
        next_url = request.POST.get("next") or request.META.get("HTTP_REFERER") or reverse("catalogo")
        return redirect(f"{reverse('login')}?next={next_url}")

    rol_actual = request.session.get("rol", "")
    if not usuarios_permissions.usuario_tiene_permiso(rol_actual, "manifestaciones_interes.crear"):
        if es_ajax:
            return JsonResponse(
                {"ok": False, "error": "Su cuenta no tiene permiso para manifestar interés en lotes."},
                status=403,
            )
        messages.error(request, "Su cuenta no tiene permiso para manifestar interés en lotes.")
        return redirect("home")

    comprador_correo = _resolver_usuario_correo(request)

    # Extraer parámetros según el tipo de contenido
    if request.content_type == "application/json" and request.body:
        import json
        try:
            payload = json.loads(request.body.decode("utf-8"))
        except Exception:
            payload = {}
        cantidad_kg = payload.get("cantidad_kg")
        mensaje = payload.get("mensaje", "")
        telefono_contacto = payload.get("telefono_contacto", "")
    else:
        cantidad_kg = request.POST.get("cantidad_kg", "").strip() or None
        mensaje = request.POST.get("mensaje", "").strip()
        telefono_contacto = request.POST.get("telefono_contacto", "").strip()

    next_redirect = request.POST.get("next") or request.META.get("HTTP_REFERER") or "catalogo"

    try:
        resultado = registrar_manifestacion_interes(
            lote_id=pk,
            comprador_id=comprador_id,
            comprador_correo=comprador_correo,
            cantidad_kg=cantidad_kg,
            mensaje=mensaje,
            telefono_contacto=telefono_contacto,
        )

        mensaje_exito = (
            f"¡Tu manifestación de interés por el lote '{resultado['lote_codigo']}' "
            f"ha sido registrada y notificada al productor exitosamente!"
        )

        if es_ajax:
            return JsonResponse(
                {
                    "ok": True,
                    "mensaje": mensaje_exito,
                    "data": resultado,
                },
                status=201,
            )

        messages.success(request, mensaje_exito)
        return redirect(next_redirect)

    except ValidationError as exc:
        detalles_error = (
            "; ".join(
                [f"{', '.join(v) if isinstance(v, list) else v}" for v in exc.message_dict.values()]
            )
            if hasattr(exc, "message_dict")
            else str(exc)
        )
        if es_ajax:
            return JsonResponse(
                {
                    "ok": False,
                    "error": detalles_error,
                },
                status=400,
            )

        messages.error(request, f"No se pudo registrar la manifestación de interés: {detalles_error}")
        return redirect(next_redirect)


@api_view(["POST"])
@authentication_classes([JWTAuthentication, SessionAuthentication])
@permission_classes([AllowAny])
def api_manifestar_interes_lote_view(request, pk):
    """
    Endpoint REST para registrar la manifestación de interés sobre un lote comercial
    (HU22-ST5 / SCRUM-264).
    POST /fincas/api/lotes/<pk>/interes/
    Body JSON: {"cantidad_kg": <decimal opcional>, "mensaje": <str opcional>, "telefono_contacto": <str opcional>}
    """
    comprador_id = _resolver_productor_id(request)
    if not comprador_id:
        return Response(
            {"error": "Debe autenticarse como comprador para registrar interés en el lote."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    serializer = ManifestacionInteresInputSerializer(data=request.data or {})
    if not serializer.is_valid():
        return Response(
            {"error": "Datos de entrada inválidos.", "detalles": serializer.errors},
            status=status.HTTP_400_BAD_REQUEST,
        )

    cantidad_kg = serializer.validated_data.get("cantidad_kg")
    mensaje = serializer.validated_data.get("mensaje", "")
    telefono_contacto = serializer.validated_data.get("telefono_contacto", "")
    comprador_correo = _resolver_usuario_correo(request)

    try:
        resultado = registrar_manifestacion_interes(
            lote_id=pk,
            comprador_id=comprador_id,
            comprador_correo=comprador_correo,
            cantidad_kg=cantidad_kg,
            mensaje=mensaje,
            telefono_contacto=telefono_contacto,
        )
        return Response(
            {
                "mensaje": (
                    f"Manifestación de interés registrada exitosamente para el lote '{resultado['lote_codigo']}'."
                ),
                "manifestacion": resultado,
            },
            status=status.HTTP_201_CREATED,
        )
    except ValidationError as exc:
        detalles = exc.message_dict if hasattr(exc, "message_dict") else {"error": str(exc)}
        return Response(
            {"error": "No fue posible registrar la manifestación de interés.", "detalles": detalles},
            status=status.HTTP_400_BAD_REQUEST,
        )


# =============================================================================
# Vistas del Motor de Búsqueda Global Unificada (HU-29 / SCRUM-238)
# Subtareas:
# - SCRUM-291 (HU29-ST1): Diseñar la experiencia de búsqueda global en el navbar.
# - SCRUM-293 (HU29-ST4): Implementar el endpoint de búsqueda unificada.
# =============================================================================

def busqueda_global_view(request):
    """
    Vista web para la consulta y exploración unificada de entidades en Café Pérgamo.
    Permite filtrar por tipo ('todas', 'lotes', 'productores', 'compradores', 'operaciones')
    y renderiza los resultados respetando el rol de sesión del usuario.
    """
    termino = request.GET.get("q", "")
    tipo_filtro = request.GET.get("tipo", "todas")

    usuario_id = _resolver_productor_id(request)
    rol_codigo = request.session.get("rol", "")
    if not rol_codigo and getattr(request, "user", None) and request.user.is_authenticated:
        if request.user.is_superuser or request.user.is_staff:
            rol_codigo = "ADMINISTRADOR"

    contexto = ejecutar_busqueda_global(
        termino=termino,
        tipo_entidad=tipo_filtro,
        usuario_o_id=usuario_id or getattr(request, "user", None),
        rol_codigo=rol_codigo,
    )
    contexto["q"] = termino
    contexto["tipo_activo"] = contexto.get("tipo_filtro", tipo_filtro)

    return render(request, "busqueda/resultados.html", contexto)


@api_view(["GET"])
@authentication_classes([SessionAuthentication, JWTAuthentication])
@permission_classes([AllowAny])
def api_busqueda_global_view(request):
    """
    Endpoint REST unificado para búsqueda global de entidades (HU29-ST4 / SCRUM-293).
    Acepta parámetros GET:
    - q: término de búsqueda (mínimo 2 caracteres para coincidencia)
    - tipo: 'todas', 'lotes', 'productores', 'compradores', 'operaciones' (default: 'todas')
    - limite: cantidad máxima de registros por entidad (default 25, máx 100)
    """
    termino = request.query_params.get("q", "")
    tipo_filtro = request.query_params.get("tipo", "todas")
    try:
        limite = int(request.query_params.get("limite", 25))
        limite = max(1, min(limite, 100))
    except (TypeError, ValueError):
        limite = 25

    usuario_id = _resolver_productor_id(request)
    token = getattr(request, "auth", None)
    rol_codigo = ""
    if token is not None:
        try:
            rol_codigo = (token.get("role_code", "") or "").upper()
        except AttributeError:
            rol_codigo = ""
    if not rol_codigo:
        rol_codigo = (request.session.get("rol", "") or "").upper()
    if not rol_codigo and getattr(request, "user", None) and request.user.is_authenticated:
        if request.user.is_superuser or request.user.is_staff:
            rol_codigo = "ADMINISTRADOR"

    resultado = ejecutar_busqueda_global(
        termino=termino,
        tipo_entidad=tipo_filtro,
        usuario_o_id=usuario_id or getattr(request, "user", None),
        rol_codigo=rol_codigo,
        limite_por_entidad=limite,
    )
    return Response(resultado, status=status.HTTP_200_OK)


# ==============================================================================
# ENDPOINT REST: REGISTRO Y CONSULTA DE VENTA DE LOTE (HU-24 / SCRUM-276)
# ==============================================================================

@api_view(["POST"])
@authentication_classes([JWTAuthentication, SessionAuthentication])
@permission_classes([AllowAny])
def api_registrar_venta_view(request):
    """
    Endpoint REST para registrar el cierre de venta formal a partir de una negociación
    (HU24-ST3 / SCRUM-276 / SCRUM-233).
    POST /api/v1/ventas/ o /fincas/api/v1/ventas/
    Body JSON:
    {
        "negociacion_id": <int>,
        "cantidad_kg": <decimal opcional>,
        "precio_unitario_kg": <decimal opcional>,
        "observaciones": <str opcional>
    }
    """
    # 1. Resolver actor autenticado
    productor_id = _resolver_productor_id(request)
    if not productor_id:
        return Response(
            {"error": "Debe autenticarse con una cuenta autorizada para registrar ventas."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    # 2. Control de Acceso RBAC: verificar permiso 'ventas.registrar'
    rol_actual = request.session.get("rol", "")
    if not rol_actual and getattr(request, "auth", None):
        try:
            rol_actual = request.auth.get("rol") or request.auth.get("role") or ""
        except AttributeError:
            rol_actual = ""

    if rol_actual and not usuarios_permissions.usuario_tiene_permiso(rol_actual, "ventas.registrar"):
        return Response(
            {"error": "Su cuenta no cuenta con permisos suficientes (ventas.registrar) para realizar esta operación."},
            status=status.HTTP_403_FORBIDDEN,
        )

    # 3. Validar payload de entrada con serializador DTO
    serializer = VentaLoteInputSerializer(data=request.data or {})
    if not serializer.is_valid():
        return Response(
            {"error": "Datos de entrada inválidos.", "detalles": serializer.errors},
            status=status.HTTP_400_BAD_REQUEST,
        )

    negociacion_id = serializer.validated_data["negociacion_id"]
    cantidad_kg = serializer.validated_data.get("cantidad_kg")
    precio_unitario_kg = serializer.validated_data.get("precio_unitario_kg")
    observaciones = serializer.validated_data.get("observaciones", "")
    usuario_correo = _resolver_usuario_correo(request) or ""

    # 4. Invocar servicio transaccional de dominio
    try:
        venta = registrar_venta_lote(
            negociacion_id=negociacion_id,
            usuario_actual_id=productor_id,
            usuario_actual_correo=usuario_correo,
            cantidad_kg=cantidad_kg,
            precio_unitario_kg=precio_unitario_kg,
            observaciones=observaciones,
        )
        return Response(
            {
                "mensaje": f"Venta registrada exitosamente con comprobante '{venta.codigo_comprobante}'.",
                "venta": VentaLoteSerializer(venta).data,
            },
            status=status.HTTP_201_CREATED,
        )
    except ValidationError as exc:
        detalles = exc.message_dict if hasattr(exc, "message_dict") else {"error": str(exc)}
        # Si la negociación no existe, retornar 404
        if "negociacion" in detalles and any("no existe" in str(msg).lower() for msg in (detalles["negociacion"] if isinstance(detalles["negociacion"], list) else [detalles["negociacion"]])):
            return Response(
                {"error": "Negociación no encontrada.", "detalles": detalles},
                status=status.HTTP_404_NOT_FOUND,
            )
        # Si no tiene permiso de pertenencia sobre el lote
        if "permiso" in detalles:
            return Response(
                {"error": "Acceso denegado.", "detalles": detalles},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(
            {"error": "No se pudo registrar la venta debido a reglas de negocio no satisfechas.", "detalles": detalles},
            status=status.HTTP_400_BAD_REQUEST,
        )


@api_view(["GET"])
@authentication_classes([JWTAuthentication, SessionAuthentication])
@permission_classes([AllowAny])
def api_detalle_venta_view(request, codigo_comprobante):
    """
    Endpoint REST para consultar el detalle de una venta formal por su código de comprobante.
    GET /api/v1/ventas/<codigo_comprobante>/ o /fincas/api/v1/ventas/<codigo_comprobante>/
    """
    usuario_id = _resolver_productor_id(request)
    user_autenticado = bool(usuario_id or (request.user and request.user.is_authenticated))
    if not user_autenticado:
        return Response(
            {"error": "Debe autenticarse para consultar el comprobante de venta."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    try:
        venta = obtener_venta_lote(codigo_comprobante=codigo_comprobante)
    except ValidationError:
        return Response(
            {"error": "Comprobante de venta no encontrado."},
            status=status.HTTP_404_NOT_FOUND,
        )

    rol_actual = _resolver_rol_usuario_request(request)
    es_gestor = rol_actual in ("ADMINISTRADOR", "ASOCIACION")
    es_productor_dueno = usuario_id is not None and str(venta.lote.cosecha.finca.productor_id) == str(usuario_id)
    es_comprador = usuario_id is not None and str(venta.comprador_id) == str(usuario_id)
    if not (es_gestor or es_productor_dueno or es_comprador):
        return Response(
            {"error": "No tiene autorización para consultar este comprobante de venta."},
            status=status.HTTP_403_FORBIDDEN,
        )

    return Response(VentaLoteSerializer(venta).data, status=status.HTTP_200_OK)


# ==============================================================================
# ENDPOINTS REST: DASHBOARD Y ANALÍTICA DE INDICADORES (HU-26 / SCRUM-287)
# ==============================================================================

def _resolver_rol_usuario_request(request) -> str:
    """
    Resuelve el código de rol del usuario autenticado a partir de sesión web,
    claims del token JWT o perfil de usuario Django.
    """
    rol = request.session.get("rol", "")
    if rol:
        return str(rol).upper()

    token = getattr(request, "auth", None)
    if token is not None:
        try:
            rol = token.get("rol") or token.get("role") or ""
            if rol:
                return str(rol).upper()
        except AttributeError:
            pass

    user = getattr(request, "user", None)
    if user and getattr(user, "is_authenticated", False):
        if getattr(user, "is_superuser", False) or getattr(user, "is_staff", False):
            return "ADMINISTRADOR"
        rol_obj = getattr(user, "rol", None)
        if rol_obj:
            if hasattr(rol_obj, "codigo"):
                return str(rol_obj.codigo).upper()
            return str(rol_obj).upper()

    return ""


# El dashboard analítico es solo para la asociación y el administrador. El productor y el comprador
# no lo ven aunque la tabla de permisos (Supabase) todavía se lo conceda: el rol se exige aquí también.
_ROLES_CON_DASHBOARD = ("ADMINISTRADOR", "SUPERADMIN", "ASOCIACION")


def _verificar_permiso_dashboard(rol_actual: str) -> bool:
    """
    Autoriza el acceso al dashboard: solo ADMINISTRADOR y ASOCIACION, y esta última además debe tener
    el permiso 'indicadores.ver_dashboard'. Cualquier otro rol (productor, comprador, operario,
    consulta pública) queda fuera sin importar lo que diga la tabla de permisos.
    """
    if not rol_actual or rol_actual not in _ROLES_CON_DASHBOARD:
        return False
    if rol_actual in ("ADMINISTRADOR", "SUPERADMIN"):
        return True
    try:
        return bool(usuarios_permissions.usuario_tiene_permiso(rol_actual, "indicadores.ver_dashboard"))
    except Exception:
        # Fallback para SQLite / entornos donde la tabla Supabase rol_permisos no esté migrada
        return True


@api_view(["GET"])
@authentication_classes([JWTAuthentication, SessionAuthentication])
@permission_classes([AllowAny])
def api_dashboard_indicadores_view(request):
    """
    Endpoint REST para consultar los indicadores analíticos consolidados de trazabilidad
    y comercialización del Dashboard de Café Pérgamo (HU-26 / SCRUM-287 / SCRUM-235).
    GET /api/v1/indicadores/dashboard/
    Parámetros de consulta (Query Params opcionales):
      - municipio_id: ID de municipio
      - variedad_id: ID de variedad de café
      - productor_id: ID del productor (solo para Asociación/Admin)
      - finca_id: ID de finca
      - estado_comercial: Estado comercial del lote
      - fecha_inicio: Fecha ISO (YYYY-MM-DD)
      - fecha_fin: Fecha ISO (YYYY-MM-DD)
    """
    productor_id = _resolver_productor_id(request)
    user_autenticado = bool(productor_id or (request.user and request.user.is_authenticated))
    if not user_autenticado:
        return Response(
            {"error": "Debe autenticarse con una cuenta autorizada para consultar los indicadores."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    rol_actual = _resolver_rol_usuario_request(request)
    if request.user and (getattr(request.user, "is_superuser", False) or getattr(request.user, "is_staff", False)):
        rol_actual = "ADMINISTRADOR"

    if not _verificar_permiso_dashboard(rol_actual):
        return Response(
            {"error": "Su cuenta no cuenta con permisos suficientes (indicadores.ver_dashboard) para visualizar el dashboard."},
            status=status.HTTP_403_FORBIDDEN,
        )

    filtros = {
        "municipio_id": request.query_params.get("municipio_id"),
        "variedad_id": request.query_params.get("variedad_id"),
        "productor_id": request.query_params.get("productor_id"),
        "finca_id": request.query_params.get("finca_id"),
        "estado_comercial": request.query_params.get("estado_comercial"),
        "fecha_inicio": request.query_params.get("fecha_inicio"),
        "fecha_fin": request.query_params.get("fecha_fin"),
    }
    filtros = {k: v for k, v in filtros.items() if v not in (None, "", "null", "undefined")}

    data = obtener_metricas_dashboard(
        usuario=productor_id or request.user,
        rol_override=rol_actual,
        filtros=filtros,
    )
    return Response(data, status=status.HTTP_200_OK)


@api_view(["GET"])
@authentication_classes([JWTAuthentication, SessionAuthentication])
@permission_classes([AllowAny])
def api_opciones_filtro_dashboard_view(request):
    """
    Endpoint REST para obtener los conjuntos de opciones válidos para los filtros del dashboard.
    GET /api/v1/indicadores/opciones-filtro/
    """
    productor_id = _resolver_productor_id(request)
    user_autenticado = bool(productor_id or (request.user and request.user.is_authenticated))
    if not user_autenticado:
        return Response(
            {"error": "Debe autenticarse para consultar las opciones de filtro del dashboard."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    rol_actual = _resolver_rol_usuario_request(request)
    if request.user and (getattr(request.user, "is_superuser", False) or getattr(request.user, "is_staff", False)):
        rol_actual = "ADMINISTRADOR"

    if not _verificar_permiso_dashboard(rol_actual):
        return Response(
            {"error": "Su cuenta no cuenta con permisos suficientes para consultar opciones de filtro."},
            status=status.HTTP_403_FORBIDDEN,
        )

    opciones = obtener_opciones_filtro_dashboard(
        usuario=productor_id or request.user,
        rol_override=rol_actual,
    )
    return Response(opciones, status=status.HTTP_200_OK)


def dashboard_indicadores_web_view(request):
    """
    Vista web interactiva del Dashboard de Indicadores de Trazabilidad y Comercialización
    (HU-26 / SCRUM-285 / SCRUM-235).
    Renderiza la interfaz con tarjetas KPI, gráficos dinámicos (Chart.js), tablas de desglose
    y controles de filtrado interactivo multicriterio.
    """
    if not request.user.is_authenticated:
        messages.error(request, "Debe iniciar sesión para acceder al dashboard de indicadores.")
        return redirect(f"{reverse('login')}?next={request.path}")

    rol_actual = _resolver_rol_usuario_request(request)
    if request.user.is_superuser or getattr(request.user, "is_staff", False):
        rol_actual = "ADMINISTRADOR"

    if not _verificar_permiso_dashboard(rol_actual):
        messages.error(request, "No tiene permisos para acceder al dashboard de indicadores.")
        return HttpResponseForbidden("No tiene permisos para acceder al dashboard de indicadores.")

    productor_id = _resolver_productor_id(request)
    usuario_analitico = productor_id or request.user

    filtros = {
        "municipio_id": request.GET.get("municipio_id"),
        "variedad_id": request.GET.get("variedad_id"),
        "productor_id": request.GET.get("productor_id"),
        "finca_id": request.GET.get("finca_id"),
        "estado_comercial": request.GET.get("estado_comercial"),
        "fecha_inicio": request.GET.get("fecha_inicio"),
        "fecha_fin": request.GET.get("fecha_fin"),
    }
    filtros = {k: v for k, v in filtros.items() if v not in (None, "", "null", "undefined")}

    metricas = obtener_metricas_dashboard(
        usuario=usuario_analitico,
        rol_override=rol_actual,
        filtros=filtros,
    )
    opciones_filtro = obtener_opciones_filtro_dashboard(
        usuario=usuario_analitico,
        rol_override=rol_actual,
    )

    context = {
        "metricas": metricas,
        "opciones_filtro": opciones_filtro,
        "rol_actual": rol_actual,
        "filtros_actuales": filtros,
        "metricas_json": json.dumps(metricas, default=str),
    }
    return render(request, "fincas/dashboard_indicadores.html", context)


def _resolver_rol_codigo(request) -> str:
    """Código del rol de quien hace la petición: claim 'role_code' del JWT o rol de la sesión web."""
    token = getattr(request, "auth", None)
    if token is not None:
        try:
            role_code = token.get("role_code", "") or ""
            if role_code:
                return str(role_code)
        except AttributeError:
            pass
    return str(request.session.get("rol", "") or "")


@api_view(["POST"])
@authentication_classes([JWTAuthentication, SessionAuthentication])
@permission_classes([AllowAny])
def api_registrar_avance_negociacion_view(request, pk):
    """
    Endpoint REST para registrar un avance en la negociación de un lote
    (HU23-ST5 / SCRUM-272). El `pk` es el de la manifestación de interés
    de la que nace la negociación.

    POST /fincas/api/manifestaciones-interes/<pk>/avances/
    Body JSON: {"estado": "ABIERTA|ACEPTADA|RECHAZADA" (opcional, por defecto ABIERTA),
                "cantidad_kg": <decimal>, "precio_por_kg": <decimal>,
                "presupuesto": <decimal opcional>, "fecha_estimada_cierre": "AAAA-MM-DD" (opcional),
                "observaciones": <str opcional>}

    Respuestas: 201 creado; 400 datos o reglas de negocio inválidos; 401 sin
    autenticar; 403 sin permiso o ajeno al lote; 404 manifestación inexistente.
    """
    productor_id = _resolver_productor_id(request)
    if not productor_id:
        return Response(
            {"error": "Debe autenticarse como productor para registrar avances de negociación."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    if not usuarios_permissions.usuario_tiene_permiso(_resolver_rol_codigo(request), "negociaciones.registrar_avance"):
        return Response(
            {"error": "No tiene permiso para registrar avances de negociación."},
            status=status.HTTP_403_FORBIDDEN,
        )

    serializer = AvanceNegociacionInputSerializer(data=request.data or {})
    if not serializer.is_valid():
        return Response(
            {"error": "Datos de entrada inválidos.", "detalles": serializer.errors},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        resultado = registrar_avance_negociacion(
            manifestacion_id=pk,
            productor_id=productor_id,
            **serializer.validated_data,
        )
    except ValidationError as exc:
        detalles = exc.message_dict if hasattr(exc, "message_dict") else {"error": str(exc)}
        if "permiso" in detalles:
            codigo = status.HTTP_403_FORBIDDEN
        elif "manifestacion" in detalles:
            codigo = status.HTTP_404_NOT_FOUND
        else:
            codigo = status.HTTP_400_BAD_REQUEST
        return Response(
            {"error": "No fue posible registrar el avance de la negociación.", "detalles": detalles},
            status=codigo,
        )

    return Response(
        {
            "mensaje": f"Avance de negociación registrado para el lote '{resultado['lote_codigo']}'.",
            "avance": resultado,
        },
        status=status.HTTP_201_CREATED,
    )


@permiso_requerido_sesion("negociaciones.registrar_avance")
def negociacion_manifestacion_view(request, pk):
    """
    Pantalla web de la negociación de una manifestación de interés
    (HU-23 / SCRUM-232): historial de avances del productor (HU23-ST3 /
    SCRUM-270) y formulario para registrar uno nuevo (HU23-ST2 / SCRUM-269).

    Solo el productor dueño del lote puede verla; el registro lo hace
    `services.registrar_avance_negociacion` (HU23-ST4/ST5), el mismo que
    usa la API, así que las reglas de negocio son idénticas.
    """
    productor_id = _resolver_productor_id(request)
    if not productor_id:
        messages.error(request, "Debe iniciar sesión con su cuenta de productor para gestionar negociaciones.")
        return redirect(f"{reverse('login')}?next={request.path}")

    try:
        contexto = obtener_negociacion_manifestacion(manifestacion_id=pk, productor_id=productor_id)
    except ValidationError as exc:
        errores = exc.message_dict if hasattr(exc, "message_dict") else {}
        mensaje = next(iter(errores.values()))[0] if errores else "No se pudo cargar la negociación."
        messages.error(request, mensaje)
        return redirect("mis_manifestaciones_interes")

    if request.method == "POST":
        form = AvanceNegociacionForm(request.POST)
        if form.is_valid():
            try:
                resultado = registrar_avance_negociacion(
                    manifestacion_id=pk, productor_id=productor_id, **form.cleaned_data
                )
            except ValidationError as exc:
                errores = exc.message_dict if hasattr(exc, "message_dict") else {"__all__": exc.messages}
                for campo, lista_errores in errores.items():
                    destino = campo if campo in form.fields else None
                    for error in lista_errores:
                        form.add_error(destino, error)
            else:
                messages.success(
                    request,
                    f"Avance registrado: la negociación del lote '{resultado['lote_codigo']}' quedó "
                    f"{resultado['estado_display'].lower()}.",
                )
                return redirect("manifestacion_interes_negociacion", pk=pk)
        contexto = obtener_negociacion_manifestacion(manifestacion_id=pk, productor_id=productor_id)
    else:
        ultimo = contexto["ultimo_avance"]
        manifestacion = contexto["manifestacion"]
        lote = contexto["lote"]
        form = AvanceNegociacionForm(initial={
            "cantidad_kg": (ultimo.cantidad_kg if ultimo else manifestacion.cantidad_kg),
            "precio_por_kg": (ultimo.precio_por_kg if ultimo else lote.precio_referencial),
            "presupuesto": ultimo.presupuesto if ultimo else None,
        })

    return render(request, "fincas/negociacion_manifestacion.html", {**contexto, "form": form})


# ==============================================================================
# Vistas de Exportación de Reportes en Excel y PDF (HU-27 / SCRUM-236)
# Subtareas:
# - SCRUM-304 (HU27-ST1): Diseñar la experiencia de exportación de reportes.
# - SCRUM-305 (HU27-ST2): Definir el formato y estructura del reporte exportado.
# ==============================================================================

@permiso_requerido_sesion("reportes.generar")
def exportar_lotes_excel_view(request):
    """
    Exporta el reporte de lotes en formato Excel (.xlsx), respetando permisos
    multi-tenant y filtros activos en pantalla (SCRUM-304, SCRUM-305, SCRUM-306, SCRUM-307).
    """
    usuario_id = _resolver_productor_id(request)
    rol_codigo = request.session.get("rol", "")
    filtros = request.GET.dict()

    datos = obtener_datos_reporte_lotes(
        usuario=usuario_id or request.user,
        rol_codigo=rol_codigo,
        filtros=filtros,
    )
    contenido = generar_reporte_lotes_excel(datos)

    logger.info(
        "Exportación exitosa: tipo=lotes, formato=excel, usuario=%s, rol=%s, registros=%d",
        usuario_id or getattr(request.user, "username", "anonimo"),
        rol_codigo or "N/A",
        datos["totales"]["total_lotes"],
    )

    timestamp = timezone.localtime().strftime("%Y%m%d_%H%M")
    filename = f"reporte_lotes_pergamo_{timestamp}.xlsx"

    response = HttpResponse(
        contenido,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@permiso_requerido_sesion("reportes.generar")
def exportar_lotes_pdf_view(request):
    """
    Exporta el reporte de lotes en formato PDF imprimible (.pdf), respetando permisos
    multi-tenant y filtros activos en pantalla (SCRUM-304, SCRUM-305, SCRUM-306, SCRUM-308).
    """
    usuario_id = _resolver_productor_id(request)
    rol_codigo = request.session.get("rol", "")
    filtros = request.GET.dict()

    datos = obtener_datos_reporte_lotes(
        usuario=usuario_id or request.user,
        rol_codigo=rol_codigo,
        filtros=filtros,
    )
    contenido = generar_reporte_lotes_pdf(datos)

    logger.info(
        "Exportación exitosa: tipo=lotes, formato=pdf, usuario=%s, rol=%s, registros=%d",
        usuario_id or getattr(request.user, "username", "anonimo"),
        rol_codigo or "N/A",
        datos["totales"]["total_lotes"],
    )

    timestamp = timezone.localtime().strftime("%Y%m%d_%H%M")
    filename = f"reporte_lotes_pergamo_{timestamp}.pdf"

    response = HttpResponse(contenido, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    return response


@permiso_requerido_sesion("reportes.generar")
def exportar_catalogo_excel_view(request):
    """
    Exporta los lotes publicados disponibles del catálogo en Excel (.xlsx) con filtros activos.
    """
    usuario_id = _resolver_productor_id(request)
    rol_codigo = request.session.get("rol", "")
    filtros = request.GET.dict()
    filtros["publicado"] = True

    datos = obtener_datos_reporte_lotes(
        usuario=usuario_id or request.user,
        rol_codigo=rol_codigo,
        filtros=filtros,
    )
    datos["metadata"]["subtitulo"] = "Catálogo Comercial de Cafés Especiales — Lotes Disponibles"
    contenido = generar_reporte_lotes_excel(datos)

    logger.info(
        "Exportación exitosa: tipo=catalogo, formato=excel, usuario=%s, rol=%s, registros=%d",
        usuario_id or getattr(request.user, "username", "anonimo"),
        rol_codigo or "N/A",
        datos["totales"]["total_lotes"],
    )

    timestamp = timezone.localtime().strftime("%Y%m%d_%H%M")
    filename = f"catalogo_lotes_pergamo_{timestamp}.xlsx"

    response = HttpResponse(
        contenido,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@permiso_requerido_sesion("reportes.generar")
def exportar_catalogo_pdf_view(request):
    """
    Exporta los lotes publicados disponibles del catálogo en PDF (.pdf) con filtros activos.
    """
    usuario_id = _resolver_productor_id(request)
    rol_codigo = request.session.get("rol", "")
    filtros = request.GET.dict()
    filtros["publicado"] = True

    datos = obtener_datos_reporte_lotes(
        usuario=usuario_id or request.user,
        rol_codigo=rol_codigo,
        filtros=filtros,
    )
    datos["metadata"]["subtitulo"] = "Catálogo Comercial de Cafés Especiales — Lotes Disponibles"
    contenido = generar_reporte_lotes_pdf(datos)

    logger.info(
        "Exportación exitosa: tipo=catalogo, formato=pdf, usuario=%s, rol=%s, registros=%d",
        usuario_id or getattr(request.user, "username", "anonimo"),
        rol_codigo or "N/A",
        datos["totales"]["total_lotes"],
    )

    timestamp = timezone.localtime().strftime("%Y%m%d_%H%M")
    filename = f"catalogo_lotes_pergamo_{timestamp}.pdf"

    response = HttpResponse(contenido, content_type="application/pdf")
    response["Content-Disposition"] = f'inline; filename="{filename}"'
    return response





# =============================================================================
# PANEL DE LA ASOCIACIÓN: PRODUCTORES AFILIADOS
# =============================================================================

def _es_asociacion(request) -> bool:
    return _resolver_rol_codigo(request).upper() == "ASOCIACION"


@permiso_requerido_sesion("productores.consultar")
def panel_asociacion_view(request):
    """
    Espacio de la asociación: los productores afiliados y el tamaño de su producción.
    Los indicadores y reportes de la asociación se calculan solo con estas fincas.
    """
    if not _es_asociacion(request):
        messages.info(request, "Este espacio es para cuentas de asociación.")
        return redirect("home")

    asociacion_id = _resolver_productor_id(request)
    productores = resumen_productores_afiliados(asociacion_id)
    invitaciones = listar_invitaciones_de_asociacion(asociacion_id)
    return render(
        request,
        "fincas/panel_asociacion.html",
        {
            "productores": productores,
            "invitaciones_pendientes": invitaciones["pendientes"],
            "invitaciones_historial": invitaciones["historial"],
            "total_productores": len(productores),
            "total_fincas": sum(p["fincas"] for p in productores),
            "total_lotes": sum(p["lotes"] for p in productores),
            "total_kg": sum((p["kg_cosechados"] for p in productores), Decimal("0.00")),
        },
    )


def _primer_error(exc, por_defecto) -> str:
    mensajes = exc.message_dict if hasattr(exc, "message_dict") else {}
    return next(iter(mensajes.values()))[0] if mensajes else por_defecto


@permiso_requerido_sesion("productores.actualizar")
def invitar_productor_view(request):
    """La asociación invita a un productor por correo; el productor decide si acepta."""
    if not _es_asociacion(request) or request.method != "POST":
        return redirect("panel_asociacion")
    try:
        _, enviado = crear_invitacion_asociacion(
            asociacion_id=_resolver_productor_id(request),
            correo_productor=request.POST.get("correo", ""),
            construir_enlace=lambda token: request.build_absolute_uri(
                reverse("invitacion_enlace", args=[token])
            ),
        )
        if enviado:
            messages.success(request, "Invitación enviada. El productor la verá en su cuenta y en su correo.")
        else:
            messages.warning(
                request,
                "La invitación quedó registrada y el productor la verá al iniciar sesión, "
                "pero no pudimos enviar el correo. Avísale que la revise en Café Pérgamo.",
            )
    except ValidationError as exc:
        messages.error(request, _primer_error(exc, "No se pudo enviar la invitación."))
    return redirect("panel_asociacion")


@permiso_requerido_sesion("productores.actualizar")
def cancelar_invitacion_view(request, invitacion_id):
    if not _es_asociacion(request) or request.method != "POST":
        return redirect("panel_asociacion")
    try:
        cancelar_invitacion_asociacion(
            invitacion_id=invitacion_id, asociacion_id=_resolver_productor_id(request)
        )
        messages.success(request, "Invitación cancelada.")
    except ValidationError as exc:
        messages.error(request, _primer_error(exc, "No se pudo cancelar la invitación."))
    return redirect("panel_asociacion")


def _es_productor(request) -> bool:
    return _resolver_rol_codigo(request).upper() == "PRODUCTOR"


@permiso_requerido_sesion("productores.consultar")
def mis_invitaciones_view(request):
    """Invitaciones de asociaciones que el productor tiene por responder y asociaciones a las que pertenece."""
    if not _es_productor(request):
        messages.info(request, "Las invitaciones de asociaciones llegan a las cuentas de productor.")
        return redirect("home")
    productor_id = _resolver_productor_id(request)
    return render(
        request,
        "fincas/invitaciones_productor.html",
        {
            "invitaciones": listar_invitaciones_pendientes_productor(productor_id),
            "asociaciones": asociaciones_del_productor(productor_id),
        },
    )


@permiso_requerido_sesion("productores.consultar")
def responder_invitacion_view(request, invitacion_id):
    """El productor acepta o rechaza una invitación (POST con accion=aceptar|rechazar)."""
    if not _es_productor(request) or request.method != "POST":
        return redirect("mis_invitaciones")
    productor_id = _resolver_productor_id(request)
    accion = request.POST.get("accion", "")
    try:
        if accion == "aceptar":
            aceptar_invitacion_asociacion(invitacion_id=invitacion_id, productor_id=productor_id)
            messages.success(request, "Te uniste a la asociación. Ella podrá ver los indicadores de tus fincas.")
        elif accion == "rechazar":
            rechazar_invitacion_asociacion(invitacion_id=invitacion_id, productor_id=productor_id)
            messages.info(request, "Invitación rechazada.")
        else:
            messages.error(request, "Acción no válida.")
    except ValidationError as exc:
        messages.error(request, _primer_error(exc, "No se pudo responder la invitación."))
    return redirect("mis_invitaciones")


@permiso_requerido_sesion("productores.consultar")
def salir_de_asociacion_view(request, asociacion_id):
    """El productor deja de pertenecer a una asociación."""
    if not _es_productor(request) or request.method != "POST":
        return redirect("mis_invitaciones")
    if salir_de_asociacion(productor_id=_resolver_productor_id(request), asociacion_id=asociacion_id):
        messages.success(request, "Saliste de la asociación. Ya no ve los datos de tus fincas.")
    else:
        messages.error(request, "No perteneces a esa asociación.")
    return redirect("mis_invitaciones")


@permiso_requerido_sesion("productores.consultar")
def invitacion_enlace_view(request, token):
    """
    Destino del enlace del correo. Exige iniciar sesión (el decorador envía al login y vuelve aquí)
    y solo lleva a la invitación si fue dirigida a la cuenta que la abre; no revela nada a terceros.
    """
    invitacion = obtener_invitacion_por_token(token)
    if (
        invitacion is None
        or not _es_productor(request)
        or str(invitacion.productor_id) != str(_resolver_productor_id(request))
    ):
        messages.error(request, "Esta invitación no existe o no fue enviada a tu cuenta.")
        return redirect("home")
    return redirect("mis_invitaciones")


@permiso_requerido_sesion("productores.actualizar")
def retirar_productor_view(request, productor_id):
    if not _es_asociacion(request) or request.method != "POST":
        return redirect("panel_asociacion")
    if retirar_productor_de_asociacion(
        asociacion_id=_resolver_productor_id(request), productor_id=productor_id
    ):
        messages.success(request, "Productor retirado de la asociación. Sus datos ya no aparecen en tus indicadores.")
    else:
        messages.error(request, "Ese productor no está afiliado a tu asociación.")
    return redirect("panel_asociacion")

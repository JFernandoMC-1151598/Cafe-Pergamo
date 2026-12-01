"""Helpers, fakes de Supabase y matriz RBAC vigente compartidos para pruebas de `usuarios`."""

from unittest.mock import MagicMock
from django.utils import timezone


def _fake_auth_user(user_id, email):
    fake_user = MagicMock()
    fake_user.id = user_id
    fake_user.email = email
    return fake_user


def _fake_perfil(user_id, correo, nombres="Juan", apellidos="Valdez", rol_codigo="PRODUCTOR", activo=True):
    perfil = MagicMock()
    perfil.id = user_id
    perfil.correo = correo
    perfil.nombres = nombres
    perfil.apellidos = apellidos
    perfil.activo = activo
    perfil.rol.codigo = rol_codigo
    return perfil


def _fake_usuario_registrado(user_id, correo, nombres="Ana", apellidos="Gómez",
                              tipo_documento_codigo="CC", numero_documento="123456789",
                              telefono="3101234567", rol_codigo="PRODUCTOR", activo=True):
    """Doble de `Usuario` tal como quedaría tras el trigger de Supabase (ver registro_api, paso 10)."""
    perfil = MagicMock()
    perfil.id = user_id
    perfil.correo = correo
    perfil.nombres = nombres
    perfil.apellidos = apellidos
    perfil.numero_documento = numero_documento
    perfil.telefono = telefono
    perfil.activo = activo
    perfil.tipo_documento.codigo = tipo_documento_codigo
    perfil.rol.codigo = rol_codigo
    perfil.creado_en = timezone.now()
    return perfil


MATRIZ_RBAC_VIGENTE = {
    "ADMINISTRADOR": {
        "asociaciones.gestionar", "auditoria.consultar", "busqueda_global.usar",
        "catalogo.ver_publico", "catalogos_maestros.administrar", "catalogos_maestros.consultar",
        "ficha_digital.ver_completa", "ficha_digital.ver_publica", "fincas.actualizar",
        "fincas.consultar", "fincas.crear", "indicadores.ver_dashboard", "perfil.editar_propio",
        "perfil.ver_propio", "productores.actualizar", "productores.consultar", "productores.crear",
        "productores.inactivar", "reportes.generar", "usuarios.administrar",
    },
    "ASOCIACION": {
        "busqueda_global.usar", "catalogo.publicar_lote", "catalogo.ver_publico",
        "catalogos_maestros.administrar", "catalogos_maestros.consultar", "cosechas.consultar",
        "ficha_digital.ver_completa", "ficha_digital.ver_publica", "fincas.actualizar",
        "fincas.consultar", "fincas.crear", "indicadores.ver_dashboard", "lotes.cambiar_estado",
        "lotes.consultar", "negociaciones.gestionar", "perfil.editar_propio", "perfil.ver_propio",
        "productores.actualizar", "productores.consultar", "productores.crear",
        "productores.inactivar", "reportes.generar", "ventas.registrar",
    },
    "COMPRADOR": {
        "catalogo.ver_publico", "catalogos_maestros.consultar", "ficha_digital.ver_publica",
        "manifestaciones_interes.crear", "perfil.editar_propio", "perfil.ver_propio",
    },
    "CONSULTA_PUBLICA": {
        "catalogo.ver_publico", "catalogos_maestros.consultar", "ficha_digital.ver_publica",
    },
    "OPERARIO_CAMPO": {
        "catalogos_maestros.consultar", "cosechas.consultar", "cosechas.crear", "lotes.consultar",
        "lotes.crear", "perfil.editar_propio", "perfil.ver_propio", "trazabilidad.registrar_calidad",
        "trazabilidad.registrar_etapa",
    },
    "PRODUCTOR": {
        "busqueda_global.usar", "catalogo.publicar_lote", "catalogo.ver_publico",
        "catalogos_maestros.consultar", "cosechas.consultar", "cosechas.crear",
        "ficha_digital.ver_completa", "ficha_digital.ver_publica", "fincas.actualizar",
        "fincas.consultar", "fincas.crear", "lotes.cambiar_estado",
        "lotes.consultar", "lotes.crear", "negociaciones.gestionar", "perfil.editar_propio",
        "perfil.ver_propio", "productores.actualizar", "productores.consultar", "productores.crear",
        "reportes.generar", "trazabilidad.registrar_calidad", "trazabilidad.registrar_etapa",
        "ventas.registrar",
    },
}


ROLES_RESTRINGIDOS = ["PRODUCTOR", "ASOCIACION", "COMPRADOR", "OPERARIO_CAMPO", "CONSULTA_PUBLICA"]


TODOS_LOS_PERMISOS = sorted({permiso for permisos in MATRIZ_RBAC_VIGENTE.values() for permiso in permisos})


def _mockear_matriz_real(mock_rol_permiso, matriz=MATRIZ_RBAC_VIGENTE):
    """
    Hace que `RolPermiso.objects.filter(...).exists()` responda igual
    que lo haría contra la tabla real de Supabase para la `matriz`
    dada, sin tocar ninguna base de datos — permite probar
    `usuario_tiene_permiso()` (y todo lo que depende de ella) de
    extremo a extremo con datos de RBAC realistas.
    """

    def filtro_falso(**kwargs):
        rol_codigo = kwargs.get("rol__codigo")
        codigos_permiso = kwargs.get("permiso__codigo__in", [])
        permisos_del_rol = matriz.get(rol_codigo, set())
        resultado = MagicMock()
        resultado.exists.return_value = any(c in permisos_del_rol for c in codigos_permiso)
        return resultado

    mock_rol_permiso.objects.filter.side_effect = filtro_falso

"""Pruebas unitarias de matriz RBAC, roles, navegación protegida y administración de usuarios."""

import json
import uuid

from unittest.mock import (
    MagicMock,
    patch,
)
from django.http import JsonResponse
from django.test import TestCase
from django.urls import reverse
from .base import (
    MATRIZ_RBAC_VIGENTE,
    ROLES_RESTRINGIDOS,
    TODOS_LOS_PERMISOS,
    _mockear_matriz_real,
)


class AuthorizationRBACTests(TestCase):
    """
    Pruebas para HU04-ST2 (SCRUM-108), parte 2: el middleware de
    autorización (usuarios/permissions.py) que decide, a partir del
    claim 'role_code' del JWT, si el rol tiene el permiso requerido
    para un endpoint, consultando la matriz RolPermiso (HU04-ST1).
    """

    # --- usuario_tiene_permiso(): la función que consulta la matriz ---

    @patch("usuarios.models.RolPermiso")
    def test_usuario_tiene_permiso_concedido(self, mock_rol_permiso):
        from usuarios.permissions import usuario_tiene_permiso
        mock_rol_permiso.objects.filter.return_value.exists.return_value = True

        self.assertTrue(usuario_tiene_permiso("ADMINISTRADOR", "usuarios.administrar"))
        mock_rol_permiso.objects.filter.assert_called_once_with(
            rol__codigo="ADMINISTRADOR",
            rol__activo=True,
            permiso__codigo__in=["usuarios.administrar"],
            permiso__activo=True,
        )

    @patch("usuarios.models.RolPermiso")
    def test_usuario_tiene_permiso_denegado(self, mock_rol_permiso):
        from usuarios.permissions import usuario_tiene_permiso
        mock_rol_permiso.objects.filter.return_value.exists.return_value = False

        self.assertFalse(usuario_tiene_permiso("COMPRADOR", "usuarios.administrar"))

    def test_usuario_tiene_permiso_sin_role_code_deniega_sin_consultar_bd(self):
        from usuarios.permissions import usuario_tiene_permiso
        self.assertFalse(usuario_tiene_permiso("", "usuarios.administrar"))
        self.assertFalse(usuario_tiene_permiso(None, "usuarios.administrar"))

    @patch("usuarios.models.RolPermiso")
    def test_usuario_tiene_permiso_acepta_lista_de_codigos_ored(self, mock_rol_permiso):
        from usuarios.permissions import usuario_tiene_permiso
        mock_rol_permiso.objects.filter.return_value.exists.return_value = True

        self.assertTrue(
            usuario_tiene_permiso("PRODUCTOR", ["lotes.crear", "lotes.consultar"])
        )
        mock_rol_permiso.objects.filter.assert_called_once_with(
            rol__codigo="PRODUCTOR",
            rol__activo=True,
            permiso__codigo__in=["lotes.crear", "lotes.consultar"],
            permiso__activo=True,
        )

    # --- TienePermisoRBAC: permission class de DRF para vistas de clase ---

    @patch("usuarios.permissions.usuario_tiene_permiso")
    def test_permission_class_concede_acceso(self, mock_check):
        from usuarios.permissions import TienePermisoRBAC
        mock_check.return_value = True

        request = MagicMock()
        request.auth = {"role_code": "ADMINISTRADOR"}
        view = MagicMock()
        view.required_permission = "usuarios.administrar"

        self.assertTrue(TienePermisoRBAC().has_permission(request, view))
        mock_check.assert_called_once_with("ADMINISTRADOR", "usuarios.administrar")

    @patch("usuarios.permissions.usuario_tiene_permiso")
    def test_permission_class_deniega_acceso(self, mock_check):
        from usuarios.permissions import TienePermisoRBAC
        mock_check.return_value = False

        request = MagicMock()
        request.auth = {"role_code": "COMPRADOR"}
        view = MagicMock()
        view.required_permission = "usuarios.administrar"

        self.assertFalse(TienePermisoRBAC().has_permission(request, view))

    def test_permission_class_deniega_sin_token_jwt(self):
        """Petición sin JWT validado (request.auth es None) -> denegar."""
        from usuarios.permissions import TienePermisoRBAC

        request = MagicMock()
        request.auth = None
        view = MagicMock()
        view.required_permission = "usuarios.administrar"

        self.assertFalse(TienePermisoRBAC().has_permission(request, view))

    def test_permission_class_deniega_si_vista_no_declara_permiso_requerido(self):
        """Vista mal configurada (sin required_permission) -> denegar (fail-closed)."""
        from usuarios.permissions import TienePermisoRBAC

        request = MagicMock()
        request.auth = {"role_code": "ADMINISTRADOR"}
        view = MagicMock(spec=[])  # sin el atributo required_permission

        self.assertFalse(TienePermisoRBAC().has_permission(request, view))

    # --- permiso_requerido: decorador para vistas basadas en función ---

    def test_decorador_responde_401_sin_token(self):
        from django.test import RequestFactory
        from usuarios.permissions import permiso_requerido

        with patch(
            "usuarios.permissions.JWTAuthentication.authenticate",
            return_value=None,
        ):
            @permiso_requerido("usuarios.administrar")
            def vista_protegida(request):
                return JsonResponse({"ok": True})

            request = RequestFactory().get("/api/cualquier-endpoint/")
            response = vista_protegida(request)

        self.assertEqual(response.status_code, 401)

    @patch("usuarios.permissions.usuario_tiene_permiso")
    def test_decorador_responde_403_sin_permiso(self, mock_check):
        from django.test import RequestFactory
        from usuarios.permissions import permiso_requerido

        mock_check.return_value = False
        fake_token = {"role_code": "COMPRADOR"}

        with patch(
            "usuarios.permissions.JWTAuthentication.authenticate",
            return_value=(MagicMock(), fake_token),
        ):
            @permiso_requerido("usuarios.administrar")
            def vista_protegida(request):
                return JsonResponse({"ok": True})

            request = RequestFactory().get("/api/cualquier-endpoint/")
            response = vista_protegida(request)

        self.assertEqual(response.status_code, 403)

    @patch("usuarios.permissions.usuario_tiene_permiso")
    def test_decorador_deja_pasar_con_permiso_concedido(self, mock_check):
        from django.test import RequestFactory
        from usuarios.permissions import permiso_requerido

        mock_check.return_value = True
        fake_user = MagicMock()
        fake_token = {"role_code": "ADMINISTRADOR"}

        with patch(
            "usuarios.permissions.JWTAuthentication.authenticate",
            return_value=(fake_user, fake_token),
        ):
            @permiso_requerido("usuarios.administrar")
            def vista_protegida(request):
                return JsonResponse({"ok": True, "user": request.user is fake_user})

            request = RequestFactory().get("/api/cualquier-endpoint/")
            response = vista_protegida(request)

        self.assertEqual(response.status_code, 200)
        body = json.loads(response.content)
        self.assertTrue(body["ok"])
        self.assertTrue(body["user"])


class RoleMenuRenderingTests(TestCase):
    """
    Pruebas para HU04-ST3 (SCRUM-109), parte 1: exponer el rol de la
    sesión a las plantillas (rol_actual) y el filtro que consulta la
    matriz RBAC para decidir qué mostrar (tiene_permiso).
    """

    def test_rol_actual_toma_el_rol_de_la_sesion(self):
        from usuarios.context_processors import rol_actual

        request = MagicMock()
        request.session = {"rol": "ADMINISTRADOR"}

        self.assertEqual(rol_actual(request), {"rol_actual": "ADMINISTRADOR"})

    def test_rol_actual_vacio_sin_sesion_iniciada(self):
        from usuarios.context_processors import rol_actual

        request = MagicMock()
        request.session = {}

        self.assertEqual(rol_actual(request), {"rol_actual": ""})

    @patch("usuarios.templatetags.rbac_tags.usuario_tiene_permiso")
    def test_filtro_tiene_permiso_delega_en_usuario_tiene_permiso(self, mock_check):
        from usuarios.templatetags.rbac_tags import tiene_permiso

        mock_check.return_value = True
        self.assertTrue(tiene_permiso("ADMINISTRADOR", "usuarios.administrar"))
        mock_check.assert_called_once_with("ADMINISTRADOR", "usuarios.administrar")


class WebNavigationGuardTests(TestCase):
    """
    Pruebas para HU04-ST3 (SCRUM-109), parte 2: el guard de navegación
    para páginas web basadas en sesión (permiso_requerido_sesion), que
    debe comportarse igual de "fail-closed" que su equivalente de JWT
    (HU04-ST2), pero con la UX del resto del sitio (mensaje flash +
    redirección, no un código de error crudo).
    """

    def _fake_request(self, path="/alguna-pantalla/", autenticado=True, rol=""):
        from django.contrib.messages.storage.fallback import FallbackStorage
        from django.test import RequestFactory

        request = RequestFactory().get(path)
        request.user = MagicMock(is_authenticated=autenticado)
        request.session = {"rol": rol} if rol else {}
        request._messages = FallbackStorage(request)
        return request

    def test_sin_sesion_iniciada_redirige_a_login_con_next(self):
        from usuarios.permissions import permiso_requerido_sesion

        @permiso_requerido_sesion("usuarios.administrar")
        def vista_protegida(request):
            return JsonResponse({"ok": True})

        request = self._fake_request(path="/panel-admin/", autenticado=False)
        response = vista_protegida(request)

        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)
        self.assertIn("next=/panel-admin/", response.url)

    @patch("usuarios.permissions.usuario_tiene_permiso")
    def test_autenticado_sin_permiso_redirige_a_home(self, mock_check):
        from usuarios.permissions import permiso_requerido_sesion

        mock_check.return_value = False

        @permiso_requerido_sesion("usuarios.administrar")
        def vista_protegida(request):
            return JsonResponse({"ok": True})

        request = self._fake_request(autenticado=True, rol="COMPRADOR")
        response = vista_protegida(request)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("home"))

    def test_sin_rol_en_sesion_deniega_sin_consultar_la_matriz(self):
        """Sesión autenticada pero sin 'rol' asignado -> deniega (fail-closed)."""
        from usuarios.permissions import permiso_requerido_sesion

        @permiso_requerido_sesion("usuarios.administrar")
        def vista_protegida(request):
            return JsonResponse({"ok": True})

        request = self._fake_request(autenticado=True, rol="")
        response = vista_protegida(request)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("home"))

    @patch("usuarios.permissions.usuario_tiene_permiso")
    def test_autenticado_con_permiso_deja_pasar(self, mock_check):
        from usuarios.permissions import permiso_requerido_sesion

        mock_check.return_value = True

        @permiso_requerido_sesion("usuarios.administrar")
        def vista_protegida(request):
            return JsonResponse({"ok": True})

        request = self._fake_request(autenticado=True, rol="ADMINISTRADOR")
        response = vista_protegida(request)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(json.loads(response.content)["ok"])


class AdminUsuariosPanelTests(TestCase):
    """
    Pruebas para HU04-ST4 (SCRUM-119): pantalla de administración de
    usuarios y reasignación de roles.

    El guard de acceso (permiso_requerido_sesion) ya tiene sus propias
    pruebas en WebNavigationGuardTests, así que aquí se mockea
    `usuario_tiene_permiso` para dejarlo pasar y concentrarse en lo que
    hace la vista: filtrar/listar y procesar la reasignación de rol.
    Usuario y Rol son managed=False (ver docstring del módulo), así que
    se mockean en vez de tocar la base de datos de pruebas.
    """

    def _fake_request_autenticado(self, method="get", path="/admin/usuarios/", data=None, rol="ADMINISTRADOR"):
        from django.contrib.messages.storage.fallback import FallbackStorage
        from django.test import RequestFactory

        factory = RequestFactory()
        request = factory.post(path, data or {}) if method == "post" else factory.get(path, data or {})
        request.user = MagicMock(is_authenticated=True)
        request.session = {"rol": rol}
        request._messages = FallbackStorage(request)
        return request

    @patch("usuarios.templatetags.rbac_tags.usuario_tiene_permiso", return_value=True)
    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.Usuario")
    def test_listado_filtra_por_rol_y_estado(self, mock_usuario, mock_rol, _mock_check, _mock_check_menu):
        from usuarios.views import panel_administracion_usuarios

        # La lista final solo necesita comportarse como iterable (para el
        # {% for %} de la plantilla) y responder a .count (usado en el
        # encabezado), no como un queryset real.
        lista_final = MagicMock()
        lista_final.__iter__.return_value = iter([])
        lista_final.count.return_value = 0

        queryset_base = MagicMock()
        mock_usuario.objects.select_related.return_value.order_by.return_value = queryset_base
        queryset_base.filter.return_value.filter.return_value = lista_final
        mock_rol.objects.filter.return_value.order_by.return_value = []

        request = self._fake_request_autenticado(data={"rol": "PRODUCTOR", "estado": "activo"})
        response = panel_administracion_usuarios(request)

        self.assertEqual(response.status_code, 200)
        queryset_base.filter.assert_called_once_with(rol__codigo="PRODUCTOR")
        queryset_base.filter.return_value.filter.assert_called_once_with(activo=True)

    @patch("usuarios.views.cambiar_rol_usuario")
    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.Usuario")
    def test_reasignar_rol_delega_en_cambiar_rol_usuario_y_redirige(
        self, mock_usuario, mock_rol, _mock_check, mock_cambiar_rol
    ):
        """
        Desde HU04-ST5 (SCRUM-120), la vista ya no actualiza el rol
        directamente: delega en `gestion_roles.cambiar_rol_usuario`, que
        es quien aplica la regla de "no dejar el sistema sin
        administradores" y registra la bitácora de auditoría (RF28).
        """
        from usuarios.views import panel_administracion_usuarios

        usuario_existente = MagicMock(id="u1", rol_id=1, nombres="Ana", apellidos="Gómez")
        nuevo_rol = MagicMock(id=2, nombre="Administrador")
        mock_usuario.objects.filter.return_value.select_related.return_value.first.return_value = usuario_existente
        mock_rol.objects.filter.return_value.first.return_value = nuevo_rol
        mock_cambiar_rol.return_value = (usuario_existente, MagicMock(id=99))

        request = self._fake_request_autenticado(
            method="post", data={"usuario_id": "u1", "nuevo_rol": "ADMINISTRADOR"}
        )
        response = panel_administracion_usuarios(request)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("admin_usuarios"))
        mock_cambiar_rol.assert_called_once()
        args, kwargs = mock_cambiar_rol.call_args
        self.assertEqual(args[0], usuario_existente)
        self.assertEqual(args[1], nuevo_rol)

    @patch("usuarios.views.cambiar_rol_usuario")
    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.Usuario")
    def test_reasignar_al_mismo_rol_no_rompe(self, mock_usuario, mock_rol, _mock_check, mock_cambiar_rol):
        """Cuando `cambiar_rol_usuario` detecta que no hubo cambio real, devuelve bitácora None."""
        from usuarios.views import panel_administracion_usuarios

        usuario_existente = MagicMock(id="u1", rol_id=1, nombres="Ana", apellidos="Gómez")
        rol_sin_cambios = MagicMock(id=1, nombre="Productor")
        mock_usuario.objects.filter.return_value.select_related.return_value.first.return_value = usuario_existente
        mock_rol.objects.filter.return_value.first.return_value = rol_sin_cambios
        mock_cambiar_rol.return_value = (usuario_existente, None)

        request = self._fake_request_autenticado(
            method="post", data={"usuario_id": "u1", "nuevo_rol": "PRODUCTOR"}
        )
        response = panel_administracion_usuarios(request)

        self.assertEqual(response.status_code, 302)

    @patch("usuarios.views.cambiar_rol_usuario")
    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.Usuario")
    def test_reasignar_con_usuario_o_rol_invalido_no_rompe(
        self, mock_usuario, mock_rol, _mock_check, mock_cambiar_rol
    ):
        from usuarios.views import panel_administracion_usuarios

        mock_usuario.objects.filter.return_value.select_related.return_value.first.return_value = None
        mock_rol.objects.filter.return_value.first.return_value = MagicMock()

        request = self._fake_request_autenticado(
            method="post", data={"usuario_id": "no-existe", "nuevo_rol": "ADMINISTRADOR"}
        )
        response = panel_administracion_usuarios(request)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("admin_usuarios"))
        mock_cambiar_rol.assert_not_called()

    @patch("usuarios.views.cambiar_rol_usuario")
    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.Usuario")
    def test_reasignar_cuando_quedaria_sin_administradores_muestra_error(
        self, mock_usuario, mock_rol, _mock_check, mock_cambiar_rol
    ):
        """RF28: si cambiar_rol_usuario rechaza el cambio, la vista no debe romperse (500)."""
        from usuarios.gestion_roles import CambioRolInvalido
        from usuarios.views import panel_administracion_usuarios

        usuario_existente = MagicMock(id="admin-1", rol_id=1, nombres="Carlos", apellidos="Pérez")
        otro_rol = MagicMock(id=2, nombre="Productor / Comercializador")
        mock_usuario.objects.filter.return_value.select_related.return_value.first.return_value = usuario_existente
        mock_rol.objects.filter.return_value.first.return_value = otro_rol
        mock_cambiar_rol.side_effect = CambioRolInvalido("el sistema se quedaría sin administradores")

        request = self._fake_request_autenticado(
            method="post", data={"usuario_id": "admin-1", "nuevo_rol": "PRODUCTOR"}
        )
        response = panel_administracion_usuarios(request)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("admin_usuarios"))


class GestionRolesTests(TestCase):
    """
    Pruebas para HU04-ST5 (SCRUM-120): `gestion_roles.cambiar_rol_usuario`,
    la función que centraliza la reasignación de rol, la restricción de
    "no dejar el sistema sin administradores" (RF28) y el registro en
    la bitácora de auditoría.

    `Usuario` y `Rol` son managed=False y se mockean (igual que en el
    resto del archivo). `BitacoraCambioRol` sí es managed=True — aquí
    se deja escribir de verdad en la base de datos de pruebas, para
    confirmar que la auditoría efectivamente queda registrada.
    """

    def _fake_usuario(self, rol_codigo, activo=True, correo="usuario@example.com"):
        usuario = MagicMock()
        usuario.id = uuid.uuid4()
        usuario.correo = correo
        usuario.activo = activo
        usuario.rol = MagicMock(codigo=rol_codigo)
        usuario.rol_id = rol_codigo  # alcanza para las comparaciones de igualdad de este módulo
        return usuario

    def _fake_rol(self, codigo):
        rol = MagicMock()
        rol.id = codigo
        rol.codigo = codigo
        return rol

    @patch("usuarios.gestion_roles.Usuario")
    def test_cambio_normal_guarda_y_crea_entrada_de_bitacora(self, _mock_usuario_model):
        from usuarios.gestion_roles import cambiar_rol_usuario
        from usuarios.models import BitacoraCambioRol

        usuario = self._fake_usuario(rol_codigo="PRODUCTOR", correo="ana@example.com")
        nuevo_rol = self._fake_rol("COMPRADOR")

        usuario_resultado, entrada = cambiar_rol_usuario(
            usuario, nuevo_rol, realizado_por=None, ip_address="127.0.0.1"
        )

        self.assertIs(usuario_resultado, usuario)
        self.assertIsNotNone(entrada)
        usuario.save.assert_called_once_with(update_fields=["rol"])
        self.assertEqual(usuario.rol, nuevo_rol)

        self.assertEqual(BitacoraCambioRol.objects.count(), 1)
        registro = BitacoraCambioRol.objects.first()
        self.assertEqual(registro.usuario_correo, "ana@example.com")
        self.assertEqual(registro.rol_anterior, "PRODUCTOR")
        self.assertEqual(registro.rol_nuevo, "COMPRADOR")
        self.assertEqual(registro.ip_address, "127.0.0.1")
        self.assertIsNone(registro.realizado_por_correo)

    @patch("usuarios.gestion_roles.Usuario")
    def test_cambio_registra_quien_lo_realizo(self, _mock_usuario_model):
        from usuarios.gestion_roles import cambiar_rol_usuario
        from usuarios.models import BitacoraCambioRol

        usuario = self._fake_usuario(rol_codigo="PRODUCTOR")
        nuevo_rol = self._fake_rol("COMPRADOR")
        admin = self._fake_usuario(rol_codigo="ADMINISTRADOR", correo="admin@example.com")

        cambiar_rol_usuario(usuario, nuevo_rol, realizado_por=admin)

        registro = BitacoraCambioRol.objects.first()
        self.assertEqual(registro.realizado_por_correo, "admin@example.com")
        self.assertEqual(registro.realizado_por_id, admin.id)

    @patch("usuarios.gestion_roles.Usuario")
    def test_cambio_al_mismo_rol_no_hace_nada(self, _mock_usuario_model):
        from usuarios.gestion_roles import cambiar_rol_usuario
        from usuarios.models import BitacoraCambioRol

        rol_actual = self._fake_rol("PRODUCTOR")
        usuario = self._fake_usuario(rol_codigo="PRODUCTOR")
        usuario.rol_id = rol_actual.id

        usuario_resultado, entrada = cambiar_rol_usuario(usuario, rol_actual)

        self.assertIsNone(entrada)
        usuario.save.assert_not_called()
        self.assertEqual(BitacoraCambioRol.objects.count(), 0)

    @patch("usuarios.gestion_roles.Usuario")
    def test_bloquea_dejar_el_sistema_sin_administradores(self, mock_usuario_model):
        from usuarios.gestion_roles import CambioRolInvalido, cambiar_rol_usuario
        from usuarios.models import BitacoraCambioRol

        usuario = self._fake_usuario(rol_codigo="ADMINISTRADOR", activo=True)
        nuevo_rol = self._fake_rol("PRODUCTOR")

        # No queda ningún otro administrador activo aparte de `usuario`.
        mock_usuario_model.objects.filter.return_value.exclude.return_value.exists.return_value = False

        with self.assertRaises(CambioRolInvalido):
            cambiar_rol_usuario(usuario, nuevo_rol)

        usuario.save.assert_not_called()
        self.assertEqual(BitacoraCambioRol.objects.count(), 0)

    @patch("usuarios.gestion_roles.Usuario")
    def test_permite_reasignar_administrador_si_hay_otro_activo(self, mock_usuario_model):
        from usuarios.gestion_roles import cambiar_rol_usuario

        usuario = self._fake_usuario(rol_codigo="ADMINISTRADOR", activo=True, correo="admin1@example.com")
        nuevo_rol = self._fake_rol("PRODUCTOR")

        mock_usuario_model.objects.filter.return_value.exclude.return_value.exists.return_value = True

        usuario_resultado, entrada = cambiar_rol_usuario(usuario, nuevo_rol)

        self.assertIsNotNone(entrada)
        usuario.save.assert_called_once()

    @patch("usuarios.gestion_roles.Usuario")
    def test_administrador_inactivo_no_bloquea_el_cambio(self, mock_usuario_model):
        from usuarios.gestion_roles import cambiar_rol_usuario

        usuario = self._fake_usuario(rol_codigo="ADMINISTRADOR", activo=False, correo="admin2@example.com")
        nuevo_rol = self._fake_rol("PRODUCTOR")

        usuario_resultado, entrada = cambiar_rol_usuario(usuario, nuevo_rol)

        self.assertIsNotNone(entrada)
        # La función ni siquiera debería haber consultado Usuario.objects:
        # el chequeo de 'activo' corta antes de llegar ahí.
        mock_usuario_model.objects.filter.assert_not_called()


class ActualizarRolUsuarioApiTests(TestCase):
    """
    Pruebas para HU04-ST5 (SCRUM-120): endpoint de API
    PUT/PATCH /api/users/<id>/role.
    """

    def _patch_auth(self, role_code="ADMINISTRADOR", email="admin@example.com"):
        fake_user = MagicMock(email=email)
        fake_token = {"role_code": role_code}
        return patch(
            "usuarios.permissions.JWTAuthentication.authenticate",
            return_value=(fake_user, fake_token),
        )

    @patch("usuarios.views.cambiar_rol_usuario")
    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.Usuario")
    def test_put_exitoso_devuelve_200_con_datos_actualizados(
        self, mock_usuario, mock_rol, _mock_check, mock_cambiar_rol
    ):
        from django.test import RequestFactory
        from usuarios.views import actualizar_rol_usuario_api

        usuario_existente = MagicMock(id="u1", correo="ana@example.com")
        usuario_existente.rol.codigo = "COMPRADOR"
        nuevo_rol = MagicMock(codigo="COMPRADOR")
        mock_usuario.objects.filter.return_value.select_related.return_value.first.return_value = usuario_existente
        mock_usuario.objects.filter.return_value.first.return_value = MagicMock()  # realizado_por
        mock_rol.objects.filter.return_value.first.return_value = nuevo_rol
        mock_cambiar_rol.return_value = (usuario_existente, MagicMock(id=5))

        with self._patch_auth():
            request = RequestFactory().put(
                "/api/users/u1/role", data=json.dumps({"rol": "comprador"}), content_type="application/json"
            )
            response = actualizar_rol_usuario_api(request, user_id="u1")

        self.assertEqual(response.status_code, 200)
        body = json.loads(response.content)
        self.assertEqual(body["usuario"]["rol"], "COMPRADOR")
        self.assertEqual(body["auditoria_id"], 5)
        # El código se normaliza a mayúsculas antes de buscar el rol.
        mock_rol.objects.filter.assert_called_once_with(codigo="COMPRADOR", activo=True, requiere_cuenta=True)

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    @patch("usuarios.views.Usuario")
    def test_usuario_inexistente_devuelve_404(self, mock_usuario, _mock_check):
        from django.test import RequestFactory
        from usuarios.views import actualizar_rol_usuario_api

        mock_usuario.objects.filter.return_value.select_related.return_value.first.return_value = None

        with self._patch_auth():
            request = RequestFactory().put(
                "/api/users/no-existe/role", data=json.dumps({"rol": "COMPRADOR"}), content_type="application/json"
            )
            response = actualizar_rol_usuario_api(request, user_id="no-existe")

        self.assertEqual(response.status_code, 404)

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.Usuario")
    def test_rol_invalido_devuelve_400(self, mock_usuario, mock_rol, _mock_check):
        from django.test import RequestFactory
        from usuarios.views import actualizar_rol_usuario_api

        mock_usuario.objects.filter.return_value.select_related.return_value.first.return_value = MagicMock()
        mock_rol.objects.filter.return_value.first.return_value = None

        with self._patch_auth():
            request = RequestFactory().put(
                "/api/users/u1/role", data=json.dumps({"rol": "NO_EXISTE"}), content_type="application/json"
            )
            response = actualizar_rol_usuario_api(request, user_id="u1")

        self.assertEqual(response.status_code, 400)

    @patch("usuarios.views.cambiar_rol_usuario")
    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.Usuario")
    def test_dejaria_sin_administradores_devuelve_409(self, mock_usuario, mock_rol, _mock_check, mock_cambiar_rol):
        from django.test import RequestFactory
        from usuarios.gestion_roles import CambioRolInvalido
        from usuarios.views import actualizar_rol_usuario_api

        mock_usuario.objects.filter.return_value.select_related.return_value.first.return_value = MagicMock()
        mock_rol.objects.filter.return_value.first.return_value = MagicMock()
        mock_cambiar_rol.side_effect = CambioRolInvalido("sin administradores")

        with self._patch_auth():
            request = RequestFactory().put(
                "/api/users/u1/role", data=json.dumps({"rol": "PRODUCTOR"}), content_type="application/json"
            )
            response = actualizar_rol_usuario_api(request, user_id="u1")

        self.assertEqual(response.status_code, 409)

    @patch("usuarios.permissions.usuario_tiene_permiso")
    def test_sin_permiso_devuelve_403(self, mock_check):
        from django.test import RequestFactory
        from usuarios.views import actualizar_rol_usuario_api

        mock_check.return_value = False

        with self._patch_auth(role_code="COMPRADOR"):
            request = RequestFactory().put(
                "/api/users/u1/role", data=json.dumps({"rol": "ADMINISTRADOR"}), content_type="application/json"
            )
            response = actualizar_rol_usuario_api(request, user_id="u1")

        self.assertEqual(response.status_code, 403)

    def test_metodo_get_no_permitido(self):
        from django.test import RequestFactory
        from usuarios.views import actualizar_rol_usuario_api

        request = RequestFactory().get("/api/users/u1/role")
        response = actualizar_rol_usuario_api(request, user_id="u1")

        self.assertEqual(response.status_code, 405)

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    def test_cuerpo_sin_rol_devuelve_400(self, _mock_check):
        from django.test import RequestFactory
        from usuarios.views import actualizar_rol_usuario_api

        with self._patch_auth():
            request = RequestFactory().put(
                "/api/users/u1/role", data=json.dumps({}), content_type="application/json"
            )
            response = actualizar_rol_usuario_api(request, user_id="u1")

        self.assertEqual(response.status_code, 400)


class MatrizPermisosSecurityTests(TestCase):
    """
    HU04-ST6 (SCRUM-127), parte 1: confirmar que los permisos asignados
    se aplican correctamente a cada perfil (RNF06).

    Recorre TODA la matriz rol × permiso vigente en Supabase (6 roles,
    31 permisos = 186 combinaciones) y verifica que
    `usuario_tiene_permiso()` concede exactamente lo que la matriz real
    concede — ni más (fuga de privilegios) ni menos (una funcionalidad
    legítima bloqueada por error).
    """

    @patch("usuarios.models.RolPermiso")
    def test_usuario_tiene_permiso_coincide_con_la_matriz_real_para_cada_rol_y_permiso(self, mock_rol_permiso):
        from usuarios.permissions import usuario_tiene_permiso

        _mockear_matriz_real(mock_rol_permiso)

        for rol_codigo, permisos_concedidos in MATRIZ_RBAC_VIGENTE.items():
            for permiso_codigo in TODOS_LOS_PERMISOS:
                with self.subTest(rol=rol_codigo, permiso=permiso_codigo):
                    esperado = permiso_codigo in permisos_concedidos
                    self.assertEqual(usuario_tiene_permiso(rol_codigo, permiso_codigo), esperado)

    @patch("usuarios.models.RolPermiso")
    def test_solo_administrador_tiene_usuarios_administrar(self, mock_rol_permiso):
        """
        El permiso que protege todo HU04-ST4/ST5 (gestión de usuarios y
        roles) es, hoy, exclusivo de ADMINISTRADOR. Esta prueba lo deja
        explícito y por separado del recorrido general de arriba,
        porque es justo la condición de la que depende toda la
        prevención de escalamiento de privilegios de esta subtarea.
        """
        from usuarios.permissions import usuario_tiene_permiso

        _mockear_matriz_real(mock_rol_permiso)

        self.assertTrue(usuario_tiene_permiso("ADMINISTRADOR", "usuarios.administrar"))
        for rol_restringido in ROLES_RESTRINGIDOS:
            with self.subTest(rol=rol_restringido):
                self.assertFalse(usuario_tiene_permiso(rol_restringido, "usuarios.administrar"))


class EscalamientoPrivilegiosSecurityTests(TestCase):
    """
    HU04-ST6 (SCRUM-127), parte 2: verificar que un usuario con un rol
    restringido no pueda forzar el acceso a los módulos administrativos
    de HU04-ST4/ST5 (RNF21) — ni por la pantalla web ni por la API —,
    aunque intente pedir directamente el rol de Administrador.
    """

    def _fake_request_sesion(self, rol, path="/admin/usuarios/"):
        from django.contrib.messages.storage.fallback import FallbackStorage
        from django.test import RequestFactory

        request = RequestFactory().get(path)
        request.user = MagicMock(is_authenticated=True)
        request.session = {"rol": rol}
        request._messages = FallbackStorage(request)
        return request

    def _patch_auth_jwt(self, rol_codigo, email="usuario@example.com"):
        fake_user = MagicMock(email=email)
        fake_token = {"role_code": rol_codigo}
        return patch(
            "usuarios.permissions.JWTAuthentication.authenticate",
            return_value=(fake_user, fake_token),
        )

    # --- Pantalla web de HU04-ST4 (panel_administracion_usuarios) ---

    @patch("usuarios.models.RolPermiso")
    def test_rol_restringido_no_accede_al_panel_de_administracion(self, mock_rol_permiso):
        from usuarios.views import panel_administracion_usuarios

        _mockear_matriz_real(mock_rol_permiso)

        for rol_restringido in ROLES_RESTRINGIDOS:
            with self.subTest(rol=rol_restringido):
                request = self._fake_request_sesion(rol_restringido)
                response = panel_administracion_usuarios(request)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.url, reverse("home"))

    @patch("usuarios.views.Rol")
    @patch("usuarios.views.Usuario")
    @patch("usuarios.models.RolPermiso")
    def test_administrador_si_accede_al_panel_de_administracion(self, mock_rol_permiso, mock_usuario, mock_rol):
        from usuarios.views import panel_administracion_usuarios

        _mockear_matriz_real(mock_rol_permiso)
        lista_vacia = MagicMock()
        lista_vacia.__iter__.return_value = iter([])
        lista_vacia.count.return_value = 0
        mock_usuario.objects.select_related.return_value.order_by.return_value = lista_vacia
        mock_rol.objects.filter.return_value.order_by.return_value = []

        request = self._fake_request_sesion("ADMINISTRADOR")
        with patch("usuarios.templatetags.rbac_tags.usuario_tiene_permiso") as mock_check_menu:
            mock_check_menu.side_effect = lambda rol, permiso: rol == "ADMINISTRADOR"
            response = panel_administracion_usuarios(request)

        self.assertEqual(response.status_code, 200)

    # --- Endpoint de API de HU04-ST5 (actualizar_rol_usuario_api) ---

    @patch("usuarios.views.cambiar_rol_usuario")
    @patch("usuarios.models.RolPermiso")
    def test_rol_restringido_no_puede_autoasignarse_administrador_via_api(self, mock_rol_permiso, mock_cambiar_rol):
        """
        El intento de escalamiento más directo: una cuenta con un rol
        restringido llama al endpoint de reasignación pidiendo
        'ADMINISTRADOR'. Debe rechazarse en la capa de autorización,
        antes de que la petición llegue siquiera a mirar el usuario o
        el rol destino — por eso se verifica que `cambiar_rol_usuario`
        nunca se invoca.
        """
        from django.test import RequestFactory
        from usuarios.views import actualizar_rol_usuario_api

        _mockear_matriz_real(mock_rol_permiso)

        for rol_restringido in ROLES_RESTRINGIDOS:
            with self.subTest(rol=rol_restringido):
                with self._patch_auth_jwt(rol_restringido):
                    request = RequestFactory().put(
                        "/api/users/cualquier-id/role",
                        data=json.dumps({"rol": "ADMINISTRADOR"}),
                        content_type="application/json",
                    )
                    response = actualizar_rol_usuario_api(request, user_id="cualquier-id")

                self.assertEqual(response.status_code, 403)

        mock_cambiar_rol.assert_not_called()

    @patch("usuarios.views.cambiar_rol_usuario")
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.Usuario")
    @patch("usuarios.models.RolPermiso")
    def test_administrador_si_puede_reasignar_roles_via_api(
        self, mock_rol_permiso, mock_usuario, mock_rol, mock_cambiar_rol
    ):
        from django.test import RequestFactory
        from usuarios.views import actualizar_rol_usuario_api

        _mockear_matriz_real(mock_rol_permiso)
        usuario_existente = MagicMock(id="u1", correo="otro@example.com")
        usuario_existente.rol.codigo = "COMPRADOR"
        mock_usuario.objects.filter.return_value.select_related.return_value.first.return_value = usuario_existente
        mock_usuario.objects.filter.return_value.first.return_value = MagicMock()
        mock_rol.objects.filter.return_value.first.return_value = MagicMock(codigo="COMPRADOR")
        mock_cambiar_rol.return_value = (usuario_existente, MagicMock(id=1))

        with self._patch_auth_jwt("ADMINISTRADOR"):
            request = RequestFactory().put(
                "/api/users/u1/role", data=json.dumps({"rol": "COMPRADOR"}), content_type="application/json"
            )
            response = actualizar_rol_usuario_api(request, user_id="u1")

        self.assertEqual(response.status_code, 200)
        mock_cambiar_rol.assert_called_once()

    @patch("usuarios.models.RolPermiso")
    def test_rol_falsificado_en_el_cuerpo_no_otorga_acceso(self, mock_rol_permiso):
        """
        Defensa en profundidad: la autorización depende exclusivamente
        del claim 'role_code' firmado dentro del JWT (resuelto por
        `permiso_requerido` vía `request.auth`), nunca de nada que
        venga en el cuerpo de la petición. Un cliente con un token de
        COMPRADOR no gana nada incluyendo datos adicionales en el JSON
        — el rechazo ocurre antes de que la vista siquiera lea el
        cuerpo de la petición.
        """
        from django.test import RequestFactory
        from usuarios.views import actualizar_rol_usuario_api

        _mockear_matriz_real(mock_rol_permiso)

        with self._patch_auth_jwt("COMPRADOR"):
            request = RequestFactory().put(
                "/api/users/u1/role",
                data=json.dumps({"rol": "ADMINISTRADOR", "role_code": "ADMINISTRADOR", "es_admin": True}),
                content_type="application/json",
            )
            response = actualizar_rol_usuario_api(request, user_id="u1")

        self.assertEqual(response.status_code, 403)

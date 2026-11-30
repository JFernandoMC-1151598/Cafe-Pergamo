"""Pruebas unitarias de autorregistro de usuarios, productores y compradores."""

import json

from unittest.mock import (
    MagicMock,
    patch,
)
from django.test import (
    Client,
    TestCase,
)
from django.urls import reverse
from supabase_auth.errors import AuthApiError
from usuarios.models import Usuario
from .base import _fake_auth_user, _fake_usuario_registrado


class RegistroAutorregistroRolesTests(TestCase):
    """
    Según CU10 del documento de Casos de Uso, una Asociación no se
    autorregistra: la crea el Administrador del Sistema junto con su
    propia cuenta administradora (RN02). Antes de este ajuste,
    `_ROLES_NO_AUTORREGISTRABLES` en registro_api() solo excluía a
    ADMINISTRADOR; ahora también excluye a ASOCIACION — el formulario
    público (templates/usuarios/registro.html) ya no ofrece esa opción,
    pero sin este rechazo en el backend cualquiera podría seguir
    autoasignándose el rol llamando directamente al endpoint.
    """

    def _cuerpo_valido(self, rol):
        return json.dumps({
            "correo": "nuevo@example.com",
            "contraseña": "ClaveSegura123",
            "nombres": "Ana",
            "apellidos": "Gómez",
            "tipo_documento": "CC",
            "numero_documento": "123456789",
            "rol": rol,
        })

    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    def test_asociacion_no_puede_autorregistrarse(self, mock_tipo_doc, mock_rol):
        from django.test import RequestFactory
        from usuarios.views import registro_api

        mock_tipo_doc.objects.filter.return_value.first.return_value = MagicMock(codigo="CC")
        mock_rol.objects.filter.return_value.first.return_value = MagicMock(codigo="ASOCIACION")

        request = RequestFactory().post(
            "/api/auth/register", data=self._cuerpo_valido("ASOCIACION"), content_type="application/json"
        )
        response = registro_api(request)

        self.assertEqual(response.status_code, 400)
        body = json.loads(response.content)
        self.assertIn("rol", body.get("campos", {}))

    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    def test_administrador_sigue_sin_poder_autorregistrarse(self, mock_tipo_doc, mock_rol):
        """Confirma que el ajuste no debilitó la restricción que ya existía para ADMINISTRADOR."""
        from django.test import RequestFactory
        from usuarios.views import registro_api

        mock_tipo_doc.objects.filter.return_value.first.return_value = MagicMock(codigo="CC")
        mock_rol.objects.filter.return_value.first.return_value = MagicMock(codigo="ADMINISTRADOR")

        request = RequestFactory().post(
            "/api/auth/register", data=self._cuerpo_valido("ADMINISTRADOR"), content_type="application/json"
        )
        response = registro_api(request)

        self.assertEqual(response.status_code, 400)
        body = json.loads(response.content)
        self.assertIn("rol", body.get("campos", {}))


class RegistroUsuarioApiTests(TestCase):
    """
    HU01-ST6 (SCRUM-63): pruebas unitarias e integrales del flujo de
    registro de usuarios (POST /api/auth/register, ver registro_api()).

    Cubre los criterios de aceptación de HU-01:
      - "Se valida que el correo sea único" -> duplicado en BD propia y
        duplicado detectado por Supabase Auth (condición de carrera).
      - "La contraseña se almacena cifrada" -> por diseño (ver docstring
        de usuarios/views.py) Django nunca guarda la contraseña: se
        reenvía únicamente a Supabase Auth, que la hashea con bcrypt.
        Se verifica aquí que (a) el modelo `Usuario` no tiene ningún
        campo de contraseña y (b) la respuesta de la API nunca la repite.
      - "Se confirma el registro" -> alta exitosa responde 201 con los
        datos reales leídos de vuelta desde `usuarios`.
      - Escenarios fallidos explícitos de la subtarea: correo duplicado,
        campos vacíos, contraseñas débiles.

    Se mockean `Rol`, `TipoDocumento`, `Usuario` y `get_supabase_client`
    porque los tres primeros son modelos `managed = False` (no existen
    en la base de datos de pruebas) y el cuarto es un servicio externo
    real (Supabase Auth) — mismo patrón que `AuthCredentialVerificationTests`
    y `RegistroAutorregistroRolesTests` en este mismo archivo.
    """

    def setUp(self):
        self.client = Client()
        self.url = reverse('api_registro')
        self.user_id = "22222222-2222-2222-2222-222222222222"

    def _cuerpo_valido(self, **overrides):
        """
        Payload con los MISMOS nombres de campo que envía el formulario
        real (templates/usuarios/registro.html + static/js/registro.js):
        first_name, last_name, email, phone, role, password — en inglés,
        salvo tipo_documento/numero_documento que sí van en español. Así
        la prueba ejercita de verdad la capa de alias (_ALIAS_CAMPO) que
        conecta el formulario HU01-ST2 con el endpoint HU01-ST3.
        """
        cuerpo = {
            "first_name": "Ana",
            "last_name": "Gómez",
            "email": "ana.gomez@example.com",
            "phone": "3101234567",
            "tipo_documento": "CC",
            "numero_documento": "123456789",
            "role": "PRODUCTOR",
            "password": "ClaveSegura123",
        }
        cuerpo.update(overrides)
        return json.dumps(cuerpo)

    def _mock_catalogos_validos(self, mock_tipo_doc, mock_rol, mock_usuario,
                                 tipo_documento_codigo="CC", rol_codigo="PRODUCTOR"):
        mock_tipo_doc.objects.filter.return_value.first.return_value = MagicMock(
            codigo=tipo_documento_codigo
        )
        mock_rol.objects.filter.return_value.first.return_value = MagicMock(codigo=rol_codigo)
        mock_usuario.objects.filter.return_value.exists.return_value = False

    # ------------------------------------------------------------------
    # Escenario exitoso — "alta de usuario correcta" / "se confirma el registro"
    # ------------------------------------------------------------------

    @patch("usuarios.views.get_supabase_client")
    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    def test_registro_exitoso_retorna_201_y_confirma_los_datos(
        self, mock_tipo_doc, mock_rol, mock_usuario, mock_get_client
    ):
        self._mock_catalogos_validos(mock_tipo_doc, mock_rol, mock_usuario)
        mock_get_client.return_value.auth.sign_up.return_value = MagicMock(
            user=_fake_auth_user(self.user_id, "ana.gomez@example.com"),
            session=MagicMock(),  # sesión ya activa: no requiere verificación de correo
        )
        mock_usuario.objects.select_related.return_value.get.return_value = (
            _fake_usuario_registrado(self.user_id, "ana.gomez@example.com")
        )

        response = self.client.post(self.url, data=self._cuerpo_valido(), content_type="application/json")

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["usuario"]["correo"], "ana.gomez@example.com")
        self.assertEqual(body["usuario"]["rol"], "PRODUCTOR")
        self.assertEqual(body["usuario"]["tipo_documento"], "CC")
        self.assertFalse(body["requiere_verificacion_correo"])

        # La contraseña viaja a Supabase (quien la hashea), nunca se guarda
        # ni se repite en la respuesta propia.
        mock_get_client.return_value.auth.sign_up.assert_called_once()
        payload_enviado = mock_get_client.return_value.auth.sign_up.call_args[0][0]
        self.assertEqual(payload_enviado["password"], "ClaveSegura123")
        self.assertNotIn("contraseña", body["usuario"])
        self.assertNotIn("password", body["usuario"])

    @patch("usuarios.views.get_supabase_client")
    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    def test_registro_exitoso_requiere_verificacion_si_supabase_no_da_sesion(
        self, mock_tipo_doc, mock_rol, mock_usuario, mock_get_client
    ):
        """Si Supabase exige confirmar el correo, sign_up() responde sin `session`."""
        self._mock_catalogos_validos(mock_tipo_doc, mock_rol, mock_usuario)
        mock_get_client.return_value.auth.sign_up.return_value = MagicMock(
            user=_fake_auth_user(self.user_id, "ana.gomez@example.com"),
            session=None,
        )
        mock_usuario.objects.select_related.return_value.get.return_value = (
            _fake_usuario_registrado(self.user_id, "ana.gomez@example.com")
        )

        response = self.client.post(self.url, data=self._cuerpo_valido(), content_type="application/json")

        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()["requiere_verificacion_correo"])

    @patch("usuarios.views.get_supabase_client")
    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    def test_registro_acepta_nombres_de_campo_canonicos_en_espanol(
        self, mock_tipo_doc, mock_rol, mock_usuario, mock_get_client
    ):
        """La API también debe aceptar los nombres de campo canónicos (correo, contraseña, nombres, apellidos, rol)."""
        self._mock_catalogos_validos(mock_tipo_doc, mock_rol, mock_usuario)
        mock_get_client.return_value.auth.sign_up.return_value = MagicMock(
            user=_fake_auth_user(self.user_id, "canonico@example.com"), session=MagicMock()
        )
        mock_usuario.objects.select_related.return_value.get.return_value = (
            _fake_usuario_registrado(self.user_id, "canonico@example.com")
        )

        cuerpo = json.dumps({
            "correo": "canonico@example.com",
            "contraseña": "ClaveSegura123",
            "nombres": "Ana",
            "apellidos": "Gómez",
            "tipo_documento": "CC",
            "numero_documento": "987654321",
            "rol": "PRODUCTOR",
        })
        response = self.client.post(self.url, data=cuerpo, content_type="application/json")
        self.assertEqual(response.status_code, 201)

    @patch("usuarios.views.get_supabase_client")
    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    def test_registro_alias_comercializador_se_mapea_a_productor(
        self, mock_tipo_doc, mock_rol, mock_usuario, mock_get_client
    ):
        """Compatibilidad hacia atrás: clientes que aún envíen "COMERCIALIZADOR" deben mapearse a PRODUCTOR."""
        self._mock_catalogos_validos(mock_tipo_doc, mock_rol, mock_usuario)
        mock_get_client.return_value.auth.sign_up.return_value = MagicMock(
            user=_fake_auth_user(self.user_id, "ana.gomez@example.com"), session=MagicMock()
        )
        mock_usuario.objects.select_related.return_value.get.return_value = (
            _fake_usuario_registrado(self.user_id, "ana.gomez@example.com")
        )

        response = self.client.post(
            self.url, data=self._cuerpo_valido(role="COMERCIALIZADOR"), content_type="application/json"
        )

        self.assertEqual(response.status_code, 201)
        # El código de rol consultado en el catálogo debió ser PRODUCTOR, no COMERCIALIZADOR.
        codigos_consultados = [
            llamada.kwargs.get("codigo") for llamada in mock_rol.objects.filter.call_args_list
        ]
        self.assertIn("PRODUCTOR", codigos_consultados)

    # ------------------------------------------------------------------
    # RNF04 — "La contraseña se almacena cifrada"
    # ------------------------------------------------------------------

    def test_modelo_usuario_no_tiene_campo_de_contrasena(self):
        """
        Guarda estructural del criterio de aceptación: Django nunca debe
        llegar a tener un campo propio para la contraseña en texto plano
        ni en ninguna otra forma — se delega por completo a Supabase Auth
        (ver docstring de HU01-ST4 en usuarios/views.py).
        """
        nombres_de_campos = {campo.name for campo in Usuario._meta.get_fields()}
        self.assertNotIn("contraseña", nombres_de_campos)
        self.assertNotIn("password", nombres_de_campos)
        self.assertNotIn("contrasena", nombres_de_campos)

    # ------------------------------------------------------------------
    # "Se valida que el correo sea único"
    # ------------------------------------------------------------------

    @patch("usuarios.views.get_supabase_client")
    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    def test_registro_correo_duplicado_en_bd_propia_retorna_409(
        self, mock_tipo_doc, mock_rol, mock_usuario, mock_get_client
    ):
        mock_tipo_doc.objects.filter.return_value.first.return_value = MagicMock(codigo="CC")
        mock_rol.objects.filter.return_value.first.return_value = MagicMock(codigo="PRODUCTOR")
        mock_usuario.objects.filter.return_value.exists.return_value = True  # correo ya registrado

        response = self.client.post(self.url, data=self._cuerpo_valido(), content_type="application/json")

        self.assertEqual(response.status_code, 409)
        self.assertIn("correo", response.json()["error"].lower())
        # No debe llamarse a Supabase si ya se detectó el duplicado localmente.
        mock_get_client.return_value.auth.sign_up.assert_not_called()

    @patch("usuarios.views.get_supabase_client")
    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    def test_registro_correo_duplicado_detectado_por_supabase_retorna_409(
        self, mock_tipo_doc, mock_rol, mock_usuario, mock_get_client
    ):
        """Condición de carrera: pasa la validación local pero Supabase Auth ya tiene ese correo."""
        self._mock_catalogos_validos(mock_tipo_doc, mock_rol, mock_usuario)
        mock_get_client.return_value.auth.sign_up.side_effect = AuthApiError(
            "User already registered", 422, "user_already_exists"
        )

        response = self.client.post(self.url, data=self._cuerpo_valido(), content_type="application/json")

        self.assertEqual(response.status_code, 409)
        self.assertIn("correo", response.json()["error"].lower())

    @patch("usuarios.views.get_supabase_client")
    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    def test_registro_numero_documento_duplicado_retorna_409(
        self, mock_tipo_doc, mock_rol, mock_usuario, mock_get_client
    ):
        mock_tipo_doc.objects.filter.return_value.first.return_value = MagicMock(codigo="CC")
        mock_rol.objects.filter.return_value.first.return_value = MagicMock(codigo="PRODUCTOR")
        # Primera llamada (correo): no existe. Segunda llamada (documento): sí existe.
        mock_usuario.objects.filter.return_value.exists.side_effect = [False, True]

        response = self.client.post(self.url, data=self._cuerpo_valido(), content_type="application/json")

        self.assertEqual(response.status_code, 409)
        self.assertIn("documento", response.json()["error"].lower())
        mock_get_client.return_value.auth.sign_up.assert_not_called()

    # ------------------------------------------------------------------
    # "Campos vacíos"
    # ------------------------------------------------------------------

    def test_registro_campo_faltante_retorna_400_con_detalle(self):
        """Falta `numero_documento`: debe rechazarse con 400 antes de tocar cualquier modelo o Supabase."""
        cuerpo = json.loads(self._cuerpo_valido())
        del cuerpo["numero_documento"]

        response = self.client.post(self.url, data=json.dumps(cuerpo), content_type="application/json")

        self.assertEqual(response.status_code, 400)
        self.assertIn("numero_documento", response.json()["campos"])
        self.assertNotIn("tipo_documento", response.json()["campos"])

    def test_registro_campos_vacios_en_blanco_retorna_400(self):
        """Campos presentes pero en blanco ("") deben tratarse igual que ausentes."""
        response = self.client.post(
            self.url,
            data=self._cuerpo_valido(first_name="", last_name="", email="", password=""),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 400)
        campos = response.json()["campos"]
        self.assertIn("nombres", campos)
        self.assertIn("apellidos", campos)
        self.assertIn("correo", campos)
        self.assertIn("contraseña", campos)

    def test_registro_cuerpo_completamente_vacio_retorna_400_con_todos_los_campos(self):
        response = self.client.post(self.url, data=json.dumps({}), content_type="application/json")

        self.assertEqual(response.status_code, 400)
        campos = response.json()["campos"]
        for campo_requerido in ("correo", "contraseña", "nombres", "apellidos", "tipo_documento", "numero_documento", "rol"):
            self.assertIn(campo_requerido, campos)

    def test_registro_cuerpo_no_es_json_valido_retorna_400(self):
        response = self.client.post(self.url, data="esto no es json", content_type="application/json")
        self.assertEqual(response.status_code, 400)

    def test_registro_cuerpo_json_no_es_un_objeto_retorna_400(self):
        response = self.client.post(self.url, data=json.dumps(["no", "es", "un", "objeto"]), content_type="application/json")
        self.assertEqual(response.status_code, 400)

    # ------------------------------------------------------------------
    # "Contraseñas débiles"
    # ------------------------------------------------------------------

    def test_registro_contrasena_corta_rechazada_localmente_retorna_400(self):
        """Política local orientativa: mínimo 6 caracteres (paso 3 de registro_api)."""
        response = self.client.post(
            self.url, data=self._cuerpo_valido(password="abc12"), content_type="application/json"
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("contraseña", response.json()["campos"])

    @patch("usuarios.views.get_supabase_client")
    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    def test_registro_contrasena_debil_segun_supabase_retorna_400(
        self, mock_tipo_doc, mock_rol, mock_usuario, mock_get_client
    ):
        """Cumple el mínimo local (6+) pero Supabase Auth la rechaza por su propia política de seguridad."""
        self._mock_catalogos_validos(mock_tipo_doc, mock_rol, mock_usuario)
        mock_get_client.return_value.auth.sign_up.side_effect = AuthApiError(
            "Password is too weak", 422, "weak_password"
        )

        response = self.client.post(
            self.url, data=self._cuerpo_valido(password="123456"), content_type="application/json"
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("contraseña", response.json()["campos"])

    # ------------------------------------------------------------------
    # Otras validaciones del flujo (formato, catálogos, método HTTP, disponibilidad)
    # ------------------------------------------------------------------

    def test_registro_correo_con_formato_invalido_retorna_400(self):
        response = self.client.post(
            self.url, data=self._cuerpo_valido(email="no-es-un-correo"), content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("correo", response.json()["campos"])

    def test_registro_telefono_con_formato_invalido_retorna_400(self):
        response = self.client.post(
            self.url, data=self._cuerpo_valido(phone="no-es-un-telefono"), content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("telefono", response.json()["campos"])

    @patch("usuarios.views.TipoDocumento")
    def test_registro_tipo_documento_inexistente_retorna_400(self, mock_tipo_doc):
        mock_tipo_doc.objects.filter.return_value.first.return_value = None

        response = self.client.post(
            self.url, data=self._cuerpo_valido(tipo_documento="XX"), content_type="application/json"
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("tipo_documento", response.json()["campos"])

    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    def test_registro_rol_inexistente_en_catalogo_retorna_400(self, mock_tipo_doc, mock_rol):
        mock_tipo_doc.objects.filter.return_value.first.return_value = MagicMock(codigo="CC")
        mock_rol.objects.filter.return_value.first.return_value = None

        response = self.client.post(
            self.url, data=self._cuerpo_valido(role="ROL_QUE_NO_EXISTE"), content_type="application/json"
        )

        self.assertEqual(response.status_code, 400)
        self.assertIn("rol", response.json()["campos"])

    def test_registro_metodo_get_no_permitido(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 405)

    @patch("usuarios.views.get_supabase_client")
    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    def test_registro_con_supabase_no_configurado_retorna_503(
        self, mock_tipo_doc, mock_rol, mock_usuario, mock_get_client
    ):
        """Si faltan SUPABASE_URL/SUPABASE_ANON_KEY, get_supabase_client() lanza RuntimeError (ver supabase_client.py)."""
        self._mock_catalogos_validos(mock_tipo_doc, mock_rol, mock_usuario)
        mock_get_client.side_effect = RuntimeError("Faltan credenciales de Supabase")

        response = self.client.post(self.url, data=self._cuerpo_valido(), content_type="application/json")

        self.assertEqual(response.status_code, 503)

    @patch("usuarios.views.get_supabase_client")
    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    def test_registro_trigger_de_supabase_no_sincronizo_perfil_retorna_500(
        self, mock_tipo_doc, mock_rol, mock_usuario, mock_get_client
    ):
        """
        Caso borde de HU01-ST5 (manejo de errores): el alta en auth.users
        se completó pero el trigger `on_auth_user_created` no alcanzó a
        crear la fila en `usuarios` (paso 10 de registro_api).
        """
        self._mock_catalogos_validos(mock_tipo_doc, mock_rol, mock_usuario)
        mock_get_client.return_value.auth.sign_up.return_value = MagicMock(
            user=_fake_auth_user(self.user_id, "ana.gomez@example.com"), session=MagicMock()
        )
        mock_usuario.DoesNotExist = Exception
        mock_usuario.objects.select_related.return_value.get.side_effect = mock_usuario.DoesNotExist

        response = self.client.post(self.url, data=self._cuerpo_valido(), content_type="application/json")

        self.assertEqual(response.status_code, 500)


class RegistroCompradorHU21Tests(TestCase):
    """
    HU21-ST6 (SCRUM-259): pruebas del flujo de registro de un Comprador.

    HU-21 "Registro comprador" no introduce un modelo, endpoint ni
    formulario nuevos: el registro de un Comprador ya se apoya por
    completo en la infraestructura genérica de HU01 (registro_api(), el
    catálogo de Rol, y templates/usuarios/registro.html, que ya ofrece
    "Comprador" como opción desde el formulario público). Lo que faltaba
    -- y que estas pruebas cubren -- era verificar explícitamente que ese
    flujo genérico funciona de punta a punta cuando el rol elegido es
    COMPRADOR, ya que RegistroUsuarioApiTests (HU01-ST6) solo ejercitaba
    el caso PRODUCTOR.

    Cubre los criterios de aceptación de HU-21:
      - "El registro debe ser exitoso."
      - "Debe incluir validación de datos básicos del comprador."
    """

    def setUp(self):
        self.client = Client()
        self.url = reverse('api_registro')
        self.user_id = "33333333-3333-3333-3333-333333333333"

    def _cuerpo_valido(self, **overrides):
        cuerpo = {
            "first_name": "Carlos",
            "last_name": "Rodríguez",
            "email": "carlos.rodriguez@example.com",
            "phone": "3109876543",
            "tipo_documento": "CC",
            "numero_documento": "555444333",
            "role": "COMPRADOR",
            "password": "ClaveSegura123",
        }
        cuerpo.update(overrides)
        return json.dumps(cuerpo)

    def _mock_catalogos_validos(self, mock_tipo_doc, mock_rol, mock_usuario,
                                 tipo_documento_codigo="CC", rol_codigo="COMPRADOR"):
        mock_tipo_doc.objects.filter.return_value.first.return_value = MagicMock(
            codigo=tipo_documento_codigo
        )
        mock_rol.objects.filter.return_value.first.return_value = MagicMock(codigo=rol_codigo)
        mock_usuario.objects.filter.return_value.exists.return_value = False

    # ------------------------------------------------------------------
    # "El registro debe ser exitoso"
    # ------------------------------------------------------------------

    @patch("usuarios.views.get_supabase_client")
    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    def test_comprador_se_registra_exitosamente_y_queda_identificado_con_su_rol(
        self, mock_tipo_doc, mock_rol, mock_usuario, mock_get_client
    ):
        self._mock_catalogos_validos(mock_tipo_doc, mock_rol, mock_usuario)
        mock_get_client.return_value.auth.sign_up.return_value = MagicMock(
            user=_fake_auth_user(self.user_id, "carlos.rodriguez@example.com"),
            session=MagicMock(),
        )
        mock_usuario.objects.select_related.return_value.get.return_value = (
            _fake_usuario_registrado(
                self.user_id, "carlos.rodriguez@example.com",
                nombres="Carlos", apellidos="Rodríguez",
                numero_documento="555444333", telefono="3109876543",
                rol_codigo="COMPRADOR",
            )
        )

        response = self.client.post(self.url, data=self._cuerpo_valido(), content_type="application/json")

        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["usuario"]["correo"], "carlos.rodriguez@example.com")
        self.assertEqual(body["usuario"]["rol"], "COMPRADOR")
        self.assertTrue(body["usuario"]["activo"])

        # El catálogo de roles sí se consultó pidiendo justo COMPRADOR,
        # no un alias ni otro código.
        codigos_consultados = [
            llamada.kwargs.get("codigo") for llamada in mock_rol.objects.filter.call_args_list
        ]
        self.assertIn("COMPRADOR", codigos_consultados)

    @patch("usuarios.views.get_supabase_client")
    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    def test_comprador_requiere_verificacion_de_correo_si_supabase_no_da_sesion(
        self, mock_tipo_doc, mock_rol, mock_usuario, mock_get_client
    ):
        self._mock_catalogos_validos(mock_tipo_doc, mock_rol, mock_usuario)
        mock_get_client.return_value.auth.sign_up.return_value = MagicMock(
            user=_fake_auth_user(self.user_id, "carlos.rodriguez@example.com"),
            session=None,
        )
        mock_usuario.objects.select_related.return_value.get.return_value = (
            _fake_usuario_registrado(
                self.user_id, "carlos.rodriguez@example.com", rol_codigo="COMPRADOR"
            )
        )

        response = self.client.post(self.url, data=self._cuerpo_valido(), content_type="application/json")

        self.assertEqual(response.status_code, 201)
        self.assertTrue(response.json()["requiere_verificacion_correo"])

    @patch("usuarios.views.get_supabase_client")
    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    def test_comprador_no_esta_en_la_lista_de_roles_no_autorregistrables(
        self, mock_tipo_doc, mock_rol, mock_usuario, mock_get_client
    ):
        """
        Guarda estructural: si alguna vez se agrega COMPRADOR a
        _ROLES_NO_AUTORREGISTRABLES por error, esta prueba debe fallar
        (hoy esa lista solo excluye ADMINISTRADOR y ASOCIACION, ver CU10).
        """
        self._mock_catalogos_validos(mock_tipo_doc, mock_rol, mock_usuario)
        mock_get_client.return_value.auth.sign_up.return_value = MagicMock(
            user=_fake_auth_user(self.user_id, "carlos.rodriguez@example.com"),
            session=MagicMock(),
        )
        mock_usuario.objects.select_related.return_value.get.return_value = (
            _fake_usuario_registrado(
                self.user_id, "carlos.rodriguez@example.com", rol_codigo="COMPRADOR"
            )
        )

        response = self.client.post(self.url, data=self._cuerpo_valido(), content_type="application/json")

        self.assertEqual(response.status_code, 201)

    # ------------------------------------------------------------------
    # "Debe incluir validación de datos básicos del comprador" -- se
    # reutiliza el mismo motor de validación de HU01-ST3; se confirma
    # aquí que también aplica cuando el rol elegido es COMPRADOR.
    # ------------------------------------------------------------------

    def test_comprador_con_campos_obligatorios_faltantes_retorna_400(self):
        cuerpo = json.loads(self._cuerpo_valido())
        del cuerpo["numero_documento"]

        response = self.client.post(self.url, data=json.dumps(cuerpo), content_type="application/json")

        self.assertEqual(response.status_code, 400)
        self.assertIn("numero_documento", response.json()["campos"])

    def test_comprador_con_correo_invalido_retorna_400(self):
        response = self.client.post(
            self.url, data=self._cuerpo_valido(email="no-es-un-correo"), content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("correo", response.json()["campos"])

    def test_comprador_con_contrasena_corta_retorna_400(self):
        response = self.client.post(
            self.url, data=self._cuerpo_valido(password="abc12"), content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("contraseña", response.json()["campos"])

    def test_comprador_con_telefono_invalido_retorna_400(self):
        response = self.client.post(
            self.url, data=self._cuerpo_valido(phone="no-es-un-telefono"), content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("telefono", response.json()["campos"])

    @patch("usuarios.views.get_supabase_client")
    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    def test_comprador_con_correo_ya_registrado_retorna_409(
        self, mock_tipo_doc, mock_rol, mock_usuario, mock_get_client
    ):
        mock_tipo_doc.objects.filter.return_value.first.return_value = MagicMock(codigo="CC")
        mock_rol.objects.filter.return_value.first.return_value = MagicMock(codigo="COMPRADOR")
        mock_usuario.objects.filter.return_value.exists.return_value = True

        response = self.client.post(self.url, data=self._cuerpo_valido(), content_type="application/json")

        self.assertEqual(response.status_code, 409)
        mock_get_client.return_value.auth.sign_up.assert_not_called()

    # ------------------------------------------------------------------
    # ST4 -- el formulario público ya ofrece "Comprador" como rol.
    # ------------------------------------------------------------------

    def test_formulario_de_registro_ofrece_la_opcion_comprador(self):
        """
        Blinda templates/usuarios/registro.html ante una futura edición
        accidental que quite la opción de Comprador del formulario.
        """
        response = self.client.get(reverse('registro'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="COMPRADOR"')
        self.assertContains(response, '>Comprador<')


class ProductorRegistroHU05Tests(TestCase):
    """Suite de pruebas para el registro y vinculación de productores en el formulario general (HU-05 / SCRUM-57)."""

    def setUp(self):
        self.client = Client()
        self.url_web = reverse('registro')
        self.url_api = reverse('api_registro')
        self.datos_validos = {
            "first_name": "Carlos Alberto",
            "last_name": "Pérez Mendoza",
            "email": "carlos.perez@cafepergamo.co",
            "phone": "3157891234",
            "tipo_documento": "CC",
            "numero_documento": "1090123456",
            "role": "PRODUCTOR",
            "password": "Pergamo2026*",
        }

    def test_scrum85_pantalla_registro_renderiza_opcion_productor_y_campos(self):
        """SCRUM-85: Verifica que la pantalla de registro incluya el rol productor, campos requeridos y mensaje contextual."""
        response = self.client.get(self.url_web)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "usuarios/registro.html")
        self.assertContains(response, 'value="PRODUCTOR"')
        self.assertContains(response, 'Productor / Comercializador')
        self.assertContains(response, 'id="productor-info"')
        self.assertContains(response, 'id="first_name"')
        self.assertContains(response, 'id="last_name"')
        self.assertContains(response, 'id="email"')
        self.assertContains(response, 'id="phone"')
        self.assertContains(response, 'id="tipo_documento"')
        self.assertContains(response, 'id="numero_documento"')

    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    @patch("usuarios.views.Usuario")
    def test_scrum83_rechazo_productor_duplicado_correo(self, mock_usuario, mock_tipo_doc, mock_rol):
        """SCRUM-83: Valida que no se permita registrar un productor con un correo ya existente (409 Conflict)."""
        mock_tipo = MagicMock()
        mock_tipo.codigo = "CC"
        mock_tipo_doc.objects.filter.return_value.first.return_value = mock_tipo

        mock_rol_obj = MagicMock()
        mock_rol_obj.codigo = "PRODUCTOR"
        mock_rol.objects.filter.return_value.first.return_value = mock_rol_obj

        mock_usuario.objects.filter.return_value.exists.return_value = True

        response = self.client.post(
            self.url_api,
            data=json.dumps(self.datos_validos),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 409)
        data = response.json()
        self.assertIn("error", data)
        self.assertIn("correo ya está registrado", str(data.get("error", "")).lower())

    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    @patch("usuarios.views.Usuario")
    def test_scrum83_rechazo_productor_duplicado_documento(self, mock_usuario, mock_tipo_doc, mock_rol):
        """SCRUM-83: Valida que no se permita duplicar productor con el mismo tipo y número de documento (409 Conflict)."""
        mock_tipo = MagicMock()
        mock_tipo.codigo = "CC"
        mock_tipo_doc.objects.filter.return_value.first.return_value = mock_tipo

        mock_rol_obj = MagicMock()
        mock_rol_obj.codigo = "PRODUCTOR"
        mock_rol.objects.filter.return_value.first.return_value = mock_rol_obj

        # El correo es nuevo (exists=False en primera llamada), pero el documento existe (exists=True en segunda)
        mock_usuario.objects.filter.return_value.exists.side_effect = [False, True]

        response = self.client.post(
            self.url_api,
            data=json.dumps(self.datos_validos),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 409)
        data = response.json()
        self.assertIn("error", data)
        self.assertTrue("tipo y número de documento" in str(data.get("error", "")))

    def test_scrum86_validacion_formato_telefono_invalido(self):
        """SCRUM-86: Valida que se rechace un formato de teléfono inválido (400 Bad Request)."""
        datos = dict(self.datos_validos)
        datos["phone"] = "telefono-invalido-abc"
        response = self.client.post(
            self.url_api,
            data=json.dumps(datos),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertIn("telefono", data.get("campos", {}))

    def test_scrum86_validacion_nombres_invalidos(self):
        """SCRUM-86: Valida que nombres con números o caracteres extraños sean rechazados."""
        datos = dict(self.datos_validos)
        datos["first_name"] = "Carlos123"
        response = self.client.post(
            self.url_api,
            data=json.dumps(datos),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertIn("nombres", data.get("campos", {}))

    def test_scrum86_validacion_contrasena_minima(self):
        """SCRUM-86: Valida que contraseñas menores a 6 caracteres sean rechazadas."""
        datos = dict(self.datos_validos)
        datos["password"] = "123"
        response = self.client.post(
            self.url_api,
            data=json.dumps(datos),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertIn("contraseña", data.get("campos", {}))

    @patch("usuarios.views.Rol")
    @patch("usuarios.views.TipoDocumento")
    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.get_supabase_client")
    def test_scrum84_registro_productor_exitoso_201(
        self, mock_get_supabase, mock_usuario_view, mock_tipo_doc_view, mock_rol_view
    ):
        """SCRUM-84: Verifica que el registro de productor retorne HTTP 201 Created con rol PRODUCTOR asignado."""
        mock_tipo = MagicMock()
        mock_tipo.codigo = "CC"
        mock_tipo_doc_view.objects.filter.return_value.first.return_value = mock_tipo

        mock_rol = MagicMock()
        mock_rol.codigo = "PRODUCTOR"
        mock_rol_view.objects.filter.return_value.first.return_value = mock_rol

        mock_user = MagicMock()
        mock_user.id = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        mock_auth_resp = MagicMock()
        mock_auth_resp.user = mock_user
        mock_auth_resp.session = None
        mock_get_supabase.return_value.auth.sign_up.return_value = mock_auth_resp

        fake_perfil = MagicMock()
        fake_perfil.id = mock_user.id
        fake_perfil.correo = self.datos_validos["email"]
        fake_perfil.nombres = self.datos_validos["first_name"]
        fake_perfil.apellidos = self.datos_validos["last_name"]
        fake_perfil.tipo_documento.codigo = "CC"
        fake_perfil.numero_documento = self.datos_validos["numero_documento"]
        fake_perfil.telefono = self.datos_validos["phone"]
        fake_perfil.rol.codigo = "PRODUCTOR"
        fake_perfil.activo = True
        fake_perfil.creado_en.isoformat.return_value = "2026-10-18T12:00:00"
        mock_usuario_view.objects.select_related.return_value.get.return_value = fake_perfil
        mock_usuario_view.objects.filter.return_value.exists.return_value = False

        response = self.client.post(
            self.url_api,
            data=json.dumps(self.datos_validos),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertIn("usuario", data)
        self.assertEqual(data["usuario"]["rol"], "PRODUCTOR")
        self.assertEqual(data["usuario"]["correo"], self.datos_validos["email"])


class RegistroDisenoDivididoTests(TestCase):
    """Rediseño visual del registro: mismo estilo del login, con logo UFPS y carrusel."""

    def setUp(self):
        self.client = Client()
        self.url = reverse('registro')

    def test_conserva_ids_y_campos_del_formulario(self):
        html = self.client.get(self.url).content.decode()
        for campo in (
            'first_name', 'last_name', 'email', 'phone', 'tipo_documento',
            'numero_documento', 'role', 'password', 'confirm_password',
        ):
            self.assertIn('id="%s"' % campo, html)
            self.assertIn('name="%s"' % campo, html)
        for fragmento in (
            'id="registroForm"', 'data-api-url="%s"' % reverse('api_registro'),
            'data-login-url="%s"' % reverse('login'), 'id="general-alert"',
            'id="general-alert-message"', 'id="productor-info"', 'id="email-feedback"',
            'id="confirm-password-feedback"', 'id="numero-documento-feedback"',
            'csrfmiddlewaretoken',
        ):
            self.assertIn(fragmento, html)

    def test_roles_publicos_siguen_siendo_productor_y_comprador(self):
        html = self.client.get(self.url).content.decode()
        self.assertIn('value="PRODUCTOR"', html)
        self.assertIn('value="COMPRADOR"', html)
        self.assertNotIn('value="ADMINISTRADOR"', html)

    def test_muestra_logo_ufps_y_carrusel(self):
        html = self.client.get(self.url).content.decode()
        self.assertIn('login-shell', html)
        self.assertIn('register-shell', html)
        self.assertIn('img/logo-ufps.png', html)
        self.assertIn('Universidad Francisco de Paula Santander (UFPS)', html)
        self.assertEqual(html.count('data-slide'), 4)
        self.assertIn('js/registro.js', html)
        self.assertIn('js/login_carousel.js', html)

    def test_enlaza_al_login(self):
        self.assertContains(self.client.get(self.url), reverse('login'))

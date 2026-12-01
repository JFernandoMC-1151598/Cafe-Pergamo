"""Pruebas unitarias de autenticación, JWT, bloqueo y persistencia de sesión."""

import json
import uuid

from unittest.mock import patch
from django.contrib.auth.models import User
from django.test import (
    Client,
    TestCase,
)
from django.urls import reverse
from django.utils import timezone
from supabase_auth.errors import AuthApiError
from .base import _fake_auth_user, _fake_perfil


class AuthCredentialVerificationTests(TestCase):
    """Pruebas de verificación de credenciales y seguridad RNF04."""

    def setUp(self):
        self.client = Client()
        self.login_url = reverse('login')
        self.api_login_url = reverse('api_auth_login')
        self.correo = "productor@cafepergamo.com"
        self.password = "Pergamo2026*Secure!"
        self.user_id = "11111111-1111-1111-1111-111111111111"

    def test_get_login_page(self):
        """Verifica que la página de login responda con código 200 y use la plantilla correspondiente."""
        response = self.client.get(self.login_url)
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "usuarios/login.html")

    def test_login_empty_fields_web(self):
        """Verifica que campos vacíos en el formulario web sean rechazados con mensaje de error."""
        response = self.client.post(self.login_url, {"email": "", "password": ""})
        self.assertEqual(response.status_code, 200)
        messages = list(response.context['messages'])
        self.assertTrue(any("obligatorios" in str(m) for m in messages))

    def test_login_empty_fields_api(self):
        """Verifica que el endpoint API rechace payloads con campos vacíos con código 400."""
        response = self.client.post(
            self.api_login_url,
            data=json.dumps({"email": "", "password": ""}),
            content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertIn("error", data)

    @patch("usuarios.views.get_supabase_client")
    def test_login_invalid_credentials_generic_error_web(self, mock_get_client):
        """Verifica el mensaje genérico contra enumeración de cuentas (seguridad) ante credenciales incorrectas."""
        mock_get_client.return_value.auth.sign_in_with_password.side_effect = AuthApiError(
            "Invalid login credentials", 400, "invalid_credentials"
        )
        response = self.client.post(self.login_url, {
            "email": self.correo,
            "password": "WrongPassword123!"
        })
        self.assertEqual(response.status_code, 200)
        messages = list(response.context['messages'])
        self.assertTrue(any("incorrectos" in str(m) for m in messages))

    @patch("usuarios.views.get_supabase_client")
    def test_login_invalid_credentials_api(self, mock_get_client):
        """Verifica que la API retorne 401 y mensaje genérico ante credenciales incorrectas."""
        mock_get_client.return_value.auth.sign_in_with_password.side_effect = AuthApiError(
            "Invalid login credentials", 400, "invalid_credentials"
        )
        response = self.client.post(
            self.api_login_url,
            data=json.dumps({"email": "inexistente@correo.com", "password": "DummyPassword"}),
            content_type="application/json"
        )
        self.assertEqual(response.status_code, 401)
        data = response.json()
        self.assertIn("error", data)

    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.get_supabase_client")
    def test_login_success_with_email_web(self, mock_get_client, mock_usuario_model):
        """Verifica autenticación exitosa contra Supabase y redirección, con sesión de Django sincronizada."""
        mock_get_client.return_value.auth.sign_in_with_password.return_value.user = _fake_auth_user(
            self.user_id, self.correo
        )
        mock_usuario_model.objects.select_related.return_value.get.return_value = _fake_perfil(
            self.user_id, self.correo
        )

        response = self.client.post(self.login_url, {
            "email": self.correo,
            "password": self.password
        })
        # Debe redirigir a 'home'.
        self.assertEqual(response.status_code, 302)
        # La fila "espejo" en auth_user queda identificada por el UUID de Supabase.
        django_user = User.objects.get(username=self.user_id)
        self.assertEqual(int(self.client.session['_auth_user_id']), django_user.pk)
        self.assertFalse(django_user.has_usable_password())
        self.assertEqual(self.client.session["rol"], "PRODUCTOR")

    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.get_supabase_client")
    def test_login_success_api(self, mock_get_client, mock_usuario_model):
        """Verifica autenticación exitosa mediante la API JSON retornando código 200."""
        mock_get_client.return_value.auth.sign_in_with_password.return_value.user = _fake_auth_user(
            self.user_id, self.correo
        )
        mock_usuario_model.objects.select_related.return_value.get.return_value = _fake_perfil(
            self.user_id, self.correo
        )

        response = self.client.post(
            self.api_login_url,
            data=json.dumps({"email": self.correo, "password": self.password}),
            content_type="application/json"
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data.get("status"), "success")
        self.assertEqual(data["user"]["correo"], self.correo)


class JwtSessionTokenGenerationTests(TestCase):
    """Pruebas para HU02-ST3: Generación de Tokens de Sesión (JWT) y Custom Claims."""

    def setUp(self):
        import jwt
        self.jwt = jwt
        self.client = Client()
        self.token_url = reverse('token_obtain_pair')
        self.token_refresh_url = reverse('token_refresh')

        self.username = "productor_jwt"
        self.email = "carlos.valdez@cafepergamo.com"
        self.password = "Pergamo2026*JWT!"
        self.user = User.objects.create_user(
            username=self.username,
            email=self.email,
            password=self.password,
            first_name="Carlos",
            last_name="Valdez"
        )

    def test_obtain_token_success_and_custom_claims(self):
        """Verifica emisión de access/refresh token y claims personalizados (role, email, full_name)."""
        from django.conf import settings
        response = self.client.post(
            self.token_url,
            data=json.dumps({"username": self.username, "password": self.password}),
            content_type="application/json"
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("access", data)
        self.assertIn("refresh", data)
        self.assertIn("user", data)
        self.assertEqual(data["user"]["email"], self.email)
        self.assertEqual(data["user"]["full_name"], "Carlos Valdez")

        # Decodificar el token para verificar claims del payload
        access_token = data["access"]
        payload = self.jwt.decode(
            access_token,
            settings.SECRET_KEY,
            algorithms=["HS256"],
            options={"verify_signature": True}
        )
        self.assertEqual(payload["email"], self.email)
        self.assertEqual(payload["full_name"], "Carlos Valdez")
        self.assertEqual(payload["username"], self.username)
        self.assertIn("role", payload)
        self.assertIn("exp", payload)

    def test_obtain_token_with_email_identifier(self):
        """Verifica que el endpoint acepte 'email' como identificador."""
        response = self.client.post(
            self.token_url,
            data=json.dumps({"email": self.email, "password": self.password}),
            content_type="application/json"
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("access", data)

    def test_refresh_token_lifecycle(self):
        """Verifica que el refresh token permita obtener un nuevo access token válido."""
        token_res = self.client.post(
            self.token_url,
            data=json.dumps({"username": self.username, "password": self.password}),
            content_type="application/json"
        )
        refresh_token = token_res.json()["refresh"]

        refresh_res = self.client.post(
            self.token_refresh_url,
            data=json.dumps({"refresh": refresh_token}),
            content_type="application/json"
        )
        self.assertEqual(refresh_res.status_code, 200)
        self.assertIn("access", refresh_res.json())

    def test_obtain_token_invalid_password(self):
        """Verifica código 401 si las credenciales son erróneas."""
        response = self.client.post(
            self.token_url,
            data=json.dumps({"username": self.username, "password": "BadPassword123"}),
            content_type="application/json"
        )
        self.assertEqual(response.status_code, 401)


class LogoutSessionTests(TestCase):
    """Pruebas para HU02-ST4: Cierre de Sesión (Logout Web y Revocación JWT)."""

    def setUp(self):
        self.client = Client()
        self.logout_url = reverse('logout')
        self.api_logout_url = reverse('api_auth_logout')
        self.token_url = reverse('token_obtain_pair')
        self.token_refresh_url = reverse('token_refresh')

        self.username = "test_logout_user"
        self.email = "logout_user@cafepergamo.com"
        self.password = "Pergamo2026*Logout!"
        self.user = User.objects.create_user(
            username=self.username,
            email=self.email,
            password=self.password
        )

    def test_web_logout_via_post_destroys_session(self):
        """Verifica que un POST a /logout/ destruya la sesión HTTP y redirija a login."""
        self.client.login(username=self.username, password=self.password)
        self.assertIn('_auth_user_id', self.client.session)

        response = self.client.post(self.logout_url)
        self.assertEqual(response.status_code, 302)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_web_logout_via_get_is_rejected_safely(self):
        """Verifica que una petición GET a /logout/ no cierre sesión (protección CSRF/RFC)."""
        self.client.login(username=self.username, password=self.password)
        response = self.client.get(self.logout_url)
        # Debe redirigir de forma segura sin destruir la sesión
        self.assertEqual(response.status_code, 302)
        self.assertIn('_auth_user_id', self.client.session)

    def test_api_logout_blacklists_jwt_refresh_token(self):
        """Verifica que el endpoint /api/auth/logout/ invalide el token de refresco en la lista negra."""
        # 1. Obtener tokens
        token_res = self.client.post(
            self.token_url,
            data=json.dumps({"username": self.username, "password": self.password}),
            content_type="application/json"
        )
        refresh_token = token_res.json()["refresh"]

        # 2. Enviar petición de logout revocando el refresh token
        logout_res = self.client.post(
            self.api_logout_url,
            data=json.dumps({"refresh": refresh_token}),
            content_type="application/json"
        )
        self.assertEqual(logout_res.status_code, 200)

        # 3. Comprobar que el refresh token ya no sirve para refrescar
        refresh_res = self.client.post(
            self.token_refresh_url,
            data=json.dumps({"refresh": refresh_token}),
            content_type="application/json"
        )
        self.assertEqual(refresh_res.status_code, 401)


class AccountLockoutSecurityTests(TestCase):
    """
    Pruebas automatizadas para SCRUM-79 / HU02-ST5: Control de intentos fallidos y bloqueo de cuenta.
    Valida RN03 (5 intentos consecutivos), EX-3 (Bloqueo temporal 15 min), RNF07 (Prevención de enumeración).
    """

    def setUp(self):
        from usuarios.models import RegistroIntentoLogin
        self.RegistroIntentoLogin = RegistroIntentoLogin
        self.client = Client()
        self.login_url = reverse('login')
        self.api_login_url = reverse('api_auth_login')
        self.token_url = reverse('token_obtain_pair')

        self.username = "bloqueo_user"
        self.email = "seguridad@cafepergamo.com"
        self.password = "Pergamo2026*SecureLock!"
        self.user = User.objects.create_user(
            username=self.username,
            email=self.email,
            password=self.password,
            first_name="Diana",
            last_name="Segura"
        )

    @patch("usuarios.views.get_supabase_client")
    def test_failed_attempt_increments_counter(self, mock_get_client):
        """1. Prueba que incrementa el contador ante cada contraseña errónea (RN03)."""
        mock_get_client.return_value.auth.sign_in_with_password.side_effect = AuthApiError(
            "Invalid login credentials", 400, "invalid_credentials"
        )
        # Realizar 3 intentos con contraseña errónea
        for i in range(1, 4):
            response = self.client.post(
                self.api_login_url,
                data=json.dumps({"email": self.email, "password": f"PasswordInvalido_{i}"}),
                content_type="application/json"
            )
            self.assertEqual(response.status_code, 401)

            # Verificar incremento progresivo en la base de datos
            registro = self.RegistroIntentoLogin.objects.get(identificador=self.username.lower())
            self.assertEqual(registro.failed_attempts, i)
            self.assertFalse(registro.is_locked)
            self.assertIsNone(registro.locked_until)

    @patch("usuarios.views.get_supabase_client")
    def test_account_lockout_on_consecutive_failures(self, mock_get_client):
        """2. Prueba que bloquea el acceso tras alcanzar el límite y rechaza el intento N+1 (EX-3)."""
        mock_get_client.return_value.auth.sign_in_with_password.side_effect = AuthApiError(
            "Invalid login credentials", 400, "invalid_credentials"
        )
        # Ejecutar 5 intentos fallidos consecutivos (límite configurado = 5)
        for i in range(1, 6):
            response = self.client.post(
                self.api_login_url,
                data=json.dumps({"email": self.email, "password": f"WrongPwd_{i}"}),
                content_type="application/json"
            )
            if i < 5:
                self.assertEqual(response.status_code, 401)
            else:
                # En el 5to fallo se activa el bloqueo
                self.assertEqual(response.status_code, 403)
                data = response.json()
                self.assertTrue(data.get("locked"))
                self.assertIn("demasiados intentos", data.get("error", ""))

        # Verificar estado del registro en base de datos
        registro = self.RegistroIntentoLogin.objects.get(identificador=self.username.lower())
        self.assertEqual(registro.failed_attempts, 5)
        self.assertTrue(registro.is_locked)
        self.assertIsNotNone(registro.locked_until)

        # Intento N+1 (intento 6): Incluso con la contraseña CORRECTA, debe ser rechazado por estar bloqueado
        response_n_plus_1 = self.client.post(
            self.api_login_url,
            data=json.dumps({"email": self.email, "password": self.password}),
            content_type="application/json"
        )
        self.assertEqual(response_n_plus_1.status_code, 403)
        data_n1 = response_n_plus_1.json()
        self.assertTrue(data_n1.get("locked"))
        self.assertIn("bloqueada temporalmente", data_n1.get("error", ""))

    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.get_supabase_client")
    def test_successful_login_resets_counter(self, mock_get_client, mock_usuario_model):
        """3. Prueba que reinicia el contador de fallos a 0 tras un inicio de sesión exitoso."""
        mock_get_client.return_value.auth.sign_in_with_password.side_effect = AuthApiError(
            "Invalid login credentials", 400, "invalid_credentials"
        )
        # Generar 3 intentos fallidos previos
        for i in range(3):
            self.client.post(
                self.api_login_url,
                data=json.dumps({"email": self.email, "password": "BadPassword"}),
                content_type="application/json"
            )

        registro = self.RegistroIntentoLogin.objects.get(identificador=self.username.lower())
        self.assertEqual(registro.failed_attempts, 3)

        # Inicio de sesión exitoso con credenciales correctas
        mock_get_client.return_value.auth.sign_in_with_password.side_effect = None
        mock_get_client.return_value.auth.sign_in_with_password.return_value.user = _fake_auth_user(
            str(self.user.id), self.email
        )
        mock_usuario_model.objects.select_related.return_value.get.return_value = _fake_perfil(
            str(self.user.id), self.email
        )
        response = self.client.post(
            self.api_login_url,
            data=json.dumps({"email": self.email, "password": self.password}),
            content_type="application/json"
        )
        self.assertEqual(response.status_code, 200)

        # Verificar reinicio del contador a 0
        registro.refresh_from_db()
        self.assertEqual(registro.failed_attempts, 0)
        self.assertIsNone(registro.locked_until)
        self.assertFalse(registro.is_locked)

    @patch("usuarios.views.get_supabase_client")
    def test_generic_error_response_prevents_enumeration_rnf07(self, mock_get_client):
        """4. Prueba que valida la respuesta de error genérica uniforme para prevenir enumeración (RNF07)."""
        mock_get_client.return_value.auth.sign_in_with_password.side_effect = AuthApiError(
            "Invalid login credentials", 400, "invalid_credentials"
        )
        # Caso A: Usuario existente con contraseña incorrecta
        res_existente = self.client.post(
            self.api_login_url,
            data=json.dumps({"email": self.email, "password": "ContraseñaEquivocada"}),
            content_type="application/json"
        )
        self.assertEqual(res_existente.status_code, 401)
        err_existente = res_existente.json().get("error")

        # Caso B: Usuario inexistente en la plataforma
        res_inexistente = self.client.post(
            self.api_login_url,
            data=json.dumps({"email": "no_existe_9876@cafepergamo.com", "password": "Password123"}),
            content_type="application/json"
        )
        self.assertEqual(res_inexistente.status_code, 401)
        err_inexistente = res_inexistente.json().get("error")

        # Ambos mensajes de error deben ser idénticos
        self.assertEqual(err_existente, err_inexistente)
        self.assertIn("incorrectos", err_existente)

    @patch("usuarios.views.get_supabase_client")
    def test_supabase_unknown_error_returns_503(self, mock_get_client):
        """Si Supabase responde un error de transporte inesperado (AuthUnknownError), retorna 503."""
        from supabase_auth.errors import AuthUnknownError
        mock_get_client.return_value.auth.sign_in_with_password.side_effect = AuthUnknownError(
            "403 Forbidden", ValueError("proxy")
        )
        res = self.client.post(
            self.api_login_url,
            data=json.dumps({"email": self.email, "password": self.password}),
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 503)

    def test_jwt_endpoint_account_lockout(self):
        """5. Prueba que el endpoint de tokens JWT (/api/auth/token/) bloquea el acceso tras 5 fallos."""
        # 5 intentos fallidos en el endpoint JWT
        for i in range(5):
            res = self.client.post(
                self.token_url,
                data=json.dumps({"username": self.username, "password": "WrongPassword"}),
                content_type="application/json"
            )
            self.assertEqual(res.status_code, 401)

        # Intento posterior: cuenta bloqueada
        res_blocked = self.client.post(
            self.token_url,
            data=json.dumps({"username": self.username, "password": self.password}),
            content_type="application/json"
        )
        self.assertEqual(res_blocked.status_code, 401)
        data = res_blocked.json()
        self.assertIn("bloqueada temporalmente", str(data))

    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.get_supabase_client")
    def test_lockout_cooloff_automatic_expiration(self, mock_get_client, mock_usuario_model):
        """6. Prueba que la cuenta se desbloquea automáticamente cuando el período de bloqueo expira."""
        from django.utils import timezone
        from datetime import timedelta

        mock_get_client.return_value.auth.sign_in_with_password.return_value.user = _fake_auth_user(
            str(self.user.id), self.email
        )
        mock_usuario_model.objects.select_related.return_value.get.return_value = _fake_perfil(
            str(self.user.id), self.email
        )

        # Simular una cuenta bloqueada cuyo tiempo de bloqueo ya expiró (en el pasado)
        registro, _ = self.RegistroIntentoLogin.objects.get_or_create(
            identificador=self.username.lower(),
            defaults={"user": self.user}
        )
        registro.failed_attempts = 5
        registro.locked_until = timezone.now() - timedelta(minutes=1)
        registro.save()

        # Al intentar iniciar sesión con credenciales correctas, el cooloff expiró y debe permitir entrar
        response = self.client.post(
            self.api_login_url,
            data=json.dumps({"email": self.email, "password": self.password}),
            content_type="application/json"
        )
        self.assertEqual(response.status_code, 200)

        registro.refresh_from_db()
        self.assertEqual(registro.failed_attempts, 0)
        self.assertIsNone(registro.locked_until)
        self.assertFalse(registro.is_locked)


class RoleCodeJwtClaimTests(TestCase):
    """
    Pruebas para HU04-ST2 (SCRUM-108), parte 1: el JWT debe incluir el
    claim 'role_code' (código estable del rol), además del 'role' ya
    existente (nombre de presentación) de HU02-ST3.
    """

    def setUp(self):
        self.client = Client()
        self.token_url = reverse('token_obtain_pair')
        self.username = "admin_rbac"
        self.email = "admin.rbac@cafepergamo.com"
        self.password = "Pergamo2026*Rbac!"
        self.user = User.objects.create_user(
            username=self.username,
            email=self.email,
            password=self.password,
        )

    @patch("usuarios.models.Usuario")
    @patch("django.db.connection.introspection.table_names")
    def test_token_incluye_role_code_del_perfil(self, mock_table_names, mock_usuario_model):
        """El claim 'role_code' debe tomar el código del rol del perfil de negocio."""
        mock_table_names.return_value = ["usuarios"]
        perfil = _fake_perfil(self.user.id, self.email, rol_codigo="ADMINISTRADOR")
        # obtener_rol_usuario() (HU02-ST3) también lee perfil.rol.nombre para
        # el claim 'role' de presentación; sin fijarlo queda como un
        # MagicMock no serializable y rompe la codificación del JWT.
        perfil.rol.nombre = "Administrador"
        mock_usuario_model.objects.filter.return_value.select_related.return_value.first.return_value = perfil

        response = self.client.post(
            self.token_url,
            data=json.dumps({"email": self.email, "password": self.password}),
            content_type="application/json"
        )
        self.assertEqual(response.status_code, 200)

        import jwt
        from django.conf import settings
        payload = jwt.decode(
            response.json()["access"],
            settings.SECRET_KEY,
            algorithms=["HS256"],
            options={"verify_signature": True}
        )
        self.assertEqual(payload["role_code"], "ADMINISTRADOR")
        # El claim original de HU02-ST3 sigue intacto.
        self.assertIn("role", payload)

    def test_token_sin_perfil_de_negocio_no_rompe_y_deja_role_code_vacio(self):
        """
        Sin perfil Usuario resoluble (tabla no sincronizada o usuario sin
        perfil), el claim debe quedar vacío en vez de romper la emisión
        del token — igual de "fail-closed" que el resto del sistema.
        """
        response = self.client.post(
            self.token_url,
            data=json.dumps({"email": self.email, "password": self.password}),
            content_type="application/json"
        )
        self.assertEqual(response.status_code, 200)

        import jwt
        from django.conf import settings
        payload = jwt.decode(
            response.json()["access"],
            settings.SECRET_KEY,
            algorithms=["HS256"],
            options={"verify_signature": True}
        )
        self.assertEqual(payload.get("role_code"), "")


class SessionSecurityAndPersistenceTests(TestCase):
    """
    Pruebas automatizadas de QA y Seguridad para HU02-ST6:
    Seguridad de sesión y persistencia.

    Matriz de Cobertura de Criterios:
    1. Acceso a rutas privadas sin token válido:
       - Rechazo 401 si no hay cabecera Authorization en API protegida.
       - Rechazo 401 con esquema de autenticación distinto a Bearer.
       - Rechazo 401 con token malformado o payload ilegible.
       - Rechazo 401 con token firmado con clave secreta errónea / firma alterada.
       - Rechazo 403 Forbidden cuando el token es válido pero el rol carece del permiso RBAC.
       - Redirección 302 a login al intentar acceder a pantalla web protegida sin sesión.
       - Redirección 302 a home al acceder a pantalla web protegida con rol sin permisos.

    2. Caducidad del token (Expiration):
       - Access token con timestamp 'exp' vencido rechazado con 401.
       - Refresh token con timestamp 'exp' vencido rechazado con 401 ('token_not_valid').
       - Verificación de cumplimiento de tiempos de vida de tokens (ACCESS_TOKEN_LIFETIME = 60 min,
         REFRESH_TOKEN_LIFETIME = 1 día, BLACKLIST_AFTER_ROTATION = True).

    3. Cierre de sesión y persistencia:
       - Cierre de sesión web vía POST /logout/ destruye sesión de Django, limpia cookies
         e impide el acceso posterior a rutas protegidas.
       - Cierre de sesión web vía GET es rechazado de forma segura preservando la sesión (anti-CSRF).
       - Cierre de sesión API vía POST /api/auth/logout/ registra el refresh token en la
         lista negra (BlacklistedToken) e impide volver a refrescar tokens con él.
       - Persistencia de sesión web: verificación de expiración con y sin remember_me.

    4. Respuesta ante credenciales erróneas:
       - Contraseña incorrecta en POST /api/auth/login/ retorna 401 con mensaje genérico y sin tokens.
       - Correo inexistente en POST /api/auth/login/ retorna 401 con respuesta genérica idéntica (anti-enumeración RNF07).
       - Intentos fallidos incrementan progresivamente el registro de persistencia (RegistroIntentoLogin).
       - Quinto intento fallido activa el bloqueo temporal de cuenta (403 con 'locked': True).
       - Solicitud de login con campos vacíos retorna 400 Bad Request sin consultar backend.
    """

    def setUp(self):
        import jwt
        self.jwt = jwt
        self.client = Client()

        # URLs
        self.login_url = reverse("login")
        self.logout_url = reverse("logout")
        self.api_login_url = reverse("api_auth_login")
        self.api_logout_url = reverse("api_auth_logout")
        self.token_obtain_url = reverse("token_obtain_pair")
        self.token_refresh_url = reverse("token_refresh")
        self.admin_usuarios_url = reverse("admin_usuarios")
        self.test_user_id = "11111111-2222-3333-4444-555555555555"
        self.api_role_url = reverse("api_actualizar_rol_usuario", kwargs={"user_id": self.test_user_id})

        # Usuario de prueba en auth_user
        self.username = "seguridad_qa_user"
        self.email = "seguridad.qa@cafepergamo.com"
        self.password = "Pergamo2026*QA_Secure!"
        self.django_user = User.objects.create_user(
            username=self.username,
            email=self.email,
            password=self.password,
            first_name="Validador",
            last_name="Seguridad",
        )

    # --------------------------------------------------------------------------
    # 1. Rutas privadas sin token válido
    # --------------------------------------------------------------------------

    def test_private_api_route_without_authorization_header_returns_401(self):
        """Verifica que invocar una API protegida sin header Authorization devuelva 401 Unauthorized."""
        response = self.client.put(
            self.api_role_url,
            data=json.dumps({"rol": "ADMINISTRADOR"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json().get("error"),
            "Se requiere un token de autenticación válido.",
        )

    def test_private_api_route_with_non_bearer_scheme_returns_401(self):
        """Verifica que un esquema de autenticación no soportado (ej. Basic o Token) sea rechazado con 401."""
        response = self.client.put(
            self.api_role_url,
            data=json.dumps({"rol": "ADMINISTRADOR"}),
            content_type="application/json",
            HTTP_AUTHORIZATION="Basic dXNlcm5hbWU6cGFzc3dvcmQ=",
        )
        self.assertEqual(response.status_code, 401)

    def test_private_api_route_with_malformed_token_returns_401(self):
        """Verifica que un token JWT sintácticamente corrupto o truncado sea rechazado con 401."""
        response = self.client.put(
            self.api_role_url,
            data=json.dumps({"rol": "ADMINISTRADOR"}),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer token.malformado.invalido123",
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json().get("error"),
            "Se requiere un token de autenticación válido.",
        )

    def test_private_api_route_with_tampered_signature_returns_401(self):
        """Verifica que un token firmado con una clave secreta ilegítima sea rechazado con 401."""
        import time
        payload = {
            "token_type": "access",
            "user_id": str(self.django_user.id),
            "role_code": "ADMINISTRADOR",
            "exp": int(time.time()) + 3600,
            "iat": int(time.time()),
            "jti": str(uuid.uuid4()),
        }
        tampered_token = self.jwt.encode(payload, "clave-secreta-totalmente-falsa", algorithm="HS256")
        response = self.client.put(
            self.api_role_url,
            data=json.dumps({"rol": "ADMINISTRADOR"}),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {tampered_token}",
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json().get("error"),
            "Se requiere un token de autenticación válido.",
        )

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=False)
    def test_private_api_route_with_valid_token_lacking_rbac_permission_returns_403(self, mock_rbac):
        """Verifica que un token legítimo cuyo rol no posee el permiso exigido retorne 403 Forbidden."""
        from rest_framework_simplejwt.tokens import AccessToken
        token = AccessToken.for_user(self.django_user)
        token["role_code"] = "PRODUCTOR"
        response = self.client.put(
            self.api_role_url,
            data=json.dumps({"rol": "ADMINISTRADOR"}),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {str(token)}",
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            response.json().get("error"),
            "No tiene permiso para acceder a este recurso.",
        )

    def test_private_web_route_without_session_redirects_to_login(self):
        """Verifica que acceder a una vista web protegida sin sesión activa redirija al login con ?next=."""
        response = self.client.get(self.admin_usuarios_url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(self.login_url, response.url)
        self.assertIn(f"next={self.admin_usuarios_url}", response.url)

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=False)
    def test_private_web_route_with_session_lacking_permission_redirects_to_home(self, mock_rbac):
        """Verifica que una sesión activa sin el permiso RBAC sea redirigida a home (RNF21)."""
        self.client.force_login(self.django_user)
        session = self.client.session
        session["rol"] = "PRODUCTOR"
        session.save()

        response = self.client.get(self.admin_usuarios_url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("home"))

    # --------------------------------------------------------------------------
    # 2. Caducidad del token (Expiration)
    # --------------------------------------------------------------------------

    def test_expired_access_token_rejected_on_private_route_returns_401(self):
        """Verifica que un access token expirado sea rechazado inmediatamente con 401 en rutas privadas."""
        import time
        from django.conf import settings
        payload = {
            "token_type": "access",
            "user_id": str(self.django_user.id),
            "role_code": "ADMINISTRADOR",
            "exp": int(time.time()) - 3600,  # Expiró hace 1 hora
            "iat": int(time.time()) - 7200,
            "jti": str(uuid.uuid4()),
        }
        expired_token = self.jwt.encode(payload, settings.SECRET_KEY, algorithm="HS256")
        response = self.client.put(
            self.api_role_url,
            data=json.dumps({"rol": "ADMINISTRADOR"}),
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Bearer {expired_token}",
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json().get("error"),
            "Se requiere un token de autenticación válido.",
        )

    def test_expired_refresh_token_rejected_on_token_refresh_returns_401(self):
        """Verifica que un refresh token expirado sea rechazado con 401 ('token_not_valid') al intentar refrescar."""
        import time
        from django.conf import settings
        payload = {
            "token_type": "refresh",
            "user_id": str(self.django_user.id),
            "exp": int(time.time()) - 3600,  # Expiró hace 1 hora
            "iat": int(time.time()) - 7200,
            "jti": str(uuid.uuid4()),
        }
        expired_refresh = self.jwt.encode(payload, settings.SECRET_KEY, algorithm="HS256")
        response = self.client.post(
            self.token_refresh_url,
            data=json.dumps({"refresh": expired_refresh}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)
        data = response.json()
        self.assertEqual(data.get("code"), "token_not_valid")

    def test_jwt_lifetime_settings_compliance(self):
        """Verifica que la configuración de SimpleJWT cumpla las directivas de seguridad del sistema."""
        from datetime import timedelta
        from django.conf import settings
        simple_jwt = settings.SIMPLE_JWT

        self.assertEqual(simple_jwt["ACCESS_TOKEN_LIFETIME"], timedelta(minutes=60))
        self.assertEqual(simple_jwt["REFRESH_TOKEN_LIFETIME"], timedelta(days=1))
        self.assertTrue(simple_jwt["BLACKLIST_AFTER_ROTATION"])
        self.assertIn("Bearer", simple_jwt["AUTH_HEADER_TYPES"])

    # --------------------------------------------------------------------------
    # 3. Cierre de sesión y persistencia
    # --------------------------------------------------------------------------

    def test_web_logout_destroys_session_and_cleans_cookie(self):
        """Verifica que POST /logout/ destruya la sesión, borre la cookie e impida acceder a rutas privadas."""
        from django.conf import settings
        self.client.force_login(self.django_user)
        session = self.client.session
        session["rol"] = "ADMINISTRADOR"
        session.save()
        self.assertIn("_auth_user_id", self.client.session)

        response = self.client.post(self.logout_url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.login_url)

        # La sesión queda destruida
        self.assertNotIn("_auth_user_id", self.client.session)

        # La cookie de sesión se elimina o marca para expirar
        cookie = response.cookies.get(settings.SESSION_COOKIE_NAME)
        if cookie:
            self.assertEqual(cookie.value, "")

        # Petición posterior a ruta privada es rechazada y redirigida a login
        protected_response = self.client.get(self.admin_usuarios_url)
        self.assertEqual(protected_response.status_code, 302)
        self.assertIn(self.login_url, protected_response.url)

    def test_web_logout_via_get_is_rejected_safely(self):
        """Verifica que una petición GET a /logout/ no cierre la sesión (protección contra ataques CSRF)."""
        self.client.force_login(self.django_user)
        response = self.client.get(self.logout_url)
        self.assertEqual(response.status_code, 302)
        # La sesión permanece intacta
        self.assertIn("_auth_user_id", self.client.session)

    def test_api_logout_blacklists_refresh_token_preventing_reuse(self):
        """Verifica que el logout por API persista el refresh token en la lista negra e impida reusarlo."""
        from rest_framework_simplejwt.tokens import RefreshToken
        from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken

        refresh = RefreshToken.for_user(self.django_user)
        logout_res = self.client.post(
            self.api_logout_url,
            data=json.dumps({"refresh": str(refresh)}),
            content_type="application/json",
        )
        self.assertEqual(logout_res.status_code, 200)
        self.assertEqual(logout_res.json().get("status"), "success")

        # El token queda registrado en la lista negra
        self.assertTrue(
            BlacklistedToken.objects.filter(token__token=str(refresh)).exists()
        )

        # Intentar refrescar tokens con el refresh token revocado es rechazado
        refresh_res = self.client.post(
            self.token_refresh_url,
            data=json.dumps({"refresh": str(refresh)}),
            content_type="application/json",
        )
        self.assertEqual(refresh_res.status_code, 401)
        self.assertEqual(refresh_res.json().get("code"), "token_not_valid")

    @patch("usuarios.views.Usuario")
    @patch("usuarios.views.get_supabase_client")
    def test_session_persistence_remember_me_policies(self, mock_get_client, mock_usuario):
        """Verifica la persistencia de sesión: 2 semanas con remember_me, o borrado al cerrar navegador sin él."""
        mock_get_client.return_value.auth.sign_in_with_password.return_value.user = _fake_auth_user(
            str(self.django_user.id), self.email
        )
        mock_usuario.objects.select_related.return_value.get.return_value = _fake_perfil(
            str(self.django_user.id), self.email, rol_codigo="ADMINISTRADOR"
        )

        # Caso A: con remember_me activado
        client_remember = Client()
        res_remember = client_remember.post(self.login_url, {
            "email": self.email,
            "password": self.password,
            "remember_me": "on",
        })
        self.assertEqual(res_remember.status_code, 302)
        self.assertEqual(client_remember.session.get_expiry_age(), 1209600)

        # Caso B: sin remember_me (cierre de navegador)
        client_normal = Client()
        res_normal = client_normal.post(self.login_url, {
            "email": self.email,
            "password": self.password,
        })
        self.assertEqual(res_normal.status_code, 302)
        self.assertTrue(client_normal.session.get_expire_at_browser_close())

    # --------------------------------------------------------------------------
    # 4. Respuesta ante credenciales erróneas
    # --------------------------------------------------------------------------

    @patch("usuarios.views.get_supabase_client")
    def test_login_wrong_password_returns_401_generic_error_and_no_token(self, mock_get_client):
        """Verifica que una contraseña incorrecta devuelva 401 con mensaje genérico y sin emitir tokens."""
        mock_get_client.return_value.auth.sign_in_with_password.side_effect = AuthApiError(
            "Invalid login credentials", 400, "invalid_credentials"
        )
        response = self.client.post(
            self.api_login_url,
            data=json.dumps({"email": self.email, "password": "WrongPassword123!"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)
        data = response.json()
        self.assertEqual(
            data.get("error"),
            "Correo electrónico o contraseña incorrectos. Por favor verifique sus datos.",
        )
        self.assertNotIn("access", data)
        self.assertNotIn("refresh", data)
        self.assertNotIn("_auth_user_id", self.client.session)

    @patch("usuarios.views.get_supabase_client")
    def test_login_nonexistent_email_returns_identical_generic_error_rnf07(self, mock_get_client):
        """Verifica que un correo inexistente retorne el mensaje idéntico para evitar enumeración (RNF07)."""
        mock_get_client.return_value.auth.sign_in_with_password.side_effect = AuthApiError(
            "Invalid login credentials", 400, "invalid_credentials"
        )
        res_pwd = self.client.post(
            self.api_login_url,
            data=json.dumps({"email": self.email, "password": "BadPassword!"}),
            content_type="application/json",
        )
        res_email = self.client.post(
            self.api_login_url,
            data=json.dumps({"email": "inexistente.total.999@cafepergamo.com", "password": "AnyPassword123!"}),
            content_type="application/json",
        )
        self.assertEqual(res_pwd.status_code, 401)
        self.assertEqual(res_email.status_code, 401)
        self.assertEqual(res_pwd.json()["error"], res_email.json()["error"])
        self.assertIn("incorrectos", res_pwd.json()["error"])

    @patch("usuarios.views.get_supabase_client")
    def test_login_failed_attempts_increment_persistence_and_trigger_lockout(self, mock_get_client):
        """Verifica que intentos fallidos incrementen el registro y al 5to intento se bloquee la cuenta (RN03/EX-3)."""
        from usuarios.models import RegistroIntentoLogin
        mock_get_client.return_value.auth.sign_in_with_password.side_effect = AuthApiError(
            "Invalid login credentials", 400, "invalid_credentials"
        )
        target_email = "lockout.qa@cafepergamo.com"

        for i in range(1, 5):
            res = self.client.post(
                self.api_login_url,
                data=json.dumps({"email": target_email, "password": f"BadPassword_{i}"}),
                content_type="application/json",
            )
            self.assertEqual(res.status_code, 401)
            reg = RegistroIntentoLogin.objects.get(identificador=target_email.lower())
            self.assertEqual(reg.failed_attempts, i)
            self.assertFalse(reg.is_locked)

        # 5to intento consecutivo debe activar el bloqueo
        res_lock = self.client.post(
            self.api_login_url,
            data=json.dumps({"email": target_email, "password": "BadPassword_5"}),
            content_type="application/json",
        )
        self.assertEqual(res_lock.status_code, 403)
        data_lock = res_lock.json()
        self.assertTrue(data_lock.get("locked"))
        self.assertIn("demasiados intentos", data_lock.get("error", ""))

        reg = RegistroIntentoLogin.objects.get(identificador=target_email.lower())
        self.assertEqual(reg.failed_attempts, 5)
        self.assertTrue(reg.is_locked)

    def test_login_empty_credentials_returns_400(self):
        """Verifica que omitir credenciales sea rechazado con 400 Bad Request."""
        res_empty_email = self.client.post(
            self.api_login_url,
            data=json.dumps({"email": "", "password": self.password}),
            content_type="application/json",
        )
        self.assertEqual(res_empty_email.status_code, 400)
        self.assertIn("obligatorios", res_empty_email.json().get("error", ""))

        res_empty_password = self.client.post(
            self.api_login_url,
            data=json.dumps({"email": self.email, "password": ""}),
            content_type="application/json",
        )
        self.assertEqual(res_empty_password.status_code, 400)
        self.assertIn("obligatorios", res_empty_password.json().get("error", ""))


class LoginDisenoDivididoTests(TestCase):
    """Rediseño visual del login: la estructura nueva conserva los ganchos del formulario."""

    def setUp(self):
        self.client = Client()
        self.url = reverse('login')

    def test_conserva_ids_y_acciones_del_formulario(self):
        html = self.client.get(self.url).content.decode()
        for fragmento in (
            'id="loginForm"', 'id="email"', 'name="email"', 'id="password"',
            'name="password"', 'id="togglePasswordBtn"', 'id="togglePasswordIcon"',
            'id="remember_me"', 'id="submitLoginBtn"', 'id="general-alert"',
            'id="email-feedback"', 'id="password-feedback"', 'csrfmiddlewaretoken',
        ):
            self.assertIn(fragmento, html)
        self.assertIn(reverse('recuperar_contrasena'), html)
        self.assertIn(reverse('registro'), html)

    def test_muestra_diseno_dividido_con_carrusel_y_logo(self):
        html = self.client.get(self.url).content.decode()
        self.assertIn('login-shell', html)
        self.assertIn('data-login-carousel', html)
        self.assertEqual(html.count('data-slide'), 4)
        self.assertIn('data-carousel-prev', html)
        self.assertIn('data-carousel-next', html)
        self.assertIn('img/logo-ufps.png', html)
        self.assertIn('js/login_carousel.js', html)

    def test_no_ofrece_login_social_inexistente(self):
        html = self.client.get(self.url).content.decode().lower()
        for proveedor in ('google', 'facebook', 'apple'):
            self.assertNotIn('continuar con ' + proveedor, html)

    def test_conserva_el_correo_al_fallar_el_envio(self):
        response = self.client.post(self.url, {"email": "alguien@ejemplo.com", "password": ""})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'value="alguien@ejemplo.com"')

    def test_escapa_el_correo_reinyectado(self):
        response = self.client.post(self.url, {"email": '"><script>alert(1)</script>', "password": ""})
        self.assertNotContains(response, '<script>alert(1)</script>')

    def test_recursos_estaticos_del_carrusel_existen(self):
        from django.contrib.staticfiles import finders
        for ruta in (
            'js/login_carousel.js', 'js/login.js', 'img/hero-coffee.jpg',
            'img/card-finca.jpg', 'img/card-catalogo.jpg', 'img/card-trazabilidad.jpg',
        ):
            self.assertIsNotNone(finders.find(ruta), ruta)

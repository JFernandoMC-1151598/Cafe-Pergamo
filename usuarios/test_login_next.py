"""El login solo vuelve a rutas de este sitio: un `next` externo no puede usarse como redirección abierta."""
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import TestCase
from django.urls import reverse


class LoginNextSeguroTests(TestCase):
    def _iniciar_sesion(self, next_url):
        uid = uuid.uuid4()
        usuario = SimpleNamespace(
            id=uid, activo=True, correo="p@x.co", nombres="Pablo", apellidos="P",
            rol=SimpleNamespace(codigo="PRODUCTOR"),
        )
        cliente = MagicMock()
        cliente.auth.sign_in_with_password.return_value = SimpleNamespace(user=SimpleNamespace(id=uid))
        modelo = MagicMock()
        modelo.DoesNotExist = type("DoesNotExist", (Exception,), {})
        modelo.objects.select_related.return_value.get.return_value = usuario
        with patch("usuarios.views.get_supabase_client", return_value=cliente), \
                patch("usuarios.views.Usuario", modelo):
            return self.client.post(
                f"{reverse('login')}?next={next_url}",
                {"email": "p@x.co", "password": "Clave-Segura-123"},
            )

    def test_vuelve_a_una_ruta_del_mismo_sitio(self):
        resp = self._iniciar_sesion("/fincas/invitaciones/")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, "/fincas/invitaciones/")

    def test_un_next_externo_se_ignora(self):
        for externo in ("https://sitio-malicioso.example/robo", "//sitio-malicioso.example/robo"):
            with self.subTest(next=externo):
                self.client.logout()
                resp = self._iniciar_sesion(externo)
                self.assertEqual(resp.status_code, 302)
                self.assertNotIn("malicioso", resp.url)

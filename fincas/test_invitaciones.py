"""
Invitaciones de una asociación a un productor: la afiliación solo existe si el productor acepta,
la invitación vence, se avisa por correo y nadie puede responder una invitación ajena.
"""
import uuid
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.core import mail
from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from .models import AfiliacionAsociacion, InvitacionAsociacion
from .services import (
    aceptar_invitacion_asociacion,
    asociaciones_del_productor,
    cancelar_invitacion_asociacion,
    crear_invitacion_asociacion,
    expirar_invitaciones_vencidas,
    ids_productores_afiliados,
    listar_invitaciones_de_asociacion,
    listar_invitaciones_pendientes_productor,
    obtener_invitacion_por_token,
    rechazar_invitacion_asociacion,
    retirar_productor_de_asociacion,
)
from .tests import _iniciar_sesion_con_rol, _iniciar_sesion_productor


def _perfil(rol="PRODUCTOR", activo=True, pid=None, correo="prod@x.co"):
    return SimpleNamespace(
        id=pid or uuid.uuid4(), rol=SimpleNamespace(codigo=rol), activo=activo,
        correo=correo, nombres="Pablo", apellidos="Productor",
    )


def _enlace(token):
    return f"http://testserver/fincas/invitaciones/enlace/{token}/"


class _Base(TestCase):
    def setUp(self):
        self.client = Client()
        self.asociacion = uuid.uuid4()
        self.productor = _perfil(correo="pablo@x.co")

    def _invitar(self, perfil=None, asociacion=None, **kw):
        perfil = perfil or self.productor
        with patch("fincas.services.resolver_usuario_por_correo", return_value=perfil):
            return crear_invitacion_asociacion(
                asociacion_id=asociacion or self.asociacion,
                correo_productor=perfil.correo,
                construir_enlace=_enlace,
                **kw,
            )


class CrearInvitacionTests(_Base):
    def test_crea_una_invitacion_pendiente_con_vigencia_y_token_aleatorio(self):
        invitacion, enviado = self._invitar()
        self.assertTrue(enviado)
        self.assertEqual(invitacion.estado, InvitacionAsociacion.Estado.PENDIENTE)
        self.assertEqual(invitacion.productor_id, self.productor.id)
        self.assertGreaterEqual(len(invitacion.token), 32)
        self.assertAlmostEqual(
            (invitacion.vence_en - timezone.now()).total_seconds(), 7 * 86400, delta=120
        )

    def test_los_tokens_no_se_repiten(self):
        otro = _perfil(correo="otro@x.co")
        a, _ = self._invitar()
        b, _ = self._invitar(perfil=otro)
        self.assertNotEqual(a.token, b.token)

    def test_enviar_la_invitacion_no_afilia_al_productor(self):
        self._invitar()
        self.assertEqual(ids_productores_afiliados(self.asociacion), [])
        self.assertEqual(AfiliacionAsociacion.objects.count(), 0)

    def test_envia_un_correo_con_el_enlace_y_sin_datos_sensibles(self):
        invitacion, _ = self._invitar()
        self.assertEqual(len(mail.outbox), 1)
        correo = mail.outbox[0]
        self.assertEqual(correo.to, ["pablo@x.co"])
        self.assertIn(_enlace(invitacion.token), correo.body)
        self.assertIn("Aceptar o Rechazar", correo.body)
        self.assertIn("Pablo Productor", correo.body)

    def test_si_el_correo_falla_la_invitacion_igual_queda_creada(self):
        with patch("fincas.services.send_mail", side_effect=OSError("smtp caído")):
            invitacion, enviado = self._invitar()
        self.assertFalse(enviado)
        self.assertTrue(InvitacionAsociacion.objects.filter(pk=invitacion.pk).exists())
        self.assertEqual(len(listar_invitaciones_pendientes_productor(self.productor.id)), 1)

    def test_rechaza_correos_invalidos(self):
        casos = {
            "vacío": ("", None),
            "no existe": ("x@x.co", None),
            "no es productor": ("c@x.co", _perfil(rol="COMPRADOR")),
            "inactivo": ("i@x.co", _perfil(activo=False)),
            "la propia asociación": ("s@x.co", _perfil(pid=self.asociacion)),
        }
        for nombre, (correo, perfil) in casos.items():
            with self.subTest(caso=nombre), patch(
                "fincas.services.resolver_usuario_por_correo", return_value=perfil
            ):
                with self.assertRaises(ValidationError):
                    crear_invitacion_asociacion(asociacion_id=self.asociacion, correo_productor=correo)
        self.assertEqual(InvitacionAsociacion.objects.count(), 0)
        self.assertEqual(len(mail.outbox), 0)

    def test_no_invita_a_quien_ya_esta_afiliado(self):
        AfiliacionAsociacion.objects.create(asociacion_id=self.asociacion, productor_id=self.productor.id)
        with self.assertRaises(ValidationError):
            self._invitar()

    def test_no_permite_dos_invitaciones_pendientes_al_mismo_productor(self):
        self._invitar()
        with self.assertRaises(ValidationError):
            self._invitar()
        self.assertEqual(InvitacionAsociacion.objects.count(), 1)

    def test_dos_asociaciones_pueden_invitar_al_mismo_productor(self):
        self._invitar()
        self._invitar(asociacion=uuid.uuid4())
        self.assertEqual(InvitacionAsociacion.objects.count(), 2)

    def test_se_puede_reinvitar_tras_cancelar_o_rechazar(self):
        inv, _ = self._invitar()
        cancelar_invitacion_asociacion(invitacion_id=inv.pk, asociacion_id=self.asociacion)
        inv2, _ = self._invitar()
        rechazar_invitacion_asociacion(invitacion_id=inv2.pk, productor_id=self.productor.id)
        self._invitar()
        self.assertEqual(InvitacionAsociacion.objects.count(), 3)

    def test_una_invitacion_vencida_no_bloquea_una_nueva(self):
        inv, _ = self._invitar()
        InvitacionAsociacion.objects.filter(pk=inv.pk).update(vence_en=timezone.now() - timedelta(minutes=1))
        nueva, _ = self._invitar()
        inv.refresh_from_db()
        self.assertEqual(inv.estado, InvitacionAsociacion.Estado.EXPIRADA)
        self.assertEqual(nueva.estado, InvitacionAsociacion.Estado.PENDIENTE)


class ResponderInvitacionTests(_Base):
    def test_aceptar_crea_la_afiliacion(self):
        inv, _ = self._invitar()
        aceptar_invitacion_asociacion(invitacion_id=inv.pk, productor_id=self.productor.id)
        inv.refresh_from_db()
        self.assertEqual(inv.estado, InvitacionAsociacion.Estado.ACEPTADA)
        self.assertIsNotNone(inv.respondido_en)
        self.assertEqual(ids_productores_afiliados(self.asociacion), [self.productor.id])

    def test_aceptar_reactiva_a_quien_se_habia_retirado(self):
        AfiliacionAsociacion.objects.create(asociacion_id=self.asociacion, productor_id=self.productor.id)
        retirar_productor_de_asociacion(asociacion_id=self.asociacion, productor_id=self.productor.id)
        inv, _ = self._invitar()
        aceptar_invitacion_asociacion(invitacion_id=inv.pk, productor_id=self.productor.id)
        self.assertEqual(ids_productores_afiliados(self.asociacion), [self.productor.id])
        self.assertEqual(AfiliacionAsociacion.objects.count(), 1)

    def test_rechazar_no_afilia(self):
        inv, _ = self._invitar()
        rechazar_invitacion_asociacion(invitacion_id=inv.pk, productor_id=self.productor.id)
        inv.refresh_from_db()
        self.assertEqual(inv.estado, InvitacionAsociacion.Estado.RECHAZADA)
        self.assertEqual(ids_productores_afiliados(self.asociacion), [])

    def test_otro_productor_no_puede_responder_una_invitacion_ajena(self):
        inv, _ = self._invitar()
        intruso = uuid.uuid4()
        for accion in (aceptar_invitacion_asociacion, rechazar_invitacion_asociacion):
            with self.subTest(accion=accion.__name__), self.assertRaises(ValidationError):
                accion(invitacion_id=inv.pk, productor_id=intruso)
        inv.refresh_from_db()
        self.assertEqual(inv.estado, InvitacionAsociacion.Estado.PENDIENTE)
        self.assertEqual(AfiliacionAsociacion.objects.count(), 0)

    def test_no_se_puede_aceptar_dos_veces_ni_tras_rechazar(self):
        inv, _ = self._invitar()
        aceptar_invitacion_asociacion(invitacion_id=inv.pk, productor_id=self.productor.id)
        for accion in (aceptar_invitacion_asociacion, rechazar_invitacion_asociacion):
            with self.subTest(accion=accion.__name__), self.assertRaises(ValidationError):
                accion(invitacion_id=inv.pk, productor_id=self.productor.id)

    def test_una_invitacion_vencida_no_se_puede_aceptar(self):
        inv, _ = self._invitar()
        InvitacionAsociacion.objects.filter(pk=inv.pk).update(vence_en=timezone.now() - timedelta(seconds=1))
        with self.assertRaises(ValidationError):
            aceptar_invitacion_asociacion(invitacion_id=inv.pk, productor_id=self.productor.id)
        inv.refresh_from_db()
        self.assertEqual(inv.estado, InvitacionAsociacion.Estado.EXPIRADA)
        self.assertEqual(AfiliacionAsociacion.objects.count(), 0)

    def test_una_invitacion_cancelada_no_se_puede_aceptar(self):
        inv, _ = self._invitar()
        cancelar_invitacion_asociacion(invitacion_id=inv.pk, asociacion_id=self.asociacion)
        with self.assertRaises(ValidationError):
            aceptar_invitacion_asociacion(invitacion_id=inv.pk, productor_id=self.productor.id)
        self.assertEqual(AfiliacionAsociacion.objects.count(), 0)

    def test_otra_asociacion_no_puede_cancelar_una_invitacion_ajena(self):
        inv, _ = self._invitar()
        with self.assertRaises(ValidationError):
            cancelar_invitacion_asociacion(invitacion_id=inv.pk, asociacion_id=uuid.uuid4())
        inv.refresh_from_db()
        self.assertEqual(inv.estado, InvitacionAsociacion.Estado.PENDIENTE)

    def test_solo_se_cancela_lo_pendiente(self):
        inv, _ = self._invitar()
        aceptar_invitacion_asociacion(invitacion_id=inv.pk, productor_id=self.productor.id)
        with self.assertRaises(ValidationError):
            cancelar_invitacion_asociacion(invitacion_id=inv.pk, asociacion_id=self.asociacion)


class ConsultasInvitacionTests(_Base):
    def test_expirar_marca_solo_las_vencidas(self):
        vigente, _ = self._invitar()
        vencida, _ = self._invitar(perfil=_perfil(correo="v@x.co"))
        InvitacionAsociacion.objects.filter(pk=vencida.pk).update(vence_en=timezone.now() - timedelta(days=1))
        self.assertEqual(expirar_invitaciones_vencidas(), 1)
        vigente.refresh_from_db()
        self.assertEqual(vigente.estado, InvitacionAsociacion.Estado.PENDIENTE)

    def test_listados_de_asociacion_y_de_productor(self):
        inv, _ = self._invitar()
        otra, _ = self._invitar(perfil=_perfil(correo="b@x.co"))
        rechazar_invitacion_asociacion(invitacion_id=otra.pk, productor_id=otra.productor_id)
        listado = listar_invitaciones_de_asociacion(self.asociacion)
        self.assertEqual([f["id"] for f in listado["pendientes"]], [inv.pk])
        self.assertEqual([f["id"] for f in listado["historial"]], [otra.pk])
        self.assertEqual(listado["historial"][0]["estado_texto"], "Rechazada")
        self.assertEqual(len(listar_invitaciones_pendientes_productor(self.productor.id)), 1)
        self.assertEqual(listar_invitaciones_pendientes_productor(uuid.uuid4()), [])

    def test_otra_asociacion_no_ve_las_invitaciones_ajenas(self):
        self._invitar()
        self.assertEqual(listar_invitaciones_de_asociacion(uuid.uuid4()),
                         {"pendientes": [], "historial": []})

    def test_obtener_por_token(self):
        inv, _ = self._invitar()
        self.assertEqual(obtener_invitacion_por_token(inv.token).pk, inv.pk)
        self.assertIsNone(obtener_invitacion_por_token("no-existe"))
        self.assertIsNone(obtener_invitacion_por_token(""))

    def test_asociaciones_del_productor(self):
        inv, _ = self._invitar()
        aceptar_invitacion_asociacion(invitacion_id=inv.pk, productor_id=self.productor.id)
        filas = asociaciones_del_productor(self.productor.id)
        self.assertEqual([f["asociacion_id"] for f in filas], [str(self.asociacion)])


class InvitacionesWebTests(_Base):
    def _como_asociacion(self, usuario_id=None):
        _iniciar_sesion_con_rol(self.client, "ASOCIACION", usuario_id=usuario_id or self.asociacion)

    def _como_productor(self, usuario_id=None):
        _iniciar_sesion_productor(self.client, usuario_id=usuario_id or self.productor.id)

    # --- La asociación invita --------------------------------------------------
    def test_la_asociacion_invita_desde_el_panel_y_se_envia_el_correo(self):
        self._como_asociacion()
        with patch("fincas.services.resolver_usuario_por_correo", return_value=self.productor):
            resp = self.client.post(reverse("invitar_productor"), {"correo": "pablo@x.co"})
        self.assertRedirects(resp, reverse("panel_asociacion"), fetch_redirect_response=False)
        inv = InvitacionAsociacion.objects.get()
        self.assertEqual(inv.asociacion_id, self.asociacion)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(f"http://testserver{reverse('invitacion_enlace', args=[inv.token])}", mail.outbox[0].body)
        self.assertEqual(ids_productores_afiliados(self.asociacion), [])

    def test_si_falla_el_correo_la_pantalla_lo_avisa(self):
        self._como_asociacion()
        with patch("fincas.services.resolver_usuario_por_correo", return_value=self.productor), \
                patch("fincas.services.send_mail", side_effect=OSError("caído")):
            resp = self.client.post(reverse("invitar_productor"), {"correo": "pablo@x.co"}, follow=True)
        self.assertEqual(InvitacionAsociacion.objects.count(), 1)
        self.assertContains(resp, "no pudimos enviar el correo")

    def test_correo_invalido_muestra_el_error_y_no_crea_nada(self):
        self._como_asociacion()
        with patch("fincas.services.resolver_usuario_por_correo", return_value=None):
            resp = self.client.post(reverse("invitar_productor"), {"correo": "nadie@x.co"}, follow=True)
        self.assertContains(resp, "No hay un productor activo registrado con ese correo.")
        self.assertEqual(InvitacionAsociacion.objects.count(), 0)

    def test_el_panel_muestra_pendientes_con_opcion_de_cancelar(self):
        inv, _ = self._invitar()
        self._como_asociacion()
        resp = self.client.get(reverse("panel_asociacion"))
        self.assertContains(resp, "Invitaciones pendientes")
        self.assertContains(resp, "pablo@x.co")
        self.assertContains(resp, reverse("cancelar_invitacion", args=[inv.pk]))

    def test_la_asociacion_cancela_su_invitacion(self):
        inv, _ = self._invitar()
        self._como_asociacion()
        self.client.post(reverse("cancelar_invitacion", args=[inv.pk]))
        inv.refresh_from_db()
        self.assertEqual(inv.estado, InvitacionAsociacion.Estado.CANCELADA)

    def test_otra_asociacion_no_puede_cancelar(self):
        inv, _ = self._invitar()
        self._como_asociacion(usuario_id=uuid.uuid4())
        self.client.post(reverse("cancelar_invitacion", args=[inv.pk]))
        inv.refresh_from_db()
        self.assertEqual(inv.estado, InvitacionAsociacion.Estado.PENDIENTE)

    def test_get_no_cambia_nada(self):
        inv, _ = self._invitar()
        self._como_asociacion()
        self.client.get(reverse("cancelar_invitacion", args=[inv.pk]))
        self.client.get(reverse("invitar_productor"))
        inv.refresh_from_db()
        self.assertEqual(inv.estado, InvitacionAsociacion.Estado.PENDIENTE)
        self.assertEqual(InvitacionAsociacion.objects.count(), 1)

    # --- El productor decide -----------------------------------------------------
    def test_el_productor_ve_sus_invitaciones(self):
        inv, _ = self._invitar()
        self._como_productor()
        resp = self.client.get(reverse("mis_invitaciones"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Invitaciones por responder")
        self.assertContains(resp, reverse("responder_invitacion", args=[inv.pk]))

    def test_el_productor_acepta(self):
        inv, _ = self._invitar()
        self._como_productor()
        resp = self.client.post(reverse("responder_invitacion", args=[inv.pk]), {"accion": "aceptar"})
        self.assertRedirects(resp, reverse("mis_invitaciones"), fetch_redirect_response=False)
        self.assertEqual(ids_productores_afiliados(self.asociacion), [self.productor.id])

    def test_el_productor_rechaza(self):
        inv, _ = self._invitar()
        self._como_productor()
        self.client.post(reverse("responder_invitacion", args=[inv.pk]), {"accion": "rechazar"})
        self.assertEqual(ids_productores_afiliados(self.asociacion), [])
        inv.refresh_from_db()
        self.assertEqual(inv.estado, InvitacionAsociacion.Estado.RECHAZADA)

    def test_accion_desconocida_o_get_no_hacen_nada(self):
        inv, _ = self._invitar()
        self._como_productor()
        self.client.post(reverse("responder_invitacion", args=[inv.pk]), {"accion": "otra"})
        self.client.get(reverse("responder_invitacion", args=[inv.pk]))
        inv.refresh_from_db()
        self.assertEqual(inv.estado, InvitacionAsociacion.Estado.PENDIENTE)

    def test_otro_productor_no_puede_responder_la_invitacion(self):
        inv, _ = self._invitar()
        self._como_productor(usuario_id=uuid.uuid4())
        self.client.post(reverse("responder_invitacion", args=[inv.pk]), {"accion": "aceptar"})
        self.assertEqual(AfiliacionAsociacion.objects.count(), 0)

    def test_una_asociacion_no_puede_aceptar_invitaciones(self):
        inv, _ = self._invitar()
        self._como_asociacion(usuario_id=self.productor.id)
        self.client.post(reverse("responder_invitacion", args=[inv.pk]), {"accion": "aceptar"})
        self.assertEqual(AfiliacionAsociacion.objects.count(), 0)

    def test_un_comprador_no_ve_las_invitaciones(self):
        _iniciar_sesion_con_rol(self.client, "COMPRADOR")
        self.assertEqual(self.client.get(reverse("mis_invitaciones")).status_code, 302)

    def test_el_productor_sale_de_la_asociacion(self):
        inv, _ = self._invitar()
        aceptar_invitacion_asociacion(invitacion_id=inv.pk, productor_id=self.productor.id)
        self._como_productor()
        resp = self.client.get(reverse("mis_invitaciones"))
        self.assertContains(resp, "Asociaciones a las que perteneces")
        self.client.post(reverse("salir_de_asociacion", args=[self.asociacion]))
        self.assertEqual(ids_productores_afiliados(self.asociacion), [])

    def test_salir_de_una_asociacion_ajena_no_hace_nada(self):
        otra = uuid.uuid4()
        AfiliacionAsociacion.objects.create(asociacion_id=otra, productor_id=uuid.uuid4())
        self._como_productor()
        self.client.post(reverse("salir_de_asociacion", args=[otra]))
        self.assertEqual(AfiliacionAsociacion.objects.filter(activo=True).count(), 1)

    def test_mis_fincas_avisa_de_invitaciones_pendientes(self):
        self._invitar()
        self._como_productor()
        resp = self.client.get(reverse("mis_fincas"))
        self.assertContains(resp, "aviso-invitaciones")
        self.assertContains(resp, "invitación de asociación pendiente")

    def test_mis_fincas_sin_invitaciones_no_muestra_aviso(self):
        self._como_productor()
        self.assertNotContains(self.client.get(reverse("mis_fincas")), "aviso-invitaciones")

    # --- Enlace del correo -------------------------------------------------------
    def test_el_enlace_sin_sesion_pide_iniciar_sesion_y_vuelve(self):
        inv, _ = self._invitar()
        url = reverse("invitacion_enlace", args=[inv.token])
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, f"{reverse('login')}?next={url}")

    def test_el_enlace_lleva_al_productor_invitado_a_sus_invitaciones(self):
        inv, _ = self._invitar()
        self._como_productor()
        resp = self.client.get(reverse("invitacion_enlace", args=[inv.token]))
        self.assertRedirects(resp, reverse("mis_invitaciones"), fetch_redirect_response=False)

    def test_el_enlace_abierto_por_otra_cuenta_no_revela_ni_cambia_nada(self):
        inv, _ = self._invitar()
        self._como_productor(usuario_id=uuid.uuid4())
        resp = self.client.get(reverse("invitacion_enlace", args=[inv.token]), follow=True)
        self.assertContains(resp, "no existe o no fue enviada a tu cuenta")
        self.assertNotContains(resp, "pablo@x.co")
        inv.refresh_from_db()
        self.assertEqual(inv.estado, InvitacionAsociacion.Estado.PENDIENTE)

    def test_un_token_inexistente_se_trata_igual_que_uno_ajeno(self):
        self._como_productor()
        resp = self.client.get(reverse("invitacion_enlace", args=["token-inventado"]), follow=True)
        self.assertContains(resp, "no existe o no fue enviada a tu cuenta")

    def test_abrir_el_enlace_no_acepta_la_invitacion(self):
        inv, _ = self._invitar()
        self._como_productor()
        self.client.get(reverse("invitacion_enlace", args=[inv.token]))
        self.assertEqual(AfiliacionAsociacion.objects.count(), 0)

    # --- Navegación ------------------------------------------------------------
    def test_menu_ofrece_asociaciones_solo_al_productor(self):
        self._como_productor()
        self.assertContains(self.client.get(reverse("mis_fincas")), reverse("mis_invitaciones"))
        self.client.logout()
        self._como_asociacion()
        self.assertNotContains(self.client.get(reverse("panel_asociacion")), reverse("mis_invitaciones"))

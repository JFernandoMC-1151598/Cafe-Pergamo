"""Pruebas unitarias de Negociación, Ventas e Historial Comercial (HU-23, HU-24, HU-25)."""

import json
import uuid

from datetime import date
from decimal import Decimal
from unittest.mock import patch
from django.core.exceptions import ValidationError
from django.db.models.deletion import ProtectedError
from django.test import (
    Client,
    TestCase,
)
from django.urls import reverse
from django.utils import timezone
from fincas.models import (
    AvanceNegociacion,
    Cosecha,
    Finca,
    HistorialEstadoLote,
    Lote,
    ManifestacionInteres,
    Municipio,
    NegociacionLote,
    VentaLote,
)
from fincas.services import (
    obtener_negociacion_manifestacion,
    registrar_avance_negociacion,
    registrar_venta_lote,
    obtener_venta_lote,
    listar_ventas_productor,
    listar_compras_comprador,
    obtener_historial_comercial_lote,
)
from catalogos.models import (
    ProcesoBeneficio,
    VariedadCafe,
)
from .base import (
    _RbacWebTestMixin,
    _iniciar_sesion_productor,
    _iniciar_sesion_comprador,
    _EntornoAvanceNegociacion,
)


class AvanceNegociacionHU23ST4Tests(_EntornoAvanceNegociacion, TestCase):
    """HU23-ST4 (SCRUM-271): reglas de negocio y estados del avance."""

    def setUp(self):
        self.preparar_entorno()

    def _assert_error(self, campo, **extra):
        with self.assertRaises(ValidationError) as ctx:
            self.registrar(**extra)
        self.assertIn(campo, ctx.exception.message_dict)
        self.assertEqual(AvanceNegociacion.objects.count(), 0)
        return ctx.exception.message_dict[campo][0]

    def test_estado_por_defecto_es_abierta_y_guarda_fecha_de_registro(self):
        resultado = self.registrar()
        avance = AvanceNegociacion.objects.get(pk=resultado["id"])
        self.assertEqual(avance.estado, "ABIERTA")
        self.assertIsNotNone(avance.creado_en)
        self.assertFalse(resultado["negociacion_cerrada"])
        self.assertEqual(str(avance.registrado_por_id), str(self.productor_id))

    def test_acepta_los_tres_estados_sin_importar_mayusculas(self):
        def reiniciar():
            AvanceNegociacion.objects.all()._raw_delete(AvanceNegociacion.objects.db)
            NegociacionLote.objects.all()._raw_delete(NegociacionLote.objects.db)

        for texto, esperado in (("abierta", "ABIERTA"), (" Aceptada ", "ACEPTADA")):
            reiniciar()
            self.assertEqual(self.registrar(estado=texto)["estado"], esperado)
        reiniciar()
        self.assertEqual(self.registrar(estado="RECHAZADA")["estado"], "RECHAZADA")

    def test_rechaza_estado_fuera_de_abierta_aceptada_rechazada(self):
        for invalido in ("PENDIENTE", "REGISTRADO", "cerrada"):
            self._assert_error("estado", estado=invalido)

    def test_cantidad_es_obligatoria_positiva_y_numerica(self):
        self._assert_error("cantidad_kg", cantidad_kg=None)
        self._assert_error("cantidad_kg", cantidad_kg="")
        self._assert_error("cantidad_kg", cantidad_kg="0")
        self._assert_error("cantidad_kg", cantidad_kg="-5")
        self._assert_error("cantidad_kg", cantidad_kg="abc")

    def test_cantidad_no_puede_superar_el_stock_del_lote(self):
        self.assertIn("stock", self._assert_error("cantidad_kg", cantidad_kg="350.01"))
        self.assertEqual(self.registrar(cantidad_kg="350.00")["cantidad_kg"], "350.00")

    def test_precio_es_obligatorio_y_positivo(self):
        self._assert_error("precio_por_kg", precio_por_kg=None)
        self._assert_error("precio_por_kg", precio_por_kg="0")
        self._assert_error("precio_por_kg", precio_por_kg="-1")

    def test_presupuesto_es_opcional_pero_si_se_envia_debe_ser_positivo(self):
        self.assertIsNone(self.registrar()["presupuesto"])
        AvanceNegociacion.objects.all()._raw_delete(AvanceNegociacion.objects.db)
        self._assert_error("presupuesto", presupuesto="0")
        self._assert_error("presupuesto", presupuesto="-100")

    def test_fecha_estimada_de_cierre_no_puede_ser_pasada(self):
        ayer = (timezone.localdate() - timezone.timedelta(days=1)).isoformat()
        self._assert_error("fecha_estimada_cierre", fecha_estimada_cierre=ayer)

    def test_fecha_estimada_de_cierre_acepta_hoy_y_futuro(self):
        hoy = timezone.localdate()
        self.assertEqual(self.registrar(fecha_estimada_cierre=hoy)["fecha_estimada_cierre"], hoy.isoformat())

    def test_fecha_con_formato_invalido_o_inexistente_se_rechaza(self):
        self._assert_error("fecha_estimada_cierre", fecha_estimada_cierre="12/12/2026")
        self._assert_error("fecha_estimada_cierre", fecha_estimada_cierre="2026-13-45")

    def test_observaciones_maximo_1000_caracteres(self):
        self._assert_error("observaciones", observaciones="x" * 1001)
        self.assertEqual(len(self.registrar(observaciones="y" * 1000)["observaciones"]), 1000)

    def test_solo_el_productor_dueno_del_lote_puede_registrar(self):
        self._assert_error("permiso", productor_id=uuid.uuid4())
        self._assert_error("permiso", productor_id=self.comprador_id)
        self._assert_error("permiso", productor_id=None)

    def test_lote_inactivo_no_admite_avances(self):
        Lote.objects.filter(pk=self.lote.pk).update(activo=False)
        self._assert_error("lote")

    def test_manifestacion_inexistente(self):
        self._assert_error("manifestacion", manifestacion_id=999999)

    def test_informa_todos_los_campos_invalidos_a_la_vez(self):
        with self.assertRaises(ValidationError) as ctx:
            self.registrar(estado="X", cantidad_kg="0", precio_por_kg=None, presupuesto="-1")
        self.assertEqual(
            set(ctx.exception.message_dict), {"estado", "cantidad_kg", "precio_por_kg", "presupuesto"}
        )

    def test_negociacion_abierta_admite_varios_avances(self):
        self.registrar(estado="ABIERTA")
        self.registrar(estado="ABIERTA", cantidad_kg="120")
        self.assertEqual(self.registrar(estado="ACEPTADA")["negociacion_cerrada"], True)
        self.assertEqual(AvanceNegociacion.objects.count(), 3)

    def test_negociacion_aceptada_queda_cerrada(self):
        self.registrar(estado="ACEPTADA")
        with self.assertRaises(ValidationError) as ctx:
            self.registrar(estado="ABIERTA")
        self.assertIn("aceptada", ctx.exception.message_dict["estado"][0])
        self.assertEqual(AvanceNegociacion.objects.count(), 1)

    def test_negociacion_rechazada_queda_cerrada(self):
        self.registrar(estado="RECHAZADA")
        with self.assertRaises(ValidationError) as ctx:
            self.registrar(estado="ACEPTADA")
        self.assertIn("rechazada", ctx.exception.message_dict["estado"][0])

    def test_el_cierre_es_por_manifestacion_no_por_lote(self):
        otra = ManifestacionInteres.objects.create(lote=self.lote, comprador_id=uuid.uuid4())
        self.registrar(estado="RECHAZADA")
        resultado = self.registrar(manifestacion_id=otra.pk, estado="ACEPTADA")
        self.assertEqual(resultado["manifestacion_id"], otra.pk)

    def test_un_error_no_deja_informacion_parcial(self):
        with self.assertRaises(ValidationError):
            self.registrar(precio_por_kg="0")
        self.assertEqual(AvanceNegociacion.objects.count(), 0)


class AvanceNegociacionHU23ST1PersistenciaTests(_EntornoAvanceNegociacion, TestCase):
    """HU23-ST1 (SCRUM-268): modelo de datos y persistencia ligados a la NegociacionLote."""

    def setUp(self):
        self.preparar_entorno()

    def test_el_primer_avance_abre_la_negociacion_de_la_manifestacion(self):
        self.assertFalse(NegociacionLote.objects.exists())
        resultado = self.registrar(observaciones="Primer contacto")
        negociacion = NegociacionLote.objects.get()
        self.assertEqual(negociacion.manifestacion_interes, self.manifestacion)
        self.assertEqual(negociacion.lote, self.lote)
        self.assertEqual(str(negociacion.comprador_id), str(self.comprador_id))
        self.assertEqual(negociacion.estado, NegociacionLote.EstadoNegociacion.EN_NEGOCIACION)
        self.assertEqual(resultado["negociacion_id"], negociacion.pk)
        avance = AvanceNegociacion.objects.get()
        self.assertEqual(avance.negociacion, negociacion)
        self.assertEqual(avance.lote, self.lote)

    def test_los_avances_siguientes_se_agregan_a_la_misma_negociacion(self):
        self.registrar(cantidad_kg="100")
        self.registrar(cantidad_kg="150", precio_por_kg="18500")
        self.assertEqual(NegociacionLote.objects.count(), 1)
        negociacion = NegociacionLote.objects.get()
        self.assertEqual(negociacion.avances.count(), 2)
        self.assertEqual(negociacion.cantidad_kg, Decimal("150.00"))
        self.assertEqual(negociacion.precio_propuesto_por_kg, Decimal("18500.00"))
        self.assertEqual(negociacion.estado, NegociacionLote.EstadoNegociacion.EN_NEGOCIACION)

    def test_aceptar_cierra_la_negociacion_con_el_precio_acordado(self):
        self.registrar()
        self.registrar(estado="ACEPTADA", cantidad_kg="120", precio_por_kg="18200")
        negociacion = NegociacionLote.objects.get()
        self.assertEqual(negociacion.estado, NegociacionLote.EstadoNegociacion.ACEPTADA)
        self.assertEqual(negociacion.precio_acordado_por_kg, Decimal("18200.00"))
        self.assertEqual(negociacion.cantidad_kg, Decimal("120.00"))

    def test_rechazar_cierra_la_negociacion_sin_precio_acordado(self):
        self.registrar(estado="RECHAZADA")
        negociacion = NegociacionLote.objects.get()
        self.assertEqual(negociacion.estado, NegociacionLote.EstadoNegociacion.RECHAZADA)
        self.assertIsNone(negociacion.precio_acordado_por_kg)

    def test_una_negociacion_cancelada_no_admite_avances(self):
        self.registrar()
        NegociacionLote.objects.update(estado=NegociacionLote.EstadoNegociacion.CANCELADA)
        with self.assertRaises(ValidationError) as ctx:
            self.registrar()
        self.assertIn("cancelada", ctx.exception.message_dict["estado"][0])

    def test_un_avance_invalido_no_abre_negociacion(self):
        with self.assertRaises(ValidationError):
            self.registrar(precio_por_kg="0")
        self.assertFalse(NegociacionLote.objects.exists())
        self.assertFalse(AvanceNegociacion.objects.exists())

    def test_el_avance_guarda_todos_los_campos_y_la_fecha_de_registro(self):
        manana = timezone.localdate() + timezone.timedelta(days=3)
        self.registrar(
            cantidad_kg="80.50", precio_por_kg="19000", presupuesto="2000000",
            fecha_estimada_cierre=manana, observaciones="Entrega en finca",
        )
        avance = AvanceNegociacion.objects.get()
        self.assertEqual(
            (avance.cantidad_kg, avance.precio_por_kg, avance.presupuesto, avance.fecha_estimada_cierre, avance.observaciones),
            (Decimal("80.50"), Decimal("19000.00"), Decimal("2000000.00"), manana, "Entrega en finca"),
        )
        self.assertIsNotNone(avance.creado_en)

    def test_una_negociacion_con_avances_no_se_puede_borrar(self):
        self.registrar()
        with self.assertRaises(ProtectedError):
            NegociacionLote.objects.get().delete()

    def test_una_negociacion_aceptada_por_un_avance_puede_originar_la_venta(self):
        from fincas.services import registrar_venta_lote

        self.registrar(estado="ACEPTADA", cantidad_kg="100", precio_por_kg="18000")
        negociacion = NegociacionLote.objects.get()
        resultado = registrar_venta_lote(negociacion_id=negociacion.pk)
        venta = VentaLote.objects.get(negociacion=negociacion)
        self.assertEqual(venta.cantidad_kg, Decimal("100.00"))
        self.assertEqual(venta.precio_unitario_kg, Decimal("18000.00"))


class AvanceNegociacionHU23ST2ST3WebTests(_EntornoAvanceNegociacion, TestCase):
    """HU23-ST2 (SCRUM-269) formulario y HU23-ST3 (SCRUM-270) historial del avance."""

    def setUp(self):
        self.preparar_entorno()
        self.url = reverse("manifestacion_interes_negociacion", kwargs={"pk": self.manifestacion.pk})
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        self.datos = {"estado": "ABIERTA", "cantidad_kg": "100.00", "precio_por_kg": "18000.00"}

    # ------------------------- historial (ST3) -------------------------
    def test_sin_avances_muestra_el_formulario_y_el_aviso_de_historial_vacio(self):
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "LOTE-HU23-001")
        self.assertContains(resp, "Aún no hay avances registrados")
        self.assertContains(resp, "Registrar avance")
        # El formulario arranca con la cantidad de interés y el precio referencial del lote.
        self.assertContains(resp, 'value="100.00"')
        self.assertContains(resp, 'value="18500.00"')

    def test_el_historial_lista_los_avances_con_fecha_estado_y_campos(self):
        self.registrar(cantidad_kg="100", precio_por_kg="18000", observaciones="Primer acercamiento")
        self.registrar(
            cantidad_kg="120", precio_por_kg="18300", presupuesto="2300000",
            fecha_estimada_cierre=timezone.localdate() + timezone.timedelta(days=5),
            observaciones="Segunda oferta",
        )
        resp = self.client.get(self.url)
        self.assertContains(resp, "Primer acercamiento")
        self.assertContains(resp, "Segunda oferta")
        self.assertContains(resp, "$18300.00")
        self.assertContains(resp, "$2300000.00")
        self.assertContains(resp, timezone.localtime().strftime("%d/%m/%Y"))
        self.assertContains(resp, "En Negociación")
        contenido = resp.content.decode()
        self.assertLess(contenido.index("Segunda oferta"), contenido.index("Primer acercamiento"))

    def test_una_negociacion_cerrada_no_muestra_el_formulario(self):
        self.registrar(estado="ACEPTADA")
        resp = self.client.get(self.url)
        self.assertContains(resp, "no admite más avances")
        self.assertNotContains(resp, "Registrar avance</button>")
        self.assertContains(resp, "$18000.00 / kg")

    def test_servicio_de_consulta_devuelve_el_historial_mas_reciente_primero(self):
        self.registrar(cantidad_kg="100")
        segundo = self.registrar(cantidad_kg="130")
        datos = obtener_negociacion_manifestacion(
            manifestacion_id=self.manifestacion.pk, productor_id=self.productor_id
        )
        self.assertEqual(datos["avances"][0].pk, segundo["id"])
        self.assertEqual(len(datos["avances"]), 2)
        self.assertTrue(datos["puede_registrar"])
        self.assertFalse(datos["cerrada"])

    def test_servicio_de_consulta_sin_avances_y_errores(self):
        datos = obtener_negociacion_manifestacion(
            manifestacion_id=self.manifestacion.pk, productor_id=self.productor_id
        )
        self.assertIsNone(datos["negociacion"])
        self.assertEqual(datos["avances"], [])
        with self.assertRaises(ValidationError) as ctx:
            obtener_negociacion_manifestacion(manifestacion_id=self.manifestacion.pk, productor_id=uuid.uuid4())
        self.assertIn("permiso", ctx.exception.message_dict)
        with self.assertRaises(ValidationError) as ctx:
            obtener_negociacion_manifestacion(manifestacion_id=999999, productor_id=self.productor_id)
        self.assertIn("manifestacion", ctx.exception.message_dict)

    # ------------------------- formulario (ST2) -------------------------
    def test_registrar_un_avance_lo_guarda_y_redirige_al_historial(self):
        resp = self.client.post(self.url, dict(self.datos, observaciones="Acuerdo verbal"), follow=True)
        self.assertRedirects(resp, self.url)
        avance = AvanceNegociacion.objects.get()
        self.assertEqual(avance.observaciones, "Acuerdo verbal")
        self.assertEqual(avance.estado, "ABIERTA")
        self.assertContains(resp, "Acuerdo verbal")
        self.assertContains(resp, "Avance registrado")

    def test_aceptar_desde_el_formulario_cierra_la_negociacion(self):
        resp = self.client.post(self.url, dict(self.datos, estado="ACEPTADA"))
        self.assertRedirects(resp, self.url)
        self.assertEqual(NegociacionLote.objects.get().estado, NegociacionLote.EstadoNegociacion.ACEPTADA)
        resp = self.client.post(self.url, self.datos)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(AvanceNegociacion.objects.count(), 1)

    def test_un_error_de_formato_se_muestra_en_el_campo_y_no_guarda(self):
        resp = self.client.post(self.url, dict(self.datos, cantidad_kg="abc", precio_por_kg=""))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Ingrese un valor numérico válido.")
        self.assertContains(resp, "El precio por kg es obligatorio.")
        self.assertFalse(AvanceNegociacion.objects.exists())

    def test_un_error_de_negocio_del_servicio_se_muestra_en_el_formulario(self):
        resp = self.client.post(self.url, dict(self.datos, cantidad_kg="999"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "no puede superar el stock del lote")
        self.assertFalse(AvanceNegociacion.objects.exists())

    def test_fecha_de_cierre_pasada_se_rechaza(self):
        ayer = (timezone.localdate() - timezone.timedelta(days=1)).isoformat()
        resp = self.client.post(self.url, dict(self.datos, fecha_estimada_cierre=ayer))
        self.assertContains(resp, "no puede ser anterior a hoy")
        self.assertFalse(AvanceNegociacion.objects.exists())

    # ------------------------- acceso -------------------------
    def test_otro_productor_no_puede_ver_ni_registrar(self):
        _iniciar_sesion_productor(self.client, usuario_id=uuid.uuid4())
        resp = self.client.get(self.url)
        self.assertRedirects(resp, reverse("mis_manifestaciones_interes"), fetch_redirect_response=False)
        resp = self.client.post(self.url, self.datos)
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(AvanceNegociacion.objects.exists())

    def test_sin_el_permiso_rbac_no_se_accede(self):
        with patch("usuarios.permissions.usuario_tiene_permiso", return_value=False):
            resp = self.client.get(self.url)
        self.assertNotEqual(resp.status_code, 200)

    def test_anonimo_es_enviado_a_iniciar_sesion(self):
        resp = Client().get(self.url)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("login", resp["Location"])

    def test_manifestacion_inexistente_vuelve_a_interesados(self):
        resp = self.client.get(reverse("manifestacion_interes_negociacion", kwargs={"pk": 999999}))
        self.assertRedirects(resp, reverse("mis_manifestaciones_interes"), fetch_redirect_response=False)

    def test_la_lista_de_interesados_enlaza_a_la_negociacion(self):
        resp = self.client.get(reverse("mis_manifestaciones_interes"))
        self.assertContains(resp, self.url)
        self.assertContains(resp, "Negociación")


class AvanceNegociacionHU23ST5ApiTests(_EntornoAvanceNegociacion, TestCase):
    """HU23-ST5 (SCRUM-272): endpoint REST para registrar avances."""

    def setUp(self):
        self.preparar_entorno()
        self.url = reverse("api_registrar_avance_negociacion", args=[self.manifestacion.pk])
        self.cuerpo = {"cantidad_kg": "100.00", "precio_por_kg": "18000.00", "observaciones": "Primer acercamiento"}

    def _post(self, cuerpo=None, url=None):
        return self.client.post(url or self.url, data=json.dumps(cuerpo or self.cuerpo), content_type="application/json")

    def test_la_url_tiene_la_forma_esperada(self):
        self.assertEqual(self.url, f"/fincas/api/manifestaciones-interes/{self.manifestacion.pk}/avances/")

    def test_registra_el_avance_y_responde_201(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        resp = self._post()
        self.assertEqual(resp.status_code, 201)
        avance = resp.json()["avance"]
        self.assertEqual(avance["estado"], "ABIERTA")
        self.assertEqual(avance["lote_codigo"], "LOTE-HU23-001")
        self.assertEqual(avance["observaciones"], "Primer acercamiento")
        self.assertTrue(avance["fecha_registro"])
        guardado = AvanceNegociacion.objects.get(pk=avance["id"])
        self.assertEqual(guardado.negociacion.manifestacion_interes_id, self.manifestacion.pk)
        self.assertEqual(guardado.precio_por_kg, Decimal("18000.00"))

    def test_registra_con_estado_y_todos_los_campos(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        cuerpo = dict(
            self.cuerpo,
            estado="ACEPTADA",
            presupuesto="1800000.00",
            fecha_estimada_cierre=(timezone.localdate() + timezone.timedelta(days=7)).isoformat(),
        )
        resp = self._post(cuerpo)
        self.assertEqual(resp.status_code, 201)
        self.assertTrue(resp.json()["avance"]["negociacion_cerrada"])
        self.assertEqual(resp.json()["avance"]["presupuesto"], "1800000.00")

    def test_sin_autenticar_responde_401(self):
        resp = self._post()
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(AvanceNegociacion.objects.count(), 0)

    def test_sin_permiso_rbac_responde_403(self):
        _iniciar_sesion_comprador(self.client, usuario_id=self.comprador_id)
        with patch("usuarios.permissions.usuario_tiene_permiso", return_value=False) as rbac:
            resp = self._post()
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(rbac.call_args[0], ("COMPRADOR", "negociaciones.registrar_avance"))
        self.assertEqual(AvanceNegociacion.objects.count(), 0)

    def test_productor_ajeno_al_lote_responde_403(self):
        _iniciar_sesion_productor(self.client, usuario_id=uuid.uuid4())
        resp = self._post()
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(AvanceNegociacion.objects.count(), 0)

    def test_manifestacion_inexistente_responde_404(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        resp = self._post(url=reverse("api_registrar_avance_negociacion", args=[999999]))
        self.assertEqual(resp.status_code, 404)

    def test_estado_invalido_responde_400_con_detalle(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        resp = self._post(dict(self.cuerpo, estado="PENDIENTE"))
        self.assertEqual(resp.status_code, 400)
        self.assertIn("estado", resp.json()["detalles"])

    def test_datos_faltantes_responden_400_por_campo(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        resp = self._post({"observaciones": "sin cantidad ni precio"})
        self.assertEqual(resp.status_code, 400)
        detalles = resp.json()["detalles"]
        self.assertIn("cantidad_kg", detalles)
        self.assertIn("precio_por_kg", detalles)

    def test_tipos_invalidos_responden_400(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        resp = self._post(dict(self.cuerpo, cantidad_kg="mucho"))
        self.assertEqual(resp.status_code, 400)
        self.assertIn("cantidad_kg", resp.json()["detalles"])

    def test_cantidad_sobre_el_stock_responde_400(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        resp = self._post(dict(self.cuerpo, cantidad_kg="999"))
        self.assertEqual(resp.status_code, 400)
        self.assertIn("cantidad_kg", resp.json()["detalles"])

    def test_negociacion_cerrada_responde_400(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        self.assertEqual(self._post(dict(self.cuerpo, estado="RECHAZADA")).status_code, 201)
        resp = self._post()
        self.assertEqual(resp.status_code, 400)
        self.assertIn("estado", resp.json()["detalles"])
        self.assertEqual(AvanceNegociacion.objects.count(), 1)

    def test_solo_acepta_post(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        self.assertEqual(self.client.get(self.url).status_code, 405)


class TestScrum278ModeloYPersistenciaVentaLote(TestCase):
    """
    Pruebas automatizadas de persistencia, integridad transaccional y reglas de
    negocio para el modelo VentaLote y la máquina de estados de NegociacionLote
    (HU-24 / SCRUM-278 / SCRUM-274).
    """

    def setUp(self):
        self.client = Client()
        self._parche_rbac_productor = patch(
            "usuarios.permissions.usuario_tiene_permiso", return_value=True
        )
        self._parche_rbac_productor.start()
        self.addCleanup(self._parche_rbac_productor.stop)

        self.municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first()
        if not self.municipio:
            self.municipio = Municipio.objects.create(
                codigo="MUN-TOLEDO-HU24",
                nombre="Toledo",
                departamento="Norte de Santander",
                activo=True,
            )

        self.productor_id = uuid.uuid4()
        self.comprador_id = uuid.uuid4()
        self.otro_productor_id = uuid.uuid4()

        self.finca = Finca.objects.create(
            nombre="Finca Los Pinos HU24",
            productor_id=self.productor_id,
            municipio=self.municipio,
            vereda="Santa Inés",
            activo=True,
        )

        self.variedad = VariedadCafe.objects.create(
            nombre="Caturra HU24",
            especie=VariedadCafe.Especie.ARABICA,
            activo=True,
        )

        self.proceso = ProcesoBeneficio.objects.create(
            codigo="LAVADO_HU24",
            nombre="Lavado HU24",
            activo=True,
        )

        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha="2026-09-15",
            cantidad_total=Decimal("1500.00"),
            cantidad_disponible=Decimal("1000.00"),
            activo=True,
        )

        self.lote = Lote.objects.create(
            codigo="LOTE-VTA-001",
            cosecha=self.cosecha,
            cantidad=Decimal("200.00"),
            proceso_beneficio=self.proceso,
            estado_comercial=Lote.EstadoComercial.DISPONIBLE,
            publicado_en_catalogo=True,
            precio_referencial=Decimal("18000.00"),
            activo=True,
        )

        # Negociación formal aceptada de base
        self.negociacion_aceptada = NegociacionLote.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_id,
            comprador_correo="comprador.especial@cafespergamo.co",
            estado=NegociacionLote.EstadoNegociacion.ACEPTADA,
            cantidad_kg=Decimal("100.00"),
            precio_propuesto_por_kg=Decimal("17500.00"),
            precio_acordado_por_kg=Decimal("18000.00"),
            observaciones="Acuerdo comercial formalizado para exportación.",
        )

    def test_persistencia_exitosa_venta_lote_con_negociacion_aceptada(self):
        """
        SCRUM-278 (HU24-ST5): Registra una venta válida a partir de una negociación
        aceptada, calculando el valor total y generando un comprobante formal.
        """
        venta = registrar_venta_lote(
            negociacion_id=self.negociacion_aceptada.pk,
            usuario_actual_id=self.productor_id,
            observaciones="Pago por transferencia bancaria verificado.",
        )

        self.assertIsNotNone(venta.pk)
        self.assertEqual(venta.negociacion, self.negociacion_aceptada)
        self.assertEqual(venta.lote, self.lote)
        self.assertEqual(str(venta.comprador_id), str(self.comprador_id))
        self.assertEqual(venta.cantidad_kg, Decimal("100.00"))
        self.assertEqual(venta.precio_unitario_kg, Decimal("18000.00"))
        self.assertEqual(venta.precio_total, Decimal("1800000.00"))
        self.assertTrue(venta.codigo_comprobante.startswith("VTA-"))
        self.assertEqual(venta.observaciones, "Pago por transferencia bancaria verificado.")

        # Verificar reducción parcial de inventario del lote (200 - 100 = 100 kg)
        self.lote.refresh_from_db()
        self.assertEqual(self.lote.cantidad, Decimal("100.00"))
        # Sigue disponible y publicado porque aún le quedan 100 kg
        self.assertEqual(self.lote.estado_comercial, Lote.EstadoComercial.DISPONIBLE)
        self.assertTrue(self.lote.publicado_en_catalogo)

    def test_venta_total_descuenta_stock_cambia_a_vendido_y_desindexa_catalogo(self):
        """
        SCRUM-274 (HU24-ST2): Si la venta consume el 100% de la cantidad del lote,
        el saldo pasa a 0.00, el estado comercial pasa a 'VENDIDO', se desindexa
        del catálogo público (publicado_en_catalogo=False) y genera registro en historial.
        """
        # Crear negociación por la totalidad del stock del lote (200 kg)
        negociacion_total = NegociacionLote.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_id,
            comprador_correo="comprador.total@test.com",
            estado=NegociacionLote.EstadoNegociacion.ACEPTADA,
            cantidad_kg=Decimal("200.00"),
            precio_acordado_por_kg=Decimal("19000.00"),
            precio_propuesto_por_kg=Decimal("19000.00"),
        )

        venta = registrar_venta_lote(
            negociacion_id=negociacion_total.pk,
            usuario_actual_id=self.productor_id,
        )

        self.assertEqual(venta.cantidad_kg, Decimal("200.00"))
        self.assertEqual(venta.precio_total, Decimal("3800000.00"))

        self.lote.refresh_from_db()
        self.assertEqual(self.lote.cantidad, Decimal("0.00"))
        self.assertEqual(self.lote.estado_comercial, Lote.EstadoComercial.VENDIDO)
        self.assertFalse(self.lote.publicado_en_catalogo)

        # Validar inserción en HistorialEstadoLote
        historial = HistorialEstadoLote.objects.filter(lote=self.lote).order_by("-id").first()
        self.assertIsNotNone(historial)
        self.assertEqual(historial.estado_nuevo, Lote.EstadoComercial.VENDIDO)
        self.assertIn(venta.codigo_comprobante, historial.motivo)

    def test_bloqueo_venta_si_negociacion_no_esta_en_estado_aceptada(self):
        """
        SCRUM-277 / HU24-ST4 & ST5: Rechaza el registro de venta si la negociación
        se encuentra en estados no permitidos (SOLICITADA, EN_NEGOCIACION, RECHAZADA, CANCELADA).
        """
        estados_invalidos = [
            NegociacionLote.EstadoNegociacion.SOLICITADA,
            NegociacionLote.EstadoNegociacion.EN_NEGOCIACION,
            NegociacionLote.EstadoNegociacion.RECHAZADA,
            NegociacionLote.EstadoNegociacion.CANCELADA,
        ]

        for estado_inv in estados_invalidos:
            negoc = NegociacionLote.objects.create(
                lote=self.lote,
                comprador_id=self.comprador_id,
                estado=estado_inv,
                cantidad_kg=Decimal("20.00"),
                precio_propuesto_por_kg=Decimal("15000.00"),
            )
            with self.assertRaises(ValidationError) as ctx:
                registrar_venta_lote(
                    negociacion_id=negoc.pk,
                    usuario_actual_id=self.productor_id,
                )
            self.assertIn("negociacion", ctx.exception.message_dict)

    def test_bloqueo_venta_si_cantidad_supera_stock_disponible(self):
        """
        SCRUM-274 / HU24-ST2: Impide la venta si la cantidad excede el stock disponible
        del lote, evitando sobreventas o inventarios negativos.
        """
        negociacion_excedente = NegociacionLote.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_id,
            estado=NegociacionLote.EstadoNegociacion.ACEPTADA,
            cantidad_kg=Decimal("500.00"),  # Lote solo tiene 200.00 kg
            precio_acordado_por_kg=Decimal("15000.00"),
            precio_propuesto_por_kg=Decimal("15000.00"),
        )

        with self.assertRaises(ValidationError) as ctx:
            registrar_venta_lote(
                negociacion_id=negociacion_excedente.pk,
                usuario_actual_id=self.productor_id,
            )
        self.assertIn("cantidad_kg", ctx.exception.message_dict)
        self.assertIn("supera el stock disponible", ctx.exception.message_dict["cantidad_kg"][0])

    def test_bloqueo_venta_duplicada_sobre_misma_negociacion(self):
        """
        SCRUM-278: Una negociación formal solo puede tener una única venta asociada (OneToOne).
        """
        registrar_venta_lote(
            negociacion_id=self.negociacion_aceptada.pk,
            usuario_actual_id=self.productor_id,
        )

        with self.assertRaises(ValidationError) as ctx:
            registrar_venta_lote(
                negociacion_id=self.negociacion_aceptada.pk,
                usuario_actual_id=self.productor_id,
            )
        self.assertIn("negociacion", ctx.exception.message_dict)
        self.assertIn("ya cuenta con una venta registrada", ctx.exception.message_dict["negociacion"][0])

    def test_bloqueo_venta_por_usuario_no_propietario(self):
        """
        Seguridad y RBAC: Impide que un productor registre la venta de un lote
        que pertenece a otro productor diferente.
        """
        with self.assertRaises(ValidationError) as ctx:
            registrar_venta_lote(
                negociacion_id=self.negociacion_aceptada.pk,
                usuario_actual_id=self.otro_productor_id,
            )
        self.assertIn("permiso", ctx.exception.message_dict)

    def test_obtener_venta_lote_por_id_y_comprobante(self):
        """
        Consulta unitaria de venta por ID y por código formal de comprobante.
        """
        venta = registrar_venta_lote(
            negociacion_id=self.negociacion_aceptada.pk,
            usuario_actual_id=self.productor_id,
        )

        por_id = obtener_venta_lote(venta_id=venta.pk)
        self.assertEqual(por_id.pk, venta.pk)

        por_comprobante = obtener_venta_lote(codigo_comprobante=venta.codigo_comprobante)
        self.assertEqual(por_comprobante.pk, venta.pk)

    def test_listar_ventas_productor_y_compras_comprador(self):
        """
        Consultas de historial para bandejas 'Mis Ventas' y 'Mis Compras'.
        """
        venta = registrar_venta_lote(
            negociacion_id=self.negociacion_aceptada.pk,
            usuario_actual_id=self.productor_id,
        )

        ventas_prod = list(listar_ventas_productor(productor_id=self.productor_id))
        self.assertEqual(len(ventas_prod), 1)
        self.assertEqual(ventas_prod[0].pk, venta.pk)

        ventas_otro_prod = list(listar_ventas_productor(productor_id=self.otro_productor_id))
        self.assertEqual(len(ventas_otro_prod), 0)

        compras_comp = list(listar_compras_comprador(comprador_id=self.comprador_id))
        self.assertEqual(len(compras_comp), 1)
        self.assertEqual(compras_comp[0].pk, venta.pk)


class TestScrum276EndpointApiVentas(TestCase):
    """
    Pruebas automatizadas de integración para el endpoint REST POST /api/v1/ventas/
    y GET /api/v1/ventas/<codigo_comprobante>/ (HU-24 / SCRUM-276 / HU24-ST3).
    """

    @classmethod
    def setUpTestData(cls):
        cls.productor_id = uuid.uuid4()
        cls.comprador_id = uuid.uuid4()
        cls.otro_productor_id = uuid.uuid4()
        cls.url_crear_venta = reverse("api_v1_venta_crear")

        cls.municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first() or Municipio.objects.create(
            codigo="MUN-TOLEDO-HU24-API",
            nombre="Toledo",
            departamento="Norte de Santander",
            activo=True,
        )
        cls.finca = Finca.objects.create(
            nombre="Finca API Ventas",
            productor_id=cls.productor_id,
            municipio=cls.municipio,
            vereda="Vereda Central",
            activo=True,
        )
        cls.variedad = VariedadCafe.objects.create(
            nombre="Castillo API Venta",
            especie=VariedadCafe.Especie.ARABICA,
            activo=True,
        )
        cls.proceso = ProcesoBeneficio.objects.create(
            codigo="LAV_API_VTA",
            nombre="Lavado API Venta",
            activo=True,
        )

    def setUp(self):
        self.client = Client()
        self._parche_rbac = patch(
            "usuarios.permissions.usuario_tiene_permiso", return_value=True
        )
        self._parche_rbac.start()
        self.addCleanup(self._parche_rbac.stop)

        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha="2026-09-01",
            cantidad_total=Decimal("2000.00"),
            cantidad_disponible=Decimal("1500.00"),
            activo=True,
        )
        self.lote = Lote.objects.create(
            codigo="LOTE-API-VTA-01",
            cosecha=self.cosecha,
            cantidad=Decimal("300.00"),
            proceso_beneficio=self.proceso,
            estado_comercial=Lote.EstadoComercial.DISPONIBLE,
            publicado_en_catalogo=True,
            precio_referencial=Decimal("19500.00"),
            activo=True,
        )
        self.negociacion_aceptada = NegociacionLote.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_id,
            comprador_correo="comprador.api@cafe.com",
            estado=NegociacionLote.EstadoNegociacion.ACEPTADA,
            cantidad_kg=Decimal("150.00"),
            precio_acordado_por_kg=Decimal("20000.00"),
            precio_propuesto_por_kg=Decimal("20000.00"),
            observaciones="Acuerdo por 150 kg a 20.000 COP/kg.",
        )

    def _autenticar_sesion(self, rol, usuario_id, correo):
        session = self.client.session
        session["usuario_id"] = str(usuario_id)
        session["rol"] = rol
        session["correo"] = correo
        session.save()

    def _autenticar_productor(self, productor_id=None):
        self._autenticar_sesion("PRODUCTOR", productor_id or self.productor_id, "productor.api@test.com")

    def _autenticar_comprador(self):
        self._autenticar_sesion("COMPRADOR", self.comprador_id, "comprador.api@cafe.com")

    def test_api_registrar_venta_exitoso_201_created(self):
        """
        SCRUM-276 / HU24-ST3: Petición válida POST /api/v1/ventas/ responde 201 Created
        con la representación completa del comprobante y datos de venta.
        """
        self._autenticar_productor()

        payload = {
            "negociacion_id": self.negociacion_aceptada.pk,
            "observaciones": "Venta formalizada vía API REST.",
        }

        resp = self.client.post(self.url_crear_venta, data=payload, content_type="application/json")
        self.assertEqual(resp.status_code, 201)
        self.assertIn("venta", resp.data)
        venta_data = resp.data["venta"]
        self.assertTrue(venta_data["codigo_comprobante"].startswith("VTA-"))
        self.assertEqual(venta_data["cantidad_kg"], "150.00")
        self.assertEqual(venta_data["precio_unitario_kg"], "20000.00")
        self.assertEqual(venta_data["precio_total"], "3000000.00")
        self.assertEqual(venta_data["lote_codigo"], "LOTE-API-VTA-01")

        # Verificar actualización de inventario del lote
        self.lote.refresh_from_db()
        self.assertEqual(self.lote.cantidad, Decimal("150.00"))

    def test_api_registrar_venta_personalizada_cantidad_y_precio(self):
        """
        Permite ajustar cantidad y precio final dentro de los límites válidos.
        """
        self._autenticar_productor()

        payload = {
            "negociacion_id": self.negociacion_aceptada.pk,
            "cantidad_kg": "80.00",
            "precio_unitario_kg": "21000.00",
            "observaciones": "Cierre parcial acordado con precio especial.",
        }

        resp = self.client.post(self.url_crear_venta, data=payload, content_type="application/json")
        self.assertEqual(resp.status_code, 201)
        venta_data = resp.data["venta"]
        self.assertEqual(venta_data["cantidad_kg"], "80.00")
        self.assertEqual(venta_data["precio_unitario_kg"], "21000.00")
        self.assertEqual(venta_data["precio_total"], "1680000.00")

    def test_api_registrar_venta_sin_autenticacion_401_unauthorized(self):
        """
        Rechaza peticiones no autenticadas con código HTTP 401 Unauthorized.
        """
        payload = {"negociacion_id": self.negociacion_aceptada.pk}
        resp = self.client.post(self.url_crear_venta, data=payload, content_type="application/json")
        self.assertEqual(resp.status_code, 401)
        self.assertIn("error", resp.data)

    def test_api_registrar_venta_rol_sin_permiso_403_forbidden(self):
        """
        Rechaza con 403 Forbidden a usuarios cuyo rol (ej. COMPRADOR) no posee el permiso ventas.registrar.
        """
        self._autenticar_comprador()

        with patch("usuarios.permissions.usuario_tiene_permiso", return_value=False):
            payload = {"negociacion_id": self.negociacion_aceptada.pk}
            resp = self.client.post(self.url_crear_venta, data=payload, content_type="application/json")
            self.assertEqual(resp.status_code, 403)
            self.assertIn("error", resp.data)

    def test_api_registrar_venta_datos_invalidos_400_bad_request(self):
        """
        Rechaza payloads incompletos o con tipos erróneos con HTTP 400 Bad Request.
        """
        self._autenticar_productor()

        resp = self.client.post(self.url_crear_venta, data={}, content_type="application/json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("negociacion_id", resp.data["detalles"])

    def test_api_registrar_venta_negociacion_no_encontrada_404_not_found(self):
        """
        Responde 404 Not Found si el ID de la negociación no existe en la base de datos.
        """
        self._autenticar_productor()

        payload = {"negociacion_id": 999999}
        resp = self.client.post(self.url_crear_venta, data=payload, content_type="application/json")
        self.assertEqual(resp.status_code, 404)
        self.assertIn("error", resp.data)

    def test_api_registrar_venta_negociacion_no_aceptada_400_bad_request(self):
        """
        Responde 400 Bad Request con mensaje descriptivo si la negociación no está en estado Aceptada.
        """
        self._autenticar_productor()

        negociacion_solicitada = NegociacionLote.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_id,
            estado=NegociacionLote.EstadoNegociacion.SOLICITADA,
            cantidad_kg=Decimal("50.00"),
            precio_propuesto_por_kg=Decimal("18000.00"),
        )

        payload = {"negociacion_id": negociacion_solicitada.pk}
        resp = self.client.post(self.url_crear_venta, data=payload, content_type="application/json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("negociacion", resp.data["detalles"])

    def test_api_registrar_venta_productor_ajeno_403_forbidden(self):
        """
        Responde 403 Forbidden si un productor intenta registrar la venta de un lote ajeno.
        """
        self._autenticar_productor(productor_id=self.otro_productor_id)

        payload = {"negociacion_id": self.negociacion_aceptada.pk}
        resp = self.client.post(self.url_crear_venta, data=payload, content_type="application/json")
        self.assertEqual(resp.status_code, 403)
        self.assertIn("permiso", resp.data["detalles"])

    def test_api_consultar_detalle_venta_por_comprobante_200_ok(self):
        """
        GET /api/v1/ventas/<codigo_comprobante>/ responde 200 OK con los datos de la venta.
        """
        self._autenticar_productor()
        payload = {"negociacion_id": self.negociacion_aceptada.pk}
        post_resp = self.client.post(self.url_crear_venta, data=payload, content_type="application/json")
        self.assertEqual(post_resp.status_code, 201)
        comprobante = post_resp.data["venta"]["codigo_comprobante"]

        url_detalle = reverse("api_v1_venta_detalle", kwargs={"codigo_comprobante": comprobante})
        get_resp = self.client.get(url_detalle)
        self.assertEqual(get_resp.status_code, 200)
        self.assertEqual(get_resp.data["codigo_comprobante"], comprobante)
        self.assertEqual(get_resp.data["lote_codigo"], "LOTE-API-VTA-01")

    def test_api_consultar_detalle_venta_inexistente_404_not_found(self):
        """
        GET /api/v1/ventas/<comprobante>/ responde 404 si el comprobante no existe.
        """
        self._autenticar_productor()
        url_detalle = reverse("api_v1_venta_detalle", kwargs={"codigo_comprobante": "VTA-INEXISTENTE-999"})
        resp = self.client.get(url_detalle)
        self.assertEqual(resp.status_code, 404)

    def test_api_consultar_detalle_venta_sin_autenticacion_401_y_ajeno_403(self):
        """
        GET /api/v1/ventas/<comprobante>/ exige autenticación (401) y pertenencia o rol gestor (403).
        """
        self._autenticar_productor()
        post_resp = self.client.post(
            self.url_crear_venta,
            data={"negociacion_id": self.negociacion_aceptada.pk},
            content_type="application/json",
        )
        self.assertEqual(post_resp.status_code, 201)
        comprobante = post_resp.data["venta"]["codigo_comprobante"]
        url_detalle = reverse("api_v1_venta_detalle", kwargs={"codigo_comprobante": comprobante})

        # Anónimo -> 401
        self.client.logout()
        resp_anon = self.client.get(url_detalle)
        self.assertEqual(resp_anon.status_code, 401)

        # Otro productor ajeno -> 403
        self._autenticar_productor(productor_id=self.otro_productor_id)
        resp_ajeno = self.client.get(url_detalle)
        self.assertEqual(resp_ajeno.status_code, 403)

        # Comprador de la venta -> 200
        self._autenticar_comprador()
        resp_comprador = self.client.get(url_detalle)
        self.assertEqual(resp_comprador.status_code, 200)
        self.assertEqual(resp_comprador.data["codigo_comprobante"], comprobante)


class VentaNegociacionHU24ST1Tests(_EntornoAvanceNegociacion, TestCase):
    """Asociación venta-negociación, actualización del lote y validaciones del flujo."""

    def setUp(self):
        self.preparar_entorno()
        # Negociación aceptada de 100 kg a 18.000 COP/kg, tal como la deja HU-23.
        self.registrar(estado="ACEPTADA")
        self.negociacion = NegociacionLote.objects.get(manifestacion_interes=self.manifestacion)
        self.url_venta = reverse("api_v1_venta_crear")

    # ---------- utilidades ----------
    def vender(self, negociacion=None, **extra):
        datos = {
            "negociacion_id": (negociacion or self.negociacion).pk,
            "usuario_actual_id": self.productor_id,
        }
        datos.update(extra)
        return registrar_venta_lote(**datos)

    def negociacion_en(self, estado, cantidad="100.00"):
        return NegociacionLote.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_id,
            estado=estado,
            cantidad_kg=Decimal(cantidad),
            precio_propuesto_por_kg=Decimal("17000.00"),
        )

    def assertSinEfectos(self, saldo="350.00"):
        """Un intento rechazado no deja venta, ni descuento de stock, ni cambio de estado."""
        self.lote.refresh_from_db()
        self.assertEqual(VentaLote.objects.count(), 0)
        self.assertEqual(self.lote.cantidad, Decimal(saldo))
        self.assertNotEqual(self.lote.estado_comercial, Lote.EstadoComercial.VENDIDO)
        self.assertTrue(self.lote.publicado_en_catalogo)

    # ---------- asociación venta-negociación ----------
    def test_la_venta_queda_asociada_a_la_negociacion_y_al_lote(self):
        venta = self.vender()
        self.negociacion.refresh_from_db()
        self.assertEqual(venta.negociacion_id, self.negociacion.pk)
        self.assertEqual(self.negociacion.venta, venta)
        self.assertEqual(venta.lote_id, self.lote.pk)
        self.assertIn(venta, self.lote.ventas.all())
        self.assertEqual(str(venta.comprador_id), str(self.comprador_id))

    def test_la_venta_toma_cantidad_y_precio_acordados_en_la_negociacion(self):
        venta = self.vender()
        self.assertEqual(venta.cantidad_kg, Decimal("100.00"))
        self.assertEqual(venta.precio_unitario_kg, Decimal("18000.00"))
        self.assertEqual(venta.precio_total, Decimal("1800000.00"))
        self.assertTrue(venta.codigo_comprobante.startswith("VTA-"))

    def test_sin_precio_acordado_se_usa_el_precio_propuesto(self):
        nueva = self.negociacion_en(NegociacionLote.EstadoNegociacion.ACEPTADA, cantidad="40.00")
        venta = self.vender(nueva)
        self.assertEqual(venta.precio_unitario_kg, Decimal("17000.00"))
        self.assertEqual(venta.precio_total, Decimal("680000.00"))

    def test_se_puede_vender_una_cantidad_menor_a_la_acordada(self):
        venta = self.vender(cantidad_kg="60.00")
        self.assertEqual(venta.cantidad_kg, Decimal("60.00"))
        self.assertEqual(venta.precio_total, Decimal("1080000.00"))

    def test_cada_venta_recibe_un_comprobante_distinto(self):
        otra = self.negociacion_en(NegociacionLote.EstadoNegociacion.ACEPTADA, cantidad="50.00")
        primera = self.vender()
        segunda = self.vender(otra)
        self.assertNotEqual(primera.codigo_comprobante, segunda.codigo_comprobante)

    # ---------- actualización del lote ----------
    def test_venta_parcial_descuenta_el_stock_y_mantiene_el_lote_publicado(self):
        self.vender()
        self.lote.refresh_from_db()
        self.assertEqual(self.lote.cantidad, Decimal("250.00"))
        self.assertNotEqual(self.lote.estado_comercial, Lote.EstadoComercial.VENDIDO)
        self.assertTrue(self.lote.publicado_en_catalogo)
        self.assertFalse(HistorialEstadoLote.objects.filter(lote=self.lote, estado_nuevo=Lote.EstadoComercial.VENDIDO).exists())

    def test_venta_total_marca_el_lote_como_vendido_y_lo_saca_del_catalogo(self):
        total = self.negociacion_en(NegociacionLote.EstadoNegociacion.ACEPTADA, cantidad="350.00")
        venta = self.vender(total)
        self.lote.refresh_from_db()
        self.assertEqual(self.lote.cantidad, Decimal("0.00"))
        self.assertEqual(self.lote.estado_comercial, Lote.EstadoComercial.VENDIDO)
        self.assertFalse(self.lote.publicado_en_catalogo)
        historial = HistorialEstadoLote.objects.get(lote=self.lote, estado_nuevo=Lote.EstadoComercial.VENDIDO)
        self.assertIn(venta.codigo_comprobante, historial.motivo)
        self.assertEqual(historial.usuario_responsable_id, str(self.productor_id))

    def test_ventas_parciales_sucesivas_agotan_el_lote(self):
        segunda = self.negociacion_en(NegociacionLote.EstadoNegociacion.ACEPTADA, cantidad="250.00")
        self.vender()
        self.lote.refresh_from_db()
        self.assertEqual(self.lote.cantidad, Decimal("250.00"))
        self.vender(segunda)
        self.lote.refresh_from_db()
        self.assertEqual(self.lote.cantidad, Decimal("0.00"))
        self.assertEqual(self.lote.estado_comercial, Lote.EstadoComercial.VENDIDO)
        self.assertEqual(VentaLote.objects.filter(lote=self.lote).count(), 2)

    def test_un_lote_vendido_no_admite_nuevas_ventas(self):
        total = self.negociacion_en(NegociacionLote.EstadoNegociacion.ACEPTADA, cantidad="350.00")
        self.vender(total)
        with self.assertRaises(ValidationError) as ctx:
            self.vender()
        self.assertIn("lote", ctx.exception.message_dict)
        self.assertEqual(VentaLote.objects.count(), 1)

    # ---------- HU24-ST4: solo negociaciones aceptadas ----------
    def test_rechaza_la_venta_en_cualquier_estado_distinto_de_aceptada(self):
        Estado = NegociacionLote.EstadoNegociacion
        for estado in (Estado.SOLICITADA, Estado.EN_NEGOCIACION, Estado.RECHAZADA, Estado.CANCELADA):
            with self.subTest(estado=estado):
                negociacion = self.negociacion_en(estado)
                with self.assertRaises(ValidationError) as ctx:
                    self.vender(negociacion)
                self.assertIn("negociacion", ctx.exception.message_dict)
        # La aceptada de base sigue sin venta y el lote intacto
        self.assertSinEfectos()

    def test_una_negociacion_inexistente_se_rechaza(self):
        with self.assertRaises(ValidationError) as ctx:
            registrar_venta_lote(negociacion_id=999999, usuario_actual_id=self.productor_id)
        self.assertIn("no existe", ctx.exception.message_dict["negociacion"][0])

    def test_no_se_puede_vender_dos_veces_la_misma_negociacion(self):
        self.vender()
        with self.assertRaises(ValidationError) as ctx:
            self.vender()
        self.assertIn("ya cuenta con una venta", ctx.exception.message_dict["negociacion"][0])
        self.lote.refresh_from_db()
        self.assertEqual(self.lote.cantidad, Decimal("250.00"))  # solo se descontó una vez
        self.assertEqual(VentaLote.objects.count(), 1)

    def test_otro_productor_recibe_permiso_denegado_sin_ver_el_estado(self):
        en_curso = self.negociacion_en(NegociacionLote.EstadoNegociacion.EN_NEGOCIACION)
        with self.assertRaises(ValidationError) as ctx:
            self.vender(en_curso, usuario_actual_id=uuid.uuid4())
        self.assertIn("permiso", ctx.exception.message_dict)
        self.assertNotIn("negociacion", ctx.exception.message_dict)
        self.assertSinEfectos()

    def test_la_cantidad_no_puede_superar_la_acordada(self):
        with self.assertRaises(ValidationError) as ctx:
            self.vender(cantidad_kg="100.01")
        self.assertIn("acordada", ctx.exception.message_dict["cantidad_kg"][0])
        self.assertSinEfectos()

    def test_la_cantidad_no_puede_superar_el_stock_actual_del_lote(self):
        Lote.objects.filter(pk=self.lote.pk).update(cantidad=Decimal("50.00"))
        with self.assertRaises(ValidationError) as ctx:
            self.vender()
        self.assertIn("stock disponible", ctx.exception.message_dict["cantidad_kg"][0])
        self.assertEqual(VentaLote.objects.count(), 0)

    def test_cantidades_y_precios_invalidos_se_rechazan(self):
        casos = [
            ("cantidad_kg", {"cantidad_kg": "0"}),
            ("cantidad_kg", {"cantidad_kg": "-5"}),
            ("cantidad_kg", {"cantidad_kg": "abc"}),
            ("cantidad_kg", {"cantidad_kg": "NaN"}),
            ("precio_unitario_kg", {"precio_unitario_kg": "0"}),
            ("precio_unitario_kg", {"precio_unitario_kg": "xyz"}),
            ("precio_unitario_kg", {"precio_unitario_kg": "Infinity"}),
        ]
        for campo, extra in casos:
            with self.subTest(extra=extra):
                with self.assertRaises(ValidationError) as ctx:
                    self.vender(**extra)
                self.assertIn(campo, ctx.exception.message_dict)
        self.assertSinEfectos()

    def test_las_observaciones_no_pueden_superar_1000_caracteres(self):
        with self.assertRaises(ValidationError) as ctx:
            self.vender(observaciones="x" * 1001)
        self.assertIn("observaciones", ctx.exception.message_dict)
        self.assertSinEfectos()
        self.assertEqual(self.vender(observaciones="x" * 1000).observaciones, "x" * 1000)

    def test_un_lote_inactivo_no_admite_ventas(self):
        Lote.objects.filter(pk=self.lote.pk).update(activo=False)
        with self.assertRaises(ValidationError) as ctx:
            self.vender()
        self.assertIn("lote", ctx.exception.message_dict)
        self.assertEqual(VentaLote.objects.count(), 0)

    def test_un_intento_rechazado_no_deja_efectos_parciales(self):
        historial_antes = HistorialEstadoLote.objects.count()
        with self.assertRaises(ValidationError):
            self.vender(cantidad_kg="500.00")
        self.assertSinEfectos()
        self.assertEqual(HistorialEstadoLote.objects.count(), historial_antes)

    # ---------- integración HU-23 -> HU-24 ----------
    def test_un_avance_abierto_no_habilita_la_venta_pero_aceptarlo_si(self):
        otra_manifestacion = ManifestacionInteres.objects.create(
            lote=self.lote, comprador_id=uuid.uuid4(), cantidad_kg=Decimal("80.00")
        )
        registrar_avance_negociacion(
            manifestacion_id=otra_manifestacion.pk,
            productor_id=self.productor_id,
            cantidad_kg="80.00",
            precio_por_kg="19000.00",
        )
        negociacion = NegociacionLote.objects.get(manifestacion_interes=otra_manifestacion)
        with self.assertRaises(ValidationError):
            self.vender(negociacion)

        registrar_avance_negociacion(
            manifestacion_id=otra_manifestacion.pk,
            productor_id=self.productor_id,
            estado="ACEPTADA",
            cantidad_kg="80.00",
            precio_por_kg="19500.00",
        )
        venta = self.vender(negociacion)
        self.assertEqual(venta.precio_unitario_kg, Decimal("19500.00"))
        self.assertEqual(venta.precio_total, Decimal("1560000.00"))

    # ---------- API ----------
    def _post_venta(self, cuerpo):
        return self.client.post(self.url_venta, data=json.dumps(cuerpo), content_type="application/json")

    def test_api_flujo_completo_avance_aceptado_y_venta_registrada(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        otra = ManifestacionInteres.objects.create(lote=self.lote, comprador_id=uuid.uuid4(), cantidad_kg=Decimal("90.00"))
        resp_avance = self.client.post(
            reverse("api_registrar_avance_negociacion", args=[otra.pk]),
            data=json.dumps({"estado": "ACEPTADA", "cantidad_kg": "90.00", "precio_por_kg": "18500.00"}),
            content_type="application/json",
        )
        self.assertEqual(resp_avance.status_code, 201)
        negociacion_id = resp_avance.json()["avance"]["negociacion_id"]

        resp = self._post_venta({"negociacion_id": negociacion_id})
        self.assertEqual(resp.status_code, 201)
        venta = resp.json()["venta"]
        self.assertEqual(venta["precio_total"], "1665000.00")
        self.lote.refresh_from_db()
        self.assertEqual(self.lote.cantidad, Decimal("260.00"))

    def test_api_negociacion_no_aceptada_responde_400(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        en_curso = self.negociacion_en(NegociacionLote.EstadoNegociacion.EN_NEGOCIACION)
        resp = self._post_venta({"negociacion_id": en_curso.pk})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("negociacion", resp.json()["detalles"])
        self.assertEqual(VentaLote.objects.count(), 0)

    def test_api_cantidad_mayor_a_la_acordada_responde_400(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        resp = self._post_venta({"negociacion_id": self.negociacion.pk, "cantidad_kg": "120.00"})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("cantidad_kg", resp.json()["detalles"])
        self.assertSinEfectos()

    def test_api_productor_ajeno_recibe_403_sin_detalle_del_estado(self):
        _iniciar_sesion_productor(self.client, usuario_id=uuid.uuid4())
        en_curso = self.negociacion_en(NegociacionLote.EstadoNegociacion.EN_NEGOCIACION)
        resp = self._post_venta({"negociacion_id": en_curso.pk})
        self.assertEqual(resp.status_code, 403)
        self.assertNotIn("negociacion", resp.json()["detalles"])

    def test_api_segunda_venta_de_la_misma_negociacion_responde_400(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        self.assertEqual(self._post_venta({"negociacion_id": self.negociacion.pk}).status_code, 201)
        resp = self._post_venta({"negociacion_id": self.negociacion.pk})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(VentaLote.objects.count(), 1)


class HU25ST4HistorialComercialConsultaTests(TestCase):
    """Pruebas de la consulta consolidada de operaciones comerciales por lote."""

    def setUp(self):
        self.productor_id = uuid.uuid4()
        self.otro_productor_id = uuid.uuid4()
        self.comprador_id = uuid.uuid4()

        self.municipio = Municipio.objects.create(
            codigo="HU25-ST4-MUN",
            nombre="Municipio HU25 ST4",
            departamento="Norte de Santander",
        )
        self.finca = Finca.objects.create(
            nombre="Finca Historial HU25",
            productor_id=self.productor_id,
            municipio=self.municipio,
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            fecha_cosecha=date(2026, 11, 10),
            cantidad_total=Decimal("100.00"),
            cantidad_disponible=Decimal("100.00"),
        )
        self.lote = Lote.objects.create(
            codigo="LOTE-HU25-ST4",
            cosecha=self.cosecha,
            cantidad=Decimal("50.00"),
        )

    def test_historial_sin_operaciones_devuelve_lista_vacia(self):
        resultado = obtener_historial_comercial_lote(
            lote_id=self.lote.pk,
            productor_id=self.productor_id,
        )

        self.assertEqual(resultado["lote"].pk, self.lote.pk)
        self.assertEqual(resultado["eventos"], [])

    def test_historial_consolida_manifiestaciones_negociaciones_avances_y_venta(self):
        manifestacion = ManifestacionInteres.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_id,
            comprador_correo="comprador-hu25@example.com",
            cantidad_kg=Decimal("50.00"),
            mensaje="Interés comercial HU25",
            notificado_en=timezone.now(),
        )
        negociacion = NegociacionLote.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_id,
            comprador_correo="comprador-hu25@example.com",
            manifestacion_interes=manifestacion,
            estado=NegociacionLote.EstadoNegociacion.ACEPTADA,
            cantidad_kg=Decimal("50.00"),
            precio_propuesto_por_kg=Decimal("18000.00"),
            precio_acordado_por_kg=Decimal("19000.00"),
        )
        AvanceNegociacion.objects.create(
            negociacion=negociacion,
            registrado_por_id=self.productor_id,
            estado=AvanceNegociacion.EstadoAvance.ACEPTADA,
            cantidad_kg=Decimal("50.00"),
            precio_por_kg=Decimal("19000.00"),
            presupuesto=Decimal("950000.00"),
            observaciones="Aceptación comercial",
        )
        VentaLote.objects.create(
            negociacion=negociacion,
            lote=self.lote,
            comprador_id=self.comprador_id,
            comprador_correo="comprador-hu25@example.com",
            cantidad_kg=Decimal("50.00"),
            precio_unitario_kg=Decimal("19000.00"),
            precio_total=Decimal("950000.00"),
            codigo_comprobante="VTA-HU25-ST4-0001",
            observaciones="Venta formalizada",
        )

        resultado = obtener_historial_comercial_lote(
            lote_id=self.lote.pk,
            productor_id=self.productor_id,
        )

        tipos = [evento["tipo_operacion"] for evento in resultado["eventos"]]
        self.assertIn("MANIFESTACION", tipos)
        self.assertIn("NEGOCIACION", tipos)
        self.assertIn("AVANCE_NEGOCIACION", tipos)
        self.assertIn("VENTA", tipos)

        fechas = [evento["fecha"] for evento in resultado["eventos"]]
        self.assertEqual(fechas, sorted(fechas))

    def test_historial_rechaza_acceso_a_lote_de_otro_productor(self):
        with self.assertRaises(ValidationError) as contexto:
            obtener_historial_comercial_lote(
                lote_id=self.lote.pk,
                productor_id=self.otro_productor_id,
            )

        self.assertIn("permiso", contexto.exception.message_dict)

    def test_historial_rechaza_lote_inexistente(self):
        with self.assertRaises(ValidationError) as contexto:
            obtener_historial_comercial_lote(
                lote_id=999999,
                productor_id=self.productor_id,
            )

        self.assertIn("lote", contexto.exception.message_dict)


class HU25ST2HistorialComercialApiTests(TestCase):
    """HU25-ST2 / SCRUM-280: endpoint GET del historial comercial por lote."""

    def setUp(self):
        self.productor_id = uuid.uuid4()
        self.otro_productor_id = uuid.uuid4()
        self.comprador_id = uuid.uuid4()

        self.municipio = Municipio.objects.create(
            codigo="HU25-ST2-MUN",
            nombre="Municipio HU25 ST2",
            departamento="Norte de Santander",
        )
        self.finca = Finca.objects.create(
            nombre="Finca API HU25",
            productor_id=self.productor_id,
            municipio=self.municipio,
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            fecha_cosecha=date(2026, 11, 10),
            cantidad_total=Decimal("100.00"),
            cantidad_disponible=Decimal("100.00"),
        )
        self.lote = Lote.objects.create(
            codigo="LOTE-HU25-ST2",
            cosecha=self.cosecha,
            cantidad=Decimal("50.00"),
        )

    def test_get_historial_devuelve_eventos_vacios_en_200(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)

        respuesta = self.client.get(
            reverse("api_lote_historial_comercial", kwargs={"pk": self.lote.pk})
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.json()["lote_codigo"], "LOTE-HU25-ST2")
        self.assertEqual(respuesta.json()["eventos"], [])
        self.assertEqual(respuesta.json()["total_eventos"], 0)

    def test_get_historial_productor_ajeno_responde_403(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.otro_productor_id)

        respuesta = self.client.get(
            reverse("api_lote_historial_comercial", kwargs={"pk": self.lote.pk})
        )

        self.assertEqual(respuesta.status_code, 403)
        self.assertIn("permiso", respuesta.json()["detalles"])

    def test_get_historial_lote_inexistente_responde_404(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)

        respuesta = self.client.get(
            reverse("api_lote_historial_comercial", kwargs={"pk": 999999})
        )

        self.assertEqual(respuesta.status_code, 404)
        self.assertIn("lote", respuesta.json()["detalles"])

    def test_get_historial_sin_sesion_responde_401(self):
        respuesta = self.client.get(
            reverse("api_lote_historial_comercial", kwargs={"pk": self.lote.pk})
        )

        self.assertEqual(respuesta.status_code, 401)

    def test_get_historial_devuelve_operaciones_en_respuesta_json(self):
        manifestacion = ManifestacionInteres.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_id,
            comprador_correo="comprador-hu25-api@example.com",
            cantidad_kg=Decimal("50.00"),
            mensaje="Manifestación API HU25",
        )
        negociacion = NegociacionLote.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_id,
            comprador_correo="comprador-hu25-api@example.com",
            manifestacion_interes=manifestacion,
            estado=NegociacionLote.EstadoNegociacion.ACEPTADA,
            cantidad_kg=Decimal("50.00"),
            precio_propuesto_por_kg=Decimal("18000.00"),
            precio_acordado_por_kg=Decimal("19000.00"),
        )
        AvanceNegociacion.objects.create(
            negociacion=negociacion,
            registrado_por_id=self.productor_id,
            estado=AvanceNegociacion.EstadoAvance.ACEPTADA,
            cantidad_kg=Decimal("50.00"),
            precio_por_kg=Decimal("19000.00"),
            observaciones="Avance API HU25",
        )
        VentaLote.objects.create(
            negociacion=negociacion,
            lote=self.lote,
            comprador_id=self.comprador_id,
            comprador_correo="comprador-hu25-api@example.com",
            cantidad_kg=Decimal("50.00"),
            precio_unitario_kg=Decimal("19000.00"),
            precio_total=Decimal("950000.00"),
            codigo_comprobante="VTA-HU25-ST2-0001",
        )
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)

        respuesta = self.client.get(
            reverse("api_lote_historial_comercial", kwargs={"pk": self.lote.pk})
        )

        self.assertEqual(respuesta.status_code, 200)
        payload = respuesta.json()
        tipos = [evento["tipo_operacion"] for evento in payload["eventos"]]
        self.assertIn("MANIFESTACION", tipos)
        self.assertIn("NEGOCIACION", tipos)
        self.assertIn("AVANCE_NEGOCIACION", tipos)
        self.assertIn("VENTA", tipos)
        self.assertEqual(payload["total_eventos"], 4)


class HU25ST3HistorialComercialWebTests(_RbacWebTestMixin, TestCase):
    """HU25-ST3 / SCRUM-281: vista web del historial comercial por lote."""

    def setUp(self):
        self._parchear_rbac_web()
        self.productor_id = uuid.uuid4()
        self.otro_productor_id = uuid.uuid4()
        self.comprador_id = uuid.uuid4()
        self.municipio = Municipio.objects.create(
            codigo="HU25-ST3-MUN",
            nombre="Municipio HU25 ST3",
            departamento="Norte de Santander",
        )
        self.finca = Finca.objects.create(
            nombre="Finca Web HU25",
            productor_id=self.productor_id,
            municipio=self.municipio,
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            fecha_cosecha=date(2026, 11, 10),
            cantidad_total=Decimal("100.00"),
            cantidad_disponible=Decimal("100.00"),
        )
        self.lote = Lote.objects.create(
            codigo="LOTE-HU25-ST3",
            cosecha=self.cosecha,
            cantidad=Decimal("50.00"),
        )
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)

    def test_mis_lotes_incluye_acceso_al_historial_comercial(self):
        respuesta = self.client.get(reverse("mis_lotes"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(
            respuesta,
            f"{reverse('lote_detalle', kwargs={'pk': self.lote.pk})}#historial-comercial",
        )
        self.assertContains(respuesta, "Comercial")

    def test_detalle_muestra_estado_vacio_informativo(self):
        respuesta = self.client.get(
            reverse("lote_detalle", kwargs={"pk": self.lote.pk})
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Historial comercial")
        self.assertContains(respuesta, "historial-comercial-vacio")
        self.assertContains(
            respuesta,
            "Este lote todavía no tiene operaciones comerciales registradas",
        )

    def test_detalle_muestra_operaciones_registradas(self):
        manifestacion = ManifestacionInteres.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_id,
            comprador_correo="comprador-hu25-web@example.com",
            cantidad_kg=Decimal("50.00"),
        )
        negociacion = NegociacionLote.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_id,
            comprador_correo="comprador-hu25-web@example.com",
            manifestacion_interes=manifestacion,
            estado=NegociacionLote.EstadoNegociacion.ACEPTADA,
            cantidad_kg=Decimal("50.00"),
            precio_propuesto_por_kg=Decimal("18000.00"),
            precio_acordado_por_kg=Decimal("19000.00"),
        )
        AvanceNegociacion.objects.create(
            negociacion=negociacion,
            registrado_por_id=self.productor_id,
            estado=AvanceNegociacion.EstadoAvance.ACEPTADA,
            cantidad_kg=Decimal("50.00"),
            precio_por_kg=Decimal("19000.00"),
        )

        respuesta = self.client.get(
            reverse("lote_detalle", kwargs={"pk": self.lote.pk})
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Manifestación")
        self.assertContains(respuesta, "Negociación")
        self.assertContains(respuesta, "Avance")
        self.assertContains(respuesta, "comprador-hu25-web@example.com")

    def test_detalle_muestra_informacion_visual_completa_de_cada_evento(self):
        manifestacion = ManifestacionInteres.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_id,
            comprador_correo="comprador-hu25-st5@example.com",
            cantidad_kg=Decimal("50.00"),
            mensaje="Manifestación con observación ST5",
        )
        negociacion = NegociacionLote.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_id,
            comprador_correo="comprador-hu25-st5@example.com",
            manifestacion_interes=manifestacion,
            estado=NegociacionLote.EstadoNegociacion.ACEPTADA,
            cantidad_kg=Decimal("50.00"),
            precio_propuesto_por_kg=Decimal("18000.00"),
            precio_acordado_por_kg=Decimal("19000.00"),
            observaciones="Negociación con observación ST5",
        )
        AvanceNegociacion.objects.create(
            negociacion=negociacion,
            registrado_por_id=self.productor_id,
            estado=AvanceNegociacion.EstadoAvance.ACEPTADA,
            cantidad_kg=Decimal("50.00"),
            precio_por_kg=Decimal("19000.00"),
            presupuesto=Decimal("950000.00"),
            fecha_estimada_cierre=date(2026, 12, 1),
            observaciones="Avance con observación ST5",
        )
        VentaLote.objects.create(
            negociacion=negociacion,
            lote=self.lote,
            comprador_id=self.comprador_id,
            comprador_correo="comprador-hu25-st5@example.com",
            cantidad_kg=Decimal("50.00"),
            precio_unitario_kg=Decimal("19000.00"),
            precio_total=Decimal("950000.00"),
            codigo_comprobante="VTA-HU25-ST5-0001",
            observaciones="Venta con observación ST5",
        )

        respuesta = self.client.get(
            reverse("lote_detalle", kwargs={"pk": self.lote.pk})
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Manifestación")
        self.assertContains(respuesta, "Negociación")
        self.assertContains(respuesta, "Avance")
        self.assertContains(respuesta, "Venta")
        self.assertContains(respuesta, "Manifestación con observación ST5")
        self.assertContains(respuesta, "Negociación con observación ST5")
        self.assertContains(respuesta, "Avance con observación ST5")
        self.assertContains(respuesta, "Venta con observación ST5")
        self.assertContains(respuesta, "01/12/2026")
        self.assertContains(respuesta, "VTA-HU25-ST5-0001")

    def test_detalle_rechaza_lote_de_otro_productor(self):
        self.client.logout()
        _iniciar_sesion_productor(self.client, usuario_id=self.otro_productor_id)

        respuesta = self.client.get(
            reverse("lote_detalle", kwargs={"pk": self.lote.pk})
        )

        self.assertEqual(respuesta.status_code, 404)


class HU25ST1HistorialSoloLecturaTests(TestCase):
    """HU25-ST1 / SCRUM-279: protección destructiva del historial comercial."""

    def setUp(self):
        self.productor_id = uuid.uuid4()
        self.comprador_id = uuid.uuid4()
        self.municipio = Municipio.objects.create(
            codigo="HU25-ST1-MUN",
            nombre="Municipio HU25 ST1",
            departamento="Norte de Santander",
        )
        self.finca = Finca.objects.create(
            nombre="Finca Historial Inmutable",
            productor_id=self.productor_id,
            municipio=self.municipio,
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            fecha_cosecha=date(2026, 11, 10),
            cantidad_total=Decimal("100.00"),
            cantidad_disponible=Decimal("100.00"),
        )
        self.lote = Lote.objects.create(
            codigo="LOTE-HU25-ST1",
            cosecha=self.cosecha,
            cantidad=Decimal("50.00"),
        )
        self.manifestacion = ManifestacionInteres.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_id,
            comprador_correo="comprador-hu25-st1@example.com",
            cantidad_kg=Decimal("50.00"),
        )
        self.negociacion = NegociacionLote.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_id,
            comprador_correo="comprador-hu25-st1@example.com",
            manifestacion_interes=self.manifestacion,
            estado=NegociacionLote.EstadoNegociacion.ACEPTADA,
            cantidad_kg=Decimal("50.00"),
            precio_propuesto_por_kg=Decimal("18000.00"),
            precio_acordado_por_kg=Decimal("19000.00"),
        )
        self.avance = AvanceNegociacion.objects.create(
            negociacion=self.negociacion,
            registrado_por_id=self.productor_id,
            estado=AvanceNegociacion.EstadoAvance.ACEPTADA,
            cantidad_kg=Decimal("50.00"),
            precio_por_kg=Decimal("19000.00"),
        )
        self.venta = VentaLote.objects.create(
            negociacion=self.negociacion,
            lote=self.lote,
            comprador_id=self.comprador_id,
            comprador_correo="comprador-hu25-st1@example.com",
            cantidad_kg=Decimal("50.00"),
            precio_unitario_kg=Decimal("19000.00"),
            precio_total=Decimal("950000.00"),
            codigo_comprobante="VTA-HU25-ST1-0001",
        )
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        self.url = reverse(
            "api_lote_historial_comercial",
            kwargs={"pk": self.lote.pk},
        )

    def test_endpoint_rechaza_delete_put_y_patch(self):
        respuesta_delete = self.client.delete(self.url)
        respuesta_put = self.client.put(self.url, data={}, content_type="application/json")
        respuesta_patch = self.client.patch(self.url, data={}, content_type="application/json")

        self.assertEqual(respuesta_delete.status_code, 405)
        self.assertEqual(respuesta_put.status_code, 405)
        self.assertEqual(respuesta_patch.status_code, 405)

    def test_modelos_comerciales_bloquean_borrado_fisico(self):
        registros = (
            self.manifestacion,
            self.negociacion,
            self.avance,
            self.venta,
        )

        for registro in registros:
            with self.subTest(modelo=registro.__class__.__name__):
                with self.assertRaises(ProtectedError):
                    registro.delete()

    def test_querysets_comerciales_bloquean_borrado_en_lote(self):
        querysets = (
            ManifestacionInteres.objects.filter(pk=self.manifestacion.pk),
            NegociacionLote.objects.filter(pk=self.negociacion.pk),
            AvanceNegociacion.objects.filter(pk=self.avance.pk),
            VentaLote.objects.filter(pk=self.venta.pk),
        )

        for queryset in querysets:
            with self.subTest(modelo=queryset.model.__name__):
                with self.assertRaises(ProtectedError):
                    queryset.delete()


class HU25ST6HistorialComercialFuncionalTests(_RbacWebTestMixin, TestCase):
    """HU25-ST6 / SCRUM-284: pruebas funcionales completas del historial."""

    def setUp(self):
        self._parchear_rbac_web()
        self.productor_id = uuid.uuid4()
        self.otro_productor_id = uuid.uuid4()
        self.comprador_a_id = uuid.uuid4()
        self.comprador_b_id = uuid.uuid4()

        self.municipio = Municipio.objects.create(
            codigo="HU25-ST6-MUN",
            nombre="Municipio HU25 ST6",
            departamento="Norte de Santander",
        )
        self.finca = Finca.objects.create(
            nombre="Finca Pruebas HU25",
            productor_id=self.productor_id,
            municipio=self.municipio,
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            fecha_cosecha=date(2026, 11, 10),
            cantidad_total=Decimal("100.00"),
            cantidad_disponible=Decimal("100.00"),
        )
        self.lote = Lote.objects.create(
            codigo="LOTE-HU25-ST6",
            cosecha=self.cosecha,
            cantidad=Decimal("50.00"),
        )
        self.url_api = reverse(
            "api_lote_historial_comercial",
            kwargs={"pk": self.lote.pk},
        )
        self.url_web = reverse(
            "lote_detalle",
            kwargs={"pk": self.lote.pk},
        )

    def test_lote_sin_operaciones_muestra_historial_vacio(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)

        respuesta_api = self.client.get(self.url_api)
        respuesta_web = self.client.get(self.url_web)

        self.assertEqual(respuesta_api.status_code, 200)
        self.assertEqual(respuesta_api.json()["eventos"], [])
        self.assertEqual(respuesta_api.json()["total_eventos"], 0)
        self.assertEqual(respuesta_web.status_code, 200)
        self.assertContains(respuesta_web, "Este lote todavía no tiene operaciones comerciales registradas")

    def test_lote_con_multiples_operaciones_y_venta_devuelve_todo_cronologicamente(self):
        manifestacion_a = ManifestacionInteres.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_a_id,
            comprador_correo="comprador-a-hu25@example.com",
            cantidad_kg=Decimal("20.00"),
            mensaje="Primera manifestación",
        )
        negociacion_a = NegociacionLote.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_a_id,
            comprador_correo="comprador-a-hu25@example.com",
            manifestacion_interes=manifestacion_a,
            estado=NegociacionLote.EstadoNegociacion.ACEPTADA,
            cantidad_kg=Decimal("20.00"),
            precio_propuesto_por_kg=Decimal("18000.00"),
            precio_acordado_por_kg=Decimal("19000.00"),
        )
        AvanceNegociacion.objects.create(
            negociacion=negociacion_a,
            registrado_por_id=self.productor_id,
            estado=AvanceNegociacion.EstadoAvance.ABIERTA,
            cantidad_kg=Decimal("20.00"),
            precio_por_kg=Decimal("18500.00"),
            observaciones="Avance inicial",
        )
        AvanceNegociacion.objects.create(
            negociacion=negociacion_a,
            registrado_por_id=self.productor_id,
            estado=AvanceNegociacion.EstadoAvance.ACEPTADA,
            cantidad_kg=Decimal("20.00"),
            precio_por_kg=Decimal("19000.00"),
            observaciones="Avance aceptado",
        )

        manifestacion_b = ManifestacionInteres.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_b_id,
            comprador_correo="comprador-b-hu25@example.com",
            cantidad_kg=Decimal("30.00"),
            mensaje="Segunda manifestación",
        )
        negociacion_b = NegociacionLote.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_b_id,
            comprador_correo="comprador-b-hu25@example.com",
            manifestacion_interes=manifestacion_b,
            estado=NegociacionLote.EstadoNegociacion.ACEPTADA,
            cantidad_kg=Decimal("30.00"),
            precio_propuesto_por_kg=Decimal("20000.00"),
            precio_acordado_por_kg=Decimal("20000.00"),
        )
        VentaLote.objects.create(
            negociacion=negociacion_b,
            lote=self.lote,
            comprador_id=self.comprador_b_id,
            comprador_correo="comprador-b-hu25@example.com",
            cantidad_kg=Decimal("30.00"),
            precio_unitario_kg=Decimal("20000.00"),
            precio_total=Decimal("600000.00"),
            codigo_comprobante="VTA-HU25-ST6-0001",
            observaciones="Venta cerrada",
        )

        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        respuesta = self.client.get(self.url_api)

        self.assertEqual(respuesta.status_code, 200)
        eventos = respuesta.json()["eventos"]
        tipos = [evento["tipo_operacion"] for evento in eventos]
        fechas = [evento["fecha"] for evento in eventos]

        self.assertIn("MANIFESTACION", tipos)
        self.assertIn("NEGOCIACION", tipos)
        self.assertIn("AVANCE_NEGOCIACION", tipos)
        self.assertIn("VENTA", tipos)
        self.assertGreaterEqual(tipos.count("AVANCE_NEGOCIACION"), 2)
        self.assertGreaterEqual(tipos.count("MANIFESTACION"), 2)
        self.assertGreaterEqual(tipos.count("NEGOCIACION"), 2)
        self.assertEqual(fechas, sorted(fechas))
        self.assertEqual(
            respuesta.json()["total_eventos"],
            len(eventos),
        )

    def test_api_isola_historial_de_otro_productor(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.otro_productor_id)

        respuesta = self.client.get(self.url_api)

        self.assertEqual(respuesta.status_code, 403)
        self.assertIn("permiso", respuesta.json()["detalles"])

    def test_eliminacion_fisica_de_operaciones_comerciales_es_rechazada(self):
        manifestacion = ManifestacionInteres.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_a_id,
            comprador_correo="comprador-hu25-st6@example.com",
        )
        negociacion = NegociacionLote.objects.create(
            lote=self.lote,
            comprador_id=self.comprador_a_id,
            comprador_correo="comprador-hu25-st6@example.com",
            manifestacion_interes=manifestacion,
            estado=NegociacionLote.EstadoNegociacion.ACEPTADA,
            cantidad_kg=Decimal("20.00"),
            precio_propuesto_por_kg=Decimal("19000.00"),
            precio_acordado_por_kg=Decimal("19000.00"),
        )

        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)

        for metodo in (
            lambda: self.client.delete(self.url_api),
            lambda: self.client.put(self.url_api, data={}, content_type="application/json"),
            lambda: self.client.patch(self.url_api, data={}, content_type="application/json"),
        ):
            respuesta = metodo()
            self.assertEqual(respuesta.status_code, 405)

        with self.assertRaises(ProtectedError):
            manifestacion.delete()
        with self.assertRaises(ProtectedError):
            negociacion.delete()

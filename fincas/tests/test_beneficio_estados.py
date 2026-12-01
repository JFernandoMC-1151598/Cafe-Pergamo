"""Pruebas unitarias de Etapas de Beneficio, Estados de Lote y Flujo de Producción."""

import uuid
from unittest.mock import patch

from datetime import (
    date,
    datetime,
)
from decimal import Decimal
from django import forms as forms_module
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db.models.deletion import ProtectedError
from django.test import (
    Client,
    TestCase,
)
from django.urls import reverse
from django.utils import timezone
from fincas.forms import EtapaBeneficioForm
from fincas.models import (
    CaracteristicasCalidad,
    Cosecha,
    EtapaBeneficio,
    Finca,
    Lote,
    ManifestacionInteres,
    Municipio,
)
from fincas.services import (
    cambiar_estado_lote,
    crear_lote,
    publicar_lote_en_catalogo,
    registrar_etapa_beneficio,
    resumen_panel_productor,
    resumen_flujo_produccion,
    resumen_trazabilidad_productor,
)
from catalogos.models import (
    EstadoLote,
    ProcesoBeneficio,
)
from .base import (
    _RbacWebTestMixin,
    _iniciar_sesion_con_rol,
    _iniciar_sesion_productor,
    _iniciar_sesion_comprador,
    FixtureEstadosLoteBase,
)


class EtapasBeneficioHU14Tests(_RbacWebTestMixin, TestCase):
    """
    Subtareas:
    - SCRUM-148 / HU14-ST1: Diseñar la interfaz para capturar etapas de beneficio.
    - SCRUM-149 / HU14-ST2: Mostrar el historial de beneficio del lote.
    """

    def setUp(self):
        self.client = Client()
        self._parchear_rbac_web()
        self.municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first()
        self.productor_id = uuid.uuid4()
        self.finca = Finca.objects.create(
            nombre="Finca El Mirador",
            productor_id=self.productor_id,
            municipio=self.municipio,
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            fecha_cosecha="2026-09-01",
            cantidad_total=Decimal("300.00"),
        )
        self.lote = Lote.objects.create(
            codigo="LOTEHU14",
            cosecha=self.cosecha,
            cantidad=Decimal("100.00"),
            estado_lote=EstadoLote.objects.get_or_create(
                codigo="BENEFICIO", defaults={"nombre": "En Beneficio", "activo": True}
            )[0],
        )
        self.url_detalle = reverse("lote_detalle", kwargs={"pk": self.lote.pk})
        self.url_registro = reverse("lote_etapa_registro", kwargs={"pk": self.lote.pk})

    # ---------------------------- HU14-ST1 ----------------------------
    def test_formulario_ofrece_solo_etapas_validas_de_la_lista(self):
        form = EtapaBeneficioForm()
        valores = [valor for valor, _ in form.fields["etapa"].choices if valor]
        self.assertEqual(
            valores, ["DESPULPADO", "FERMENTACION", "LAVADO", "SECADO"]
        )
        self.assertIsInstance(form.fields["etapa"].widget, forms_module.Select)

    def test_formulario_rechaza_etapa_en_texto_libre(self):
        form = EtapaBeneficioForm(data={"etapa": "Tostado", "fecha": "2026-09-05"})
        self.assertFalse(form.is_valid())
        self.assertIn("etapa", form.errors)

    def test_formulario_exige_fecha(self):
        form = EtapaBeneficioForm(data={"etapa": "LAVADO", "fecha": ""})
        self.assertFalse(form.is_valid())
        self.assertIn("La fecha de la etapa es obligatoria.", form.errors["fecha"])

    def test_formulario_observaciones_son_opcionales(self):
        form = EtapaBeneficioForm(data={"etapa": "SECADO", "fecha": "2026-09-05"})
        self.assertTrue(form.is_valid(), form.errors)

    def test_registro_sin_sesion_redirige_a_login(self):
        response = self.client.get(self.url_registro)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_pantalla_registro_muestra_contexto_del_lote_y_campos(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.get(self.url_registro)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "LOTEHU14")
        self.assertContains(response, "Finca El Mirador")
        self.assertContains(response, 'id="id_etapa"')
        self.assertContains(response, 'type="date"')
        self.assertContains(response, 'id="id_observaciones"')
        # Fecha marcada visualmente como obligatoria
        self.assertContains(response, 'Fecha de la etapa <span class="text-danger">*</span>', html=False)

    def test_registro_valido_guarda_etapa_y_redirige_al_historial(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.post(
            self.url_registro,
            {"etapa": "DESPULPADO", "fecha": "2026-09-02", "observaciones": "  Despulpado el mismo día  "},
        )
        self.assertRedirects(response, self.url_detalle)
        etapa = EtapaBeneficio.objects.get(lote=self.lote)
        self.assertEqual(etapa.etapa, EtapaBeneficio.TipoEtapa.DESPULPADO)
        self.assertEqual(str(etapa.fecha), "2026-09-02")
        self.assertEqual(etapa.observaciones, "Despulpado el mismo día")

    def test_registro_invalido_no_guarda_y_muestra_errores(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.post(self.url_registro, {"etapa": "", "fecha": ""})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(EtapaBeneficio.objects.exists())
        self.assertContains(response, "Debe seleccionar la etapa de beneficio.")
        self.assertContains(response, "La fecha de la etapa es obligatoria.")

    def test_no_permite_registrar_etapa_en_lote_de_otro_productor(self):
        _iniciar_sesion_productor(self.client)
        response = self.client.post(
            self.url_registro, {"etapa": "LAVADO", "fecha": "2026-09-03"}
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(EtapaBeneficio.objects.exists())

    def test_mis_lotes_enlaza_historial_y_nueva_etapa(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.get(reverse("mis_lotes"))
        self.assertContains(response, self.url_detalle)
        # Un solo botón "Estado" (cambiar estado + registrar etapa), sin botón "Etapa" aparte.
        self.assertContains(response, reverse("lote_cambiar_estado", kwargs={"pk": self.lote.pk}))
        # La alerta de publicación incluye navegación directa al formulario de etapas.
        self.assertContains(response, f'href="{self.url_registro}"')

    # ---------------------------- HU14-ST2 ----------------------------
    def test_historial_vacio_muestra_estado_claro(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.get(self.url_detalle)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "todavía no tiene etapas de beneficio registradas")

    def test_historial_muestra_etapas_en_orden_cronologico(self):
        # Se registran desordenadas a propósito
        EtapaBeneficio.objects.create(lote=self.lote, etapa="SECADO", fecha="2026-09-10", observaciones="Secado en marquesina")
        EtapaBeneficio.objects.create(lote=self.lote, etapa="DESPULPADO", fecha="2026-09-02")
        EtapaBeneficio.objects.create(lote=self.lote, etapa="FERMENTACION", fecha="2026-09-03", observaciones="18 horas")
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.get(self.url_detalle)
        self.assertEqual(response.status_code, 200)
        etapas = list(response.context["etapas"])
        self.assertEqual(
            [e.etapa for e in etapas], ["DESPULPADO", "FERMENTACION", "SECADO"]
        )
        contenido = response.content.decode()
        self.assertLess(contenido.index("Despulpado"), contenido.index("Fermentación"))
        self.assertLess(contenido.index("Fermentación"), contenido.index("Secado</span>"))
        self.assertContains(response, "10/09/2026")
        self.assertContains(response, "Secado en marquesina")
        self.assertContains(response, "18 horas")
        self.assertNotContains(response, "todavía no tiene etapas de beneficio registradas")

    def test_historial_misma_fecha_respeta_orden_de_registro(self):
        EtapaBeneficio.objects.create(lote=self.lote, etapa="FERMENTACION", fecha="2026-09-03")
        EtapaBeneficio.objects.create(lote=self.lote, etapa="LAVADO", fecha="2026-09-03")
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.get(self.url_detalle)
        self.assertEqual(
            [e.etapa for e in response.context["etapas"]], ["FERMENTACION", "LAVADO"]
        )

    def test_historial_solo_muestra_etapas_del_lote_consultado(self):
        otro_lote = Lote.objects.create(codigo="LOTEOTRO", cosecha=self.cosecha, cantidad=Decimal("50.00"))
        EtapaBeneficio.objects.create(lote=otro_lote, etapa="LAVADO", fecha="2026-09-04", observaciones="De otro lote")
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.get(self.url_detalle)
        self.assertNotContains(response, "De otro lote")
        self.assertContains(response, "todavía no tiene etapas de beneficio registradas")

    def test_historial_de_lote_ajeno_responde_404(self):
        _iniciar_sesion_productor(self.client)
        response = self.client.get(self.url_detalle)
        self.assertEqual(response.status_code, 404)


class ReglasRegistroEtapasHU14ST3ST4Tests(_RbacWebTestMixin, TestCase):
    """
    Subtareas:
    - SCRUM-152 / HU14-ST3: Validar reglas de registro de etapas.
    - SCRUM-150 / HU14-ST4: Implementar la lógica de negocio para registrar etapas.
    """

    def setUp(self):
        self.client = Client()
        self._parchear_rbac_web()
        self.municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first()
        self.productor_id = uuid.uuid4()
        self.finca = Finca.objects.create(
            nombre="Finca La Loma", productor_id=self.productor_id, municipio=self.municipio
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca, fecha_cosecha="2026-09-01", cantidad_total=Decimal("300.00")
        )
        self.lote = Lote.objects.create(
            codigo="LOTEST34", cosecha=self.cosecha, cantidad=Decimal("100.00"),
            estado_lote=EstadoLote.objects.get_or_create(
                codigo="BENEFICIO", defaults={"nombre": "En Beneficio", "activo": True}
            )[0],
        )
        self.url_registro = reverse("lote_etapa_registro", kwargs={"pk": self.lote.pk})
        self.url_detalle = reverse("lote_detalle", kwargs={"pk": self.lote.pk})

    def _datos(self, **extra):
        datos = {"lote_o_id": self.lote, "etapa": "LAVADO", "fecha": "2026-09-05", "observaciones": "ok"}
        datos.update(extra)
        return datos

    # ------------------------------ ST3 ------------------------------
    def test_rechaza_etapa_sin_fecha(self):
        with self.assertRaises(ValidationError) as ctx:
            registrar_etapa_beneficio(**self._datos(fecha=None))
        self.assertIn("fecha", ctx.exception.message_dict)
        self.assertEqual(
            ctx.exception.message_dict["fecha"], ["La fecha de la etapa es obligatoria."]
        )
        self.assertFalse(EtapaBeneficio.objects.exists())

    def test_rechaza_etapa_fuera_de_la_lista(self):
        with self.assertRaises(ValidationError) as ctx:
            registrar_etapa_beneficio(**self._datos(etapa="TOSTADO"))
        self.assertIn("etapa", ctx.exception.message_dict)
        self.assertFalse(EtapaBeneficio.objects.exists())

    def test_rechaza_etapa_vacia(self):
        with self.assertRaises(ValidationError) as ctx:
            registrar_etapa_beneficio(**self._datos(etapa=""))
        self.assertIn("etapa", ctx.exception.message_dict)

    def test_rechaza_observaciones_demasiado_largas(self):
        with self.assertRaises(ValidationError) as ctx:
            registrar_etapa_beneficio(**self._datos(observaciones="x" * 501))
        self.assertIn("observaciones", ctx.exception.message_dict)
        self.assertFalse(EtapaBeneficio.objects.exists())

    def test_acepta_observaciones_en_el_limite(self):
        etapa = registrar_etapa_beneficio(**self._datos(observaciones="x" * 500))
        self.assertEqual(len(etapa.observaciones), 500)

    def test_rechaza_observaciones_con_caracteres_de_control(self):
        for texto in ["hola\x00mundo", "texto\x07", "otro\x1b[31m"]:
            with self.subTest(texto=texto):
                with self.assertRaises(ValidationError) as ctx:
                    registrar_etapa_beneficio(**self._datos(observaciones=texto))
                self.assertIn("observaciones", ctx.exception.message_dict)
        self.assertFalse(EtapaBeneficio.objects.exists())

    def test_acepta_saltos_de_linea_y_tabulaciones_en_observaciones(self):
        etapa = registrar_etapa_beneficio(**self._datos(observaciones="Línea 1\nLínea 2\tfin"))
        self.assertEqual(etapa.observaciones, "Línea 1\nLínea 2\tfin")

    def test_formulario_web_aplica_las_mismas_reglas_de_observaciones(self):
        form = EtapaBeneficioForm(data={"etapa": "LAVADO", "fecha": "2026-09-05", "observaciones": "x" * 501})
        self.assertFalse(form.is_valid())
        self.assertIn("observaciones", form.errors)
        form = EtapaBeneficioForm(data={"etapa": "LAVADO", "fecha": "2026-09-05", "observaciones": "a\x00b"})
        self.assertFalse(form.is_valid())

    def test_formulario_web_limita_longitud_en_el_navegador(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.get(self.url_registro)
        self.assertContains(response, 'maxlength="500"')

    def test_pantalla_muestra_error_de_observaciones_largas(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.post(
            self.url_registro, {"etapa": "LAVADO", "fecha": "2026-09-05", "observaciones": "x" * 501}
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "no pueden superar 500 caracteres")
        self.assertFalse(EtapaBeneficio.objects.exists())

    # ------------------------------ ST4 ------------------------------
    def test_registro_valido_queda_guardado_y_asociado_al_lote(self):
        etapa = registrar_etapa_beneficio(**self._datos(observaciones="  Lavado completo  "))
        self.assertEqual(etapa.lote, self.lote)
        self.assertEqual(etapa.etapa, "LAVADO")
        self.assertEqual(str(etapa.fecha), "2026-09-05")
        self.assertEqual(etapa.observaciones, "Lavado completo")
        self.assertTrue(etapa.activo)
        self.assertEqual(self.lote.etapas_beneficio.count(), 1)

    def test_acepta_id_del_lote_en_lugar_del_objeto(self):
        etapa = registrar_etapa_beneficio(**self._datos(lote_o_id=self.lote.pk))
        self.assertEqual(etapa.lote_id, self.lote.pk)

    def test_lote_inexistente_se_rechaza(self):
        with self.assertRaises(ValidationError) as ctx:
            registrar_etapa_beneficio(**self._datos(lote_o_id=999999))
        self.assertIn("lote", ctx.exception.message_dict)

    def test_lote_inactivo_se_rechaza(self):
        Lote.objects.filter(pk=self.lote.pk).update(activo=False)
        lote = Lote.objects.get(pk=self.lote.pk)
        with self.assertRaises(ValidationError) as ctx:
            registrar_etapa_beneficio(**self._datos(lote_o_id=lote))
        self.assertIn("lote", ctx.exception.message_dict)
        self.assertFalse(EtapaBeneficio.objects.exists())

    def test_lote_de_otro_productor_se_rechaza(self):
        with self.assertRaises(ValidationError) as ctx:
            registrar_etapa_beneficio(**self._datos(productor_id=uuid.uuid4()))
        self.assertIn("permiso", ctx.exception.message_dict)
        self.assertFalse(EtapaBeneficio.objects.exists())

    def test_productor_dueno_puede_registrar(self):
        etapa = registrar_etapa_beneficio(**self._datos(productor_id=self.productor_id))
        self.assertEqual(etapa.lote, self.lote)

    def test_operacion_atomica_no_guarda_nada_si_falla(self):
        EtapaBeneficio.objects.create(lote=self.lote, etapa="DESPULPADO", fecha="2026-09-02")
        antes = EtapaBeneficio.objects.count()
        with self.assertRaises(ValidationError):
            registrar_etapa_beneficio(**self._datos(fecha="no-es-fecha"))
        with self.assertRaises(ValidationError):
            registrar_etapa_beneficio(**self._datos(observaciones="x" * 501))
        self.assertEqual(EtapaBeneficio.objects.count(), antes)

    def test_si_el_guardado_falla_no_queda_informacion_parcial(self):
        antes = EtapaBeneficio.objects.count()
        with patch.object(EtapaBeneficio, "save", side_effect=IntegrityError("fallo simulado")):
            with self.assertRaises(IntegrityError):
                registrar_etapa_beneficio(**self._datos())
        self.assertEqual(EtapaBeneficio.objects.count(), antes)

    def test_etapa_registrada_aparece_de_inmediato_en_el_historial(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.post(
            self.url_registro,
            {"etapa": "FERMENTACION", "fecha": "2026-09-03", "observaciones": "18 horas en tanque"},
            follow=True,
        )
        self.assertEqual(response.redirect_chain[-1][0], self.url_detalle)
        self.assertContains(response, "Fermentación")
        self.assertContains(response, "18 horas en tanque")
        self.assertContains(response, "03/09/2026")
        self.assertNotContains(response, "todavía no tiene etapas de beneficio registradas")

    def test_vista_web_usa_validacion_de_backend_aunque_el_formulario_pase(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        Lote.objects.filter(pk=self.lote.pk).update(activo=False)
        response = self.client.post(self.url_registro, {"etapa": "LAVADO", "fecha": "2026-09-05"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(EtapaBeneficio.objects.exists())

    # ------------------- RNF-14: sin eliminación física -------------------
    def test_eliminar_una_etapa_solo_la_inactiva(self):
        etapa = registrar_etapa_beneficio(**self._datos())
        etapa.delete()
        self.assertTrue(EtapaBeneficio.objects.filter(pk=etapa.pk).exists())
        etapa.refresh_from_db()
        self.assertFalse(etapa.activo)

    def test_eliminar_un_queryset_de_etapas_solo_las_inactiva(self):
        registrar_etapa_beneficio(**self._datos())
        registrar_etapa_beneficio(**self._datos(etapa="SECADO", fecha="2026-09-09"))
        self.lote.etapas_beneficio.all().delete()
        self.assertEqual(EtapaBeneficio.objects.count(), 2)
        self.assertEqual(EtapaBeneficio.objects.filter(activo=True).count(), 0)

    def test_historial_oculta_etapas_inactivas(self):
        etapa = registrar_etapa_beneficio(**self._datos(observaciones="Observación inactiva"))
        etapa.delete()
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.get(self.url_detalle)
        self.assertNotContains(response, "Observación inactiva")
        self.assertContains(response, "todavía no tiene etapas de beneficio registradas")

    def test_no_se_puede_borrar_un_lote_con_etapas(self):
        registrar_etapa_beneficio(**self._datos())
        with self.assertRaises(ProtectedError):
            self.lote.delete()
        self.assertTrue(Lote.objects.filter(pk=self.lote.pk).exists())
        self.assertEqual(EtapaBeneficio.objects.count(), 1)


class EstadoLoteYEtapaBeneficioTests(FixtureEstadosLoteBase):
    """
    HU14 (SCRUM-18) - La etapa de beneficio solo existe cuando el estado del
    lote es "En Beneficio": se pide al crear el lote en ese estado o al
    cambiarle el estado, y solo se registran etapas mientras esté en él.
    """

    # ------------------------- crear_lote -------------------------
    def test_crear_lote_siempre_nace_en_recoleccion(self):
        lote = crear_lote(cosecha_id=self.cosecha.pk, cantidad=Decimal("100.00"), codigo="LOTEEST01")
        self.assertEqual(lote.estado_lote, self.recoleccion)
        lote = crear_lote(
            cosecha_id=self.cosecha.pk, cantidad=Decimal("100.00"), codigo="LOTEEST02",
            estado_lote_id=self.recoleccion.pk,
        )
        self.assertEqual(lote.estado_lote, self.recoleccion)
        self.assertFalse(EtapaBeneficio.objects.exists())

    def test_crear_lote_en_otro_estado_se_rechaza_y_no_deja_nada(self):
        for destino in (self.beneficio, self.almacenado, self.secado):
            with self.assertRaises(ValidationError) as ctx:
                crear_lote(
                    cosecha_id=self.cosecha.pk, cantidad=Decimal("100.00"), codigo="LOTEEST03",
                    estado_lote_id=destino.pk,
                )
            self.assertIn("Recolección", ctx.exception.message_dict["estado_lote"][0])
        self.assertFalse(Lote.objects.filter(codigo="LOTEEST03").exists())
        self.cosecha.refresh_from_db()
        self.assertEqual(self.cosecha.cantidad_disponible, Decimal("1000.00"))

    def test_pasar_a_beneficio_sin_fecha_usa_hoy(self):
        lote = self._lote("LOTEEST02B", self.recoleccion)
        cambiar_estado_lote(
            lote_o_id=lote, estado_lote_id=self.beneficio.pk, etapa_beneficio="LAVADO",
            productor_id=self.productor_id,
        )
        self.assertEqual(EtapaBeneficio.objects.get(lote=lote).fecha, timezone.localdate())

    def test_crear_lote_en_otro_estado_rechaza_la_etapa(self):
        with self.assertRaises(ValidationError) as ctx:
            self._lote("LOTEEST04", self.recoleccion, etapa_beneficio="LAVADO")
        self.assertIn("etapa_beneficio", ctx.exception.message_dict)

    def test_crear_lote_con_etapa_invalida_no_deja_nada_a_medias(self):
        with self.assertRaises(ValidationError):
            self._lote("LOTEEST05", self.recoleccion, etapa_beneficio="TOSTADO")
        self.assertFalse(Lote.objects.filter(codigo="LOTEEST05").exists())
        self.cosecha.refresh_from_db()
        self.assertEqual(self.cosecha.cantidad_disponible, Decimal("1000.00"))

    # ------------------- registrar_etapa_beneficio -------------------
    def test_no_se_registran_etapas_si_el_lote_no_esta_en_beneficio(self):
        lote = self._lote("LOTEEST06", self.recoleccion)
        with self.assertRaises(ValidationError) as ctx:
            registrar_etapa_beneficio(
                lote_o_id=lote, etapa="DESPULPADO", fecha=date(2026, 10, 5),
                productor_id=self.productor_id,
            )
        self.assertIn("lote", ctx.exception.message_dict)
        self.assertFalse(EtapaBeneficio.objects.filter(lote=lote).exists())

    # ------------------------ cambiar_estado_lote ------------------------
    def test_cambiar_a_beneficio_exige_etapa_y_no_cambia_el_estado_si_falta(self):
        lote = self._lote("LOTEEST07", self.recoleccion)
        with self.assertRaises(ValidationError) as ctx:
            cambiar_estado_lote(
                lote_o_id=lote, estado_lote_id=self.beneficio.pk, productor_id=self.productor_id
            )
        self.assertIn("etapa_beneficio", ctx.exception.message_dict)
        lote.refresh_from_db()
        self.assertEqual(lote.estado_lote, self.recoleccion)

    def test_cambiar_a_beneficio_con_etapa_actualiza_estado_y_registra_la_etapa(self):
        lote = self._lote("LOTEEST08", self.recoleccion)
        cambiar_estado_lote(
            lote_o_id=lote, estado_lote_id=self.beneficio.pk,
            etapa_beneficio="DESPULPADO", fecha_etapa=date(2026, 10, 6),
            observaciones="Despulpado en la mañana", productor_id=self.productor_id,
        )
        lote.refresh_from_db()
        self.assertEqual(lote.estado_lote, self.beneficio)
        etapa = EtapaBeneficio.objects.get(lote=lote)
        self.assertEqual((etapa.etapa, etapa.observaciones), ("DESPULPADO", "Despulpado en la mañana"))

    def test_en_beneficio_se_pueden_agregar_mas_etapas_sin_cambiar_el_estado(self):
        lote = self._lote("LOTEEST09", self.beneficio, etapa_beneficio="DESPULPADO", fecha_etapa=date(2026, 10, 5))
        cambiar_estado_lote(
            lote_o_id=lote, estado_lote_id=self.beneficio.pk,
            etapa_beneficio="FERMENTACION", fecha_etapa=date(2026, 10, 6),
            productor_id=self.productor_id,
        )
        lote.refresh_from_db()
        self.assertEqual(lote.estado_lote, self.beneficio)
        self.assertEqual(EtapaBeneficio.objects.filter(lote=lote).count(), 2)

    def test_pasar_a_otro_estado_no_pide_etapa(self):
        lote = self._lote("LOTEEST10", self.beneficio, etapa_beneficio="SECADO", fecha_etapa=date(2026, 10, 5))
        cambiar_estado_lote(
            lote_o_id=lote, estado_lote_id=self.almacenado.pk, productor_id=self.productor_id
        )
        lote.refresh_from_db()
        self.assertEqual(lote.estado_lote, self.almacenado)

    def test_pasar_a_otro_estado_rechaza_una_etapa(self):
        lote = self._lote("LOTEEST11", self.recoleccion)
        with self.assertRaises(ValidationError) as ctx:
            cambiar_estado_lote(
                lote_o_id=lote, estado_lote_id=self.almacenado.pk,
                etapa_beneficio="SECADO", productor_id=self.productor_id,
            )
        self.assertIn("etapa_beneficio", ctx.exception.message_dict)

    def test_el_estado_no_puede_retroceder(self):
        lote = self._lote("LOTEEST12", self.almacenado)
        with self.assertRaises(ValidationError) as ctx:
            cambiar_estado_lote(
                lote_o_id=lote, estado_lote_id=self.recoleccion.pk, productor_id=self.productor_id
            )
        self.assertIn("estado_lote", ctx.exception.message_dict)
        lote.refresh_from_db()
        self.assertEqual(lote.estado_lote, self.almacenado)

    def test_no_se_puede_cambiar_al_mismo_estado_salvo_en_beneficio(self):
        lote = self._lote("LOTEEST13", self.almacenado)
        with self.assertRaises(ValidationError):
            cambiar_estado_lote(
                lote_o_id=lote, estado_lote_id=self.almacenado.pk, productor_id=self.productor_id
            )

    def test_otro_productor_no_puede_cambiar_el_estado(self):
        lote = self._lote("LOTEEST14", self.recoleccion)
        with self.assertRaises(ValidationError) as ctx:
            cambiar_estado_lote(
                lote_o_id=lote, estado_lote_id=self.almacenado.pk, productor_id=uuid.uuid4()
            )
        self.assertIn("permiso", ctx.exception.message_dict)

    def test_si_la_etapa_es_invalida_el_estado_no_cambia(self):
        lote = self._lote("LOTEEST15", self.recoleccion)
        with self.assertRaises(ValidationError):
            cambiar_estado_lote(
                lote_o_id=lote, estado_lote_id=self.beneficio.pk,
                etapa_beneficio="TOSTADO", productor_id=self.productor_id,
            )
        lote.refresh_from_db()
        self.assertEqual(lote.estado_lote, self.recoleccion)

    # ----------------------------- vistas web -----------------------------
    def test_pantalla_cambiar_estado_muestra_el_bloque_condicional_de_etapa(self):
        lote = self._lote("LOTEEST16", self.recoleccion)
        resp = self.client.get(reverse("lote_cambiar_estado", kwargs={"pk": lote.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'id="bloque-etapa-beneficio"')
        self.assertContains(resp, "id_etapa_beneficio")

    def test_vista_cambiar_estado_a_beneficio_con_etapa_guarda_y_redirige(self):
        lote = self._lote("LOTEEST17", self.recoleccion)
        url = reverse("lote_cambiar_estado", kwargs={"pk": lote.pk})
        resp = self.client.post(url, {
            "estado_lote": self.beneficio.pk, "etapa_beneficio": "LAVADO",
            "fecha_etapa": "2026-10-07", "observaciones": "",
        })
        self.assertRedirects(resp, reverse("lote_detalle", kwargs={"pk": lote.pk}))
        lote.refresh_from_db()
        self.assertEqual(lote.estado_lote, self.beneficio)
        self.assertEqual(EtapaBeneficio.objects.get(lote=lote).etapa, "LAVADO")

    def test_vista_cambiar_estado_a_beneficio_sin_etapa_muestra_error(self):
        lote = self._lote("LOTEEST18", self.recoleccion)
        url = reverse("lote_cambiar_estado", kwargs={"pk": lote.pk})
        resp = self.client.post(url, {"estado_lote": self.beneficio.pk, "fecha_etapa": "2026-10-07"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Debe indicar la etapa de beneficio")
        lote.refresh_from_db()
        self.assertEqual(lote.estado_lote, self.recoleccion)

    def test_pantalla_de_etapas_redirige_a_cambiar_estado_si_no_esta_en_beneficio(self):
        lote = self._lote("LOTEEST19", self.recoleccion)
        resp = self.client.get(reverse("lote_etapa_registro", kwargs={"pk": lote.pk}))
        self.assertRedirects(
            resp, reverse("lote_cambiar_estado", kwargs={"pk": lote.pk}), fetch_redirect_response=False
        )

    def test_formulario_de_registro_de_lote_no_incluye_el_bloque_de_beneficio(self):
        resp = self.client.get(reverse("lote_registro"))
        self.assertNotContains(resp, 'id="bloque-etapa-beneficio"')
        self.assertNotContains(resp, 'id="id_estado_lote"')
        self.assertContains(resp, "Recolección")

    def test_registro_web_de_lote_aunque_manden_beneficio_crea_en_recoleccion_sin_etapas(self):
        resp = self.client.post(reverse("lote_registro"), {
            "cosecha": self.cosecha.pk, "proceso_beneficio": self.proceso.pk,
            "estado_lote": self.beneficio.pk, "cantidad": "50.00", "codigo": "LOTEEST20",
            # Un cliente que mande estado, proceso o etapa de más no debe cambiar el resultado.
            "etapa_beneficio": "DESPULPADO", "fecha_etapa": "2026-10-05",
        })
        self.assertEqual(resp.status_code, 302)
        lote = Lote.objects.get(codigo="LOTEEST20")
        self.assertEqual(lote.estado_lote, self.recoleccion)
        self.assertIsNone(lote.proceso_beneficio)
        self.assertFalse(EtapaBeneficio.objects.filter(lote=lote).exists())

    def test_registro_web_de_lote_en_recoleccion_no_pide_etapa(self):
        resp = self.client.post(reverse("lote_registro"), {
            "cosecha": self.cosecha.pk, "cantidad": "50.00", "codigo": "LOTEEST22",
        })
        self.assertEqual(resp.status_code, 302)
        lote = Lote.objects.get(codigo="LOTEEST22")
        self.assertEqual(lote.estado_lote, self.recoleccion)
        self.assertFalse(EtapaBeneficio.objects.filter(lote=lote).exists())

    # ------------------- El secado es una etapa, no un estado -------------------
    def test_el_estado_en_secado_ya_no_se_puede_elegir_ni_se_ofrece(self):
        lote = self._lote("LOTEEST23", self.recoleccion)
        with self.assertRaises(ValidationError) as ctx:
            cambiar_estado_lote(
                lote_o_id=lote, estado_lote_id=self.secado.pk, productor_id=self.productor_id
            )
        self.assertIn("etapa del beneficio", ctx.exception.message_dict["estado_lote"][0])
        resp = self.client.get(reverse("lote_cambiar_estado", kwargs={"pk": lote.pk}))
        self.assertNotContains(resp, "En Secado")
        self.assertContains(resp, "En Beneficio")

    def test_el_secado_se_registra_como_etapa_dentro_de_beneficio(self):
        lote = self._lote("LOTEEST24", self.recoleccion)
        cambiar_estado_lote(
            lote_o_id=lote, estado_lote_id=self.beneficio.pk, etapa_beneficio="SECADO",
            productor_id=self.productor_id,
        )
        lote.refresh_from_db()
        self.assertEqual(lote.estado_lote, self.beneficio)
        self.assertEqual(EtapaBeneficio.objects.get(lote=lote).etapa, "SECADO")

    def test_un_lote_que_quedo_en_secado_se_trata_como_en_beneficio(self):
        lote = self._lote("LOTEEST25", self.secado)
        with self.assertRaises(ValidationError):
            cambiar_estado_lote(
                lote_o_id=lote, estado_lote_id=self.recoleccion.pk, productor_id=self.productor_id
            )
        cambiar_estado_lote(
            lote_o_id=lote, estado_lote_id=self.almacenado.pk, productor_id=self.productor_id
        )
        lote.refresh_from_db()
        self.assertEqual(lote.estado_lote, self.almacenado)


class ProcesoBeneficioCondicionalTests(FixtureEstadosLoteBase):
    """
    El proceso de beneficio (Lavado, Honey, Natural...) tambien solo se pide
    cuando el lote esta "En Beneficio", y queda fijo desde ese momento.
    """

    def _lote_sin_proceso(self, codigo, estado):
        return crear_lote(
            cosecha_id=self.cosecha.pk, cantidad=Decimal("100.00"), codigo=codigo,
            estado_lote_id=estado.pk,
        )

    def test_formulario_de_lote_ya_no_pide_el_proceso(self):
        html = self.client.get(reverse("lote_registro")).content.decode()
        self.assertNotIn('id="id_proceso_beneficio"', html)

    def test_registro_web_nace_en_recoleccion_sin_proceso(self):
        resp = self.client.post(reverse("lote_registro"), {
            "cosecha": self.cosecha.pk, "cantidad": "30.00", "codigo": "LOTEPRO01",
        })
        self.assertEqual(resp.status_code, 302)
        lote = Lote.objects.get(codigo="LOTEPRO01")
        self.assertIsNone(lote.proceso_beneficio)
        self.assertEqual(lote.estado_lote, self.recoleccion)

    def test_registro_web_ignora_un_proceso_enviado_de_mas(self):
        resp = self.client.post(reverse("lote_registro"), {
            "cosecha": self.cosecha.pk, "estado_lote": self.beneficio.pk,
            "proceso_beneficio": self.proceso.pk, "cantidad": "30.00", "codigo": "LOTEPRO03",
            "etapa_beneficio": "DESPULPADO", "fecha_etapa": "2026-10-05",
        })
        self.assertEqual(resp.status_code, 302)
        lote = Lote.objects.get(codigo="LOTEPRO03")
        self.assertIsNone(lote.proceso_beneficio)
        self.assertFalse(EtapaBeneficio.objects.filter(lote=lote).exists())

    def test_crear_lote_en_beneficio_ya_no_es_posible_en_el_servicio(self):
        with self.assertRaises(ValidationError) as ctx:
            crear_lote(
                cosecha_id=self.cosecha.pk, cantidad=Decimal("10.00"), codigo="LOTEPRO04",
                estado_lote_id=self.beneficio.pk, etapa_beneficio="LAVADO",
            )
        self.assertIn("estado_lote", ctx.exception.message_dict)

    def test_cambiar_a_beneficio_un_lote_sin_proceso_lo_exige_y_luego_queda_fijo(self):
        lote = self._lote_sin_proceso("LOTEPRO05", self.recoleccion)
        with self.assertRaises(ValidationError) as ctx:
            cambiar_estado_lote(
                lote_o_id=lote, estado_lote_id=self.beneficio.pk,
                etapa_beneficio="DESPULPADO", productor_id=self.productor_id,
            )
        self.assertIn("proceso_beneficio", ctx.exception.message_dict)
        lote.refresh_from_db()
        self.assertIsNone(lote.proceso_beneficio)
        self.assertEqual(lote.estado_lote, self.recoleccion)

        cambiar_estado_lote(
            lote_o_id=lote, estado_lote_id=self.beneficio.pk, etapa_beneficio="DESPULPADO",
            proceso_beneficio_id=self.proceso.pk, productor_id=self.productor_id,
        )
        lote.refresh_from_db()
        self.assertEqual(lote.proceso_beneficio, self.proceso)

        otro = ProcesoBeneficio.objects.create(codigo="HONEY_EST", nombre="Honey Estados", activo=True)
        with self.assertRaises(ValidationError) as ctx:
            cambiar_estado_lote(
                lote_o_id=lote, estado_lote_id=self.beneficio.pk, etapa_beneficio="SECADO",
                proceso_beneficio_id=otro.pk, productor_id=self.productor_id,
            )
        self.assertIn("proceso_beneficio", ctx.exception.message_dict)

    def test_pantalla_cambiar_estado_pide_proceso_solo_si_el_lote_no_lo_tiene(self):
        sin = self._lote_sin_proceso("LOTEPRO06", self.recoleccion)
        con = self._lote("LOTEPRO07", self.recoleccion)
        resp_sin = self.client.get(reverse("lote_cambiar_estado", kwargs={"pk": sin.pk}))
        resp_con = self.client.get(reverse("lote_cambiar_estado", kwargs={"pk": con.pk}))
        self.assertContains(resp_sin, 'id="id_proceso_beneficio"')
        self.assertNotContains(resp_con, 'id="id_proceso_beneficio"')

    def test_vista_cambiar_estado_guarda_el_proceso_elegido(self):
        lote = self._lote_sin_proceso("LOTEPRO08", self.recoleccion)
        resp = self.client.post(reverse("lote_cambiar_estado", kwargs={"pk": lote.pk}), {
            "estado_lote": self.beneficio.pk, "proceso_beneficio": self.proceso.pk,
            "etapa_beneficio": "FERMENTACION", "fecha_etapa": "2026-10-07",
        })
        self.assertRedirects(resp, reverse("lote_detalle", kwargs={"pk": lote.pk}))
        lote.refresh_from_db()
        self.assertEqual(lote.proceso_beneficio, self.proceso)
        self.assertEqual(lote.estado_lote, self.beneficio)

    def test_ficha_digital_ya_no_muestra_el_boton_ver_json_api(self):
        lote = self._lote("LOTEPRO09", self.recoleccion)
        resp = self.client.get(reverse("lote_ficha_digital_web", kwargs={"codigo": lote.codigo}))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "Ver JSON API")
        self.assertContains(resp, "Imprimir Ficha")


class PublicadoYMiCatalogoTests(FixtureEstadosLoteBase):
    """
    El estado "Publicado" es una publicacion real en el catalogo, y el productor
    ve en "Mi Catalogo" unicamente SUS lotes publicados.
    """

    def setUp(self):
        super().setUp()
        self.publicado = self._estado("PUBLICADO", "Disponible para Venta")

    def _lote_publicable(self, codigo, estado):
        lote = self._lote(codigo, estado)
        EtapaBeneficio.objects.create(
            lote=lote,
            etapa=EtapaBeneficio.TipoEtapa.DESPULPADO,
            fecha=date(2026, 11, 25),
        )
        CaracteristicasCalidad.objects.create(
            lote=lote, humedad=Decimal("11.00"), merma=Decimal("5.00"),
            puntaje_taza=Decimal("84.00"), perfil_sensorial="Dulce",
        )
        return lote

    # ----------------------- estado Publicado -----------------------
    def test_pasar_a_publicado_publica_de_verdad_en_el_catalogo(self):
        lote = self._lote_publicable("LOTEPUB01", self.almacenado)
        cambiar_estado_lote(
            lote_o_id=lote, estado_lote_id=self.publicado.pk, productor_id=self.productor_id
        )
        lote.refresh_from_db()
        self.assertEqual(lote.estado_lote, self.publicado)
        self.assertTrue(lote.publicado_en_catalogo)

    def test_publicado_sin_datos_completos_no_cambia_nada(self):
        lote = self._lote("LOTEPUB02", self.almacenado)  # sin calidad registrada
        with self.assertRaises(ValidationError) as ctx:
            cambiar_estado_lote(
                lote_o_id=lote, estado_lote_id=self.publicado.pk, productor_id=self.productor_id
            )
        self.assertIn("publicacion", ctx.exception.message_dict)
        lote.refresh_from_db()
        self.assertEqual(lote.estado_lote, self.almacenado)
        self.assertFalse(lote.publicado_en_catalogo)

    def test_publicar_con_el_boton_del_catalogo_lleva_el_lote_al_estado_publicado(self):
        lote = self._lote_publicable("LOTEPUB03", self.recoleccion)
        publicar_lote_en_catalogo(lote_id=lote.pk, productor_id=self.productor_id)
        lote.refresh_from_db()
        self.assertEqual(lote.estado_lote, self.publicado)
        self.assertTrue(lote.publicado_en_catalogo)

    # ----------------------------- Mi Catalogo -----------------------------
    def _lote_publicado_de_otro_productor(self, codigo):
        finca = Finca.objects.create(
            nombre="Finca Ajena", productor_id=uuid.uuid4(),
            municipio=Municipio.objects.filter(nombre="Toledo").first(), activo=True,
        )
        cosecha = Cosecha.objects.create(
            finca=finca, variedad=self.cosecha.variedad, fecha_cosecha=date(2026, 10, 1),
            cantidad_total=Decimal("500.00"), cantidad_disponible=Decimal("500.00"), activo=True,
        )
        return Lote.objects.create(
            codigo=codigo, cosecha=cosecha, cantidad=Decimal("80.00"),
            proceso_beneficio=self.proceso, publicado_en_catalogo=True,
        )

    def test_mi_catalogo_muestra_solo_los_lotes_publicados_del_productor(self):
        propio = self._lote("LOTEMIO01", self.recoleccion)
        propio.publicado_en_catalogo = True
        propio.save(update_fields=["publicado_en_catalogo"], sincronizar_qr=False)
        sin_publicar = self._lote("LOTEMIO02", self.recoleccion)
        ajeno = self._lote_publicado_de_otro_productor("LOTEAJENO1")

        resp = self.client.get(reverse("catalogo"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "LOTEMIO01")
        self.assertNotContains(resp, "LOTEMIO02")
        self.assertNotContains(resp, ajeno.codigo)
        self.assertContains(resp, "Mi Catálogo")
        self.assertNotContains(resp, "Catálogo Comercial de Cafés Especiales")

    def test_comprador_y_anonimo_siguen_viendo_el_catalogo_comercial_completo(self):
        propio = self._lote("LOTEMIO03", self.recoleccion)
        propio.publicado_en_catalogo = True
        propio.save(update_fields=["publicado_en_catalogo"], sincronizar_qr=False)
        ajeno = self._lote_publicado_de_otro_productor("LOTEAJENO2")

        comprador = Client()
        _iniciar_sesion_comprador(comprador)
        anonimo = Client()
        for cliente in (comprador, anonimo):
            resp = cliente.get(reverse("catalogo"))
            self.assertContains(resp, "LOTEMIO03")
            self.assertContains(resp, ajeno.codigo)
            self.assertContains(resp, "Catálogo Comercial")
            self.assertNotContains(resp, "Mi Catálogo")

    def test_las_opciones_de_filtro_de_mi_catalogo_solo_incluyen_lo_propio(self):
        propio = self._lote("LOTEMIO04", self.recoleccion)
        propio.publicado_en_catalogo = True
        propio.save(update_fields=["publicado_en_catalogo"], sincronizar_qr=False)
        otro_proceso = ProcesoBeneficio.objects.create(codigo="NAT_AJENO", nombre="Natural Ajeno", activo=True)
        ajeno = self._lote_publicado_de_otro_productor("LOTEAJENO3")
        ajeno.proceso_beneficio = otro_proceso
        ajeno.save(update_fields=["proceso_beneficio"], sincronizar_qr=False)

        resp = self.client.get(reverse("catalogo"))
        self.assertNotContains(resp, "Natural Ajeno")

    def test_mis_lotes_y_detalle_muestran_el_estado_del_lote(self):
        lote = self._lote("LOTEVER01", self.recoleccion)
        resp = self.client.get(reverse("mis_lotes"))
        self.assertContains(resp, "Estado del lote")
        self.assertContains(resp, "Recolección")
        cambiar_estado_lote(
            lote_o_id=lote, estado_lote_id=self.beneficio.pk,
            etapa_beneficio="LAVADO", productor_id=self.productor_id,
        )
        resp = self.client.get(reverse("mis_lotes"))
        self.assertContains(resp, "En Beneficio")
        detalle = self.client.get(reverse("lote_detalle", kwargs={"pk": lote.pk}))
        self.assertContains(detalle, "Estado: En Beneficio")


class TrazabilidadProductorTests(FixtureEstadosLoteBase):
    """
    Trazabilidad del productor: sin el enlace "Trazabilidad" del menu,
    linea de tiempo de cada lote en "Mis Lotes" y graficos de la produccion
    completa (cosechas -> lotes) en "Mis Fincas", solo con datos propios.
    """

    def _otro_productor_con_lote(self):
        finca = Finca.objects.create(
            nombre="Finca Vecina", productor_id=uuid.uuid4(),
            municipio=Municipio.objects.filter(nombre="Toledo").first(), activo=True,
        )
        cosecha = Cosecha.objects.create(
            finca=finca, variedad=self.cosecha.variedad, fecha_cosecha=date(2026, 9, 1),
            cantidad_total=Decimal("700.00"), cantidad_disponible=Decimal("600.00"), activo=True,
        )
        Lote.objects.create(
            codigo="LOTEVECINO1", cosecha=cosecha, cantidad=Decimal("100.00"),
            proceso_beneficio=self.proceso, estado_lote=self.recoleccion,
        )

    # ----------------------------- menu -----------------------------
    def test_el_productor_no_ve_el_enlace_trazabilidad_en_el_menu(self):
        resp = self.client.get(reverse("mis_fincas"))
        self.assertNotContains(resp, reverse("administrar_trazabilidad"))

    def test_otro_rol_conserva_el_enlace_trazabilidad_en_el_menu(self):
        admin = Client()
        _iniciar_sesion_con_rol(admin, "ADMINISTRADOR")
        resp = admin.get(reverse("catalogo"))
        self.assertContains(resp, reverse("administrar_trazabilidad"))

    # ------------------------ servicio de resumen ------------------------
    def test_resumen_cuenta_cosechas_lotes_estados_y_procesos(self):
        self._lote("LOTETRZ01", self.recoleccion)
        self._lote("LOTETRZ02", self.recoleccion)
        self._lote("LOTETRZ03", self.almacenado)
        self._otro_productor_con_lote()

        resumen = resumen_trazabilidad_productor(self.productor_id)
        self.assertEqual(resumen["total_cosechas"], 1)
        self.assertEqual(resumen["total_lotes"], 3)
        self.assertEqual(resumen["kg_total"], 1000.0)
        self.assertEqual(resumen["kg_en_lotes"], 300.0)
        cosecha = resumen["cosechas"][0]
        self.assertEqual(cosecha["lotes"], 3)
        self.assertEqual(cosecha["disponible_kg"], 700.0)
        self.assertEqual(cosecha["en_lotes_kg"], 300.0)
        estados = {f["nombre"]: f["total"] for f in resumen["por_estado"]}
        self.assertEqual(estados, {"Recolección": 2, "Almacenado / Pergamino": 1})
        self.assertEqual(resumen["por_proceso"], [{"nombre": "Lavado Estados", "total": 3}])

    def test_resumen_no_cuenta_lotes_inactivos_ni_de_otros_productores(self):
        lote = self._lote("LOTETRZ04", self.recoleccion)
        Lote.objects.filter(pk=lote.pk).update(activo=False)
        self._otro_productor_con_lote()
        resumen = resumen_trazabilidad_productor(self.productor_id)
        self.assertEqual(resumen["total_lotes"], 0)
        self.assertEqual(resumen["cosechas"][0]["lotes"], 0)

    def test_resumen_etiqueta_los_lotes_sin_estado_ni_proceso(self):
        Lote.objects.create(codigo="LOTETRZ05", cosecha=self.cosecha, cantidad=Decimal("50.00"))
        resumen = resumen_trazabilidad_productor(self.productor_id)
        self.assertEqual(resumen["por_estado"], [{"nombre": "Sin estado", "total": 1}])
        self.assertEqual(resumen["por_proceso"], [{"nombre": "Sin proceso", "total": 1}])

    # ------------------------- bloque en Mis Fincas -------------------------
    def test_mis_fincas_muestra_la_trazabilidad_solo_con_datos_propios(self):
        self._lote("LOTETRZ06", self.recoleccion)
        self._otro_productor_con_lote()
        resp = self.client.get(reverse("mis_fincas"))
        self.assertContains(resp, "Trazabilidad de mi producción")
        self.assertContains(resp, "trazabilidad-produccion")
        self.assertContains(resp, "Finca Estados")
        self.assertNotContains(resp, "Finca Vecina")

    def test_mis_fincas_sin_cosechas_muestra_mensaje_en_vez_de_la_trazabilidad(self):
        Cosecha.objects.filter(pk=self.cosecha.pk).update(activo=False)
        resp = self.client.get(reverse("mis_fincas"))
        self.assertContains(resp, "Aún no tienes cosechas registradas")
        self.assertNotContains(resp, "Cómo va tu producción")

    # ------------------------ linea de tiempo en Mis Lotes ------------------------
    def test_mis_lotes_incluye_la_linea_de_tiempo_con_etapas_y_proceso(self):
        lote = self._lote(
            "LOTETRZ07", self.beneficio, etapa_beneficio="FERMENTACION",
            fecha_etapa=date(2026, 10, 5),
        )
        resp = self.client.get(reverse("mis_lotes"))
        self.assertContains(resp, f'id="traza-{lote.pk}"')
        self.assertContains(resp, f"#traza-{lote.pk}")
        self.assertContains(resp, "Trazabilidad del lote LOTETRZ07")
        self.assertContains(resp, "Fermentación · 05/10/2026")
        self.assertContains(resp, "Proceso: Lavado Estados")

    def test_mis_lotes_linea_de_tiempo_omite_etapas_inactivas(self):
        lote = self._lote(
            "LOTETRZ08", self.beneficio, etapa_beneficio="DESPULPADO",
            fecha_etapa=date(2026, 10, 5),
        )
        EtapaBeneficio.objects.filter(lote=lote).update(activo=False)
        resp = self.client.get(reverse("mis_lotes"))
        self.assertContains(resp, "Sin etapas de beneficio registradas")
        self.assertNotContains(resp, "Despulpado · 05/10/2026")


class PanelProductorMisFincasTests(FixtureEstadosLoteBase):
    """Indicadores del panel del productor, tarjetas de fincas y logo institucional."""

    def _finca_con_gps(self, nombre="Finca Con GPS", productor_id=None):
        return Finca.objects.create(
            nombre=nombre,
            productor_id=productor_id or self.productor_id,
            municipio=Municipio.objects.filter(nombre="Toledo").first(),
            latitud=Decimal("7.30000000"),
            longitud=Decimal("-72.20000000"),
            activo=True,
        )

    # ------------------------------ servicio ------------------------------
    def test_resumen_cuenta_fincas_con_y_sin_gps(self):
        self._finca_con_gps()
        resumen = resumen_panel_productor(self.productor_id)
        self.assertEqual(resumen["total_fincas"], 2)
        self.assertEqual(resumen["fincas_con_gps"], 1)
        self.assertEqual(resumen["fincas_sin_gps"], 1)

    def test_resumen_cuenta_lotes_publicados_y_kg_por_repartir(self):
        publicado = self._lote("LOTEPAN01", self.recoleccion)
        self._lote("LOTEPAN02", self.recoleccion)
        Lote.objects.filter(pk=publicado.pk).update(publicado_en_catalogo=True)
        resumen = resumen_panel_productor(self.productor_id)
        self.assertEqual(resumen["lotes_publicados"], 1)
        self.assertEqual(resumen["kg_sin_lotes"], 800.0)

    def test_resumen_cuenta_solo_interesados_nuevos_propios(self):
        propio = self._lote("LOTEPAN03", self.recoleccion)
        ajeno_finca = self._finca_con_gps("Finca Vecina", productor_id=uuid.uuid4())
        ajena_cosecha = Cosecha.objects.create(
            finca=ajeno_finca, variedad=self.cosecha.variedad, fecha_cosecha=date(2026, 9, 1),
            cantidad_total=Decimal("500.00"), cantidad_disponible=Decimal("400.00"), activo=True,
        )
        ajeno = Lote.objects.create(codigo="LOTEPAN04", cosecha=ajena_cosecha, cantidad=Decimal("100.00"))
        nueva = ManifestacionInteres.objects.create(lote=propio, comprador_id=uuid.uuid4(), cantidad_kg=Decimal("40.00"))
        vista = ManifestacionInteres.objects.create(lote=propio, comprador_id=uuid.uuid4(), cantidad_kg=Decimal("20.00"))
        ManifestacionInteres.objects.create(lote=ajeno, comprador_id=uuid.uuid4(), cantidad_kg=Decimal("30.00"))
        ManifestacionInteres.objects.filter(pk=vista.pk).update(vista_por_productor=True)

        resumen = resumen_panel_productor(self.productor_id)
        self.assertEqual(resumen["interesados_nuevos"], 1)
        self.assertEqual(ManifestacionInteres.objects.filter(pk=nueva.pk, vista_por_productor=False).count(), 1)

    def test_resumen_sin_datos_devuelve_ceros(self):
        resumen = resumen_panel_productor(uuid.uuid4())
        self.assertEqual(resumen, {
            "total_fincas": 0, "fincas_con_gps": 0, "fincas_sin_gps": 0,
            "lotes_publicados": 0, "interesados_nuevos": 0, "kg_sin_lotes": 0.0,
        })

    # -------------------------------- vista --------------------------------
    def test_la_vista_muestra_los_indicadores_y_pendientes(self):
        lote = self._lote("LOTEPAN05", self.recoleccion)
        ManifestacionInteres.objects.create(lote=lote, comprador_id=uuid.uuid4(), cantidad_kg=Decimal("40.00"))
        resp = self.client.get(reverse("mis_fincas"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["panel"]["interesados_nuevos"], 1)
        self.assertContains(resp, "Requiere tu atención")
        self.assertContains(resp, "Interesados nuevos")
        self.assertContains(resp, reverse("mis_manifestaciones_interes"))
        self.assertContains(resp, "Tus predios")

    def test_sin_pendientes_el_panel_indica_que_todo_esta_al_dia(self):
        Finca.objects.update(latitud=Decimal("7.30000000"), longitud=Decimal("-72.20000000"))
        Cosecha.objects.update(cantidad_disponible=Decimal("0.00"))
        resp = self.client.get(reverse("mis_fincas"))
        self.assertContains(resp, "Todo al día")

    def test_con_pendientes_no_dice_que_todo_esta_al_dia(self):
        resp = self.client.get(reverse("mis_fincas"))
        self.assertNotContains(resp, "Todo al día")
        self.assertContains(resp, "sin repartir en lotes")
        self.assertContains(resp, "sin georreferenciación")

    def test_la_tarjeta_de_finca_muestra_su_numero_de_cosechas(self):
        resp = self.client.get(reverse("mis_fincas"))
        finca = resp.context["fincas"][0]
        self.assertEqual(finca.num_cosechas, 1)
        self.assertContains(resp, "1 cosecha")

    def test_el_estado_vacio_se_mantiene_sin_fincas(self):
        Cosecha.objects.all().delete()
        Finca.objects.all().delete()
        resp = self.client.get(reverse("mis_fincas"))
        self.assertContains(resp, "Todavía no tienes fincas registradas")
        self.assertNotContains(resp, "Requiere tu atención")

    # ---------------------------------- logo ----------------------------------
    def test_el_logo_ufps_esta_disponible_como_archivo_estatico(self):
        from django.contrib.staticfiles import finders
        self.assertIsNotNone(finders.find("img/logo-ufps.png"))

    def test_el_logo_ufps_aparece_en_el_panel_y_en_el_inicio_de_sesion(self):
        panel = self.client.get(reverse("mis_fincas"))
        self.assertContains(panel, "img/logo-ufps.png")
        self.assertContains(panel, "Universidad Francisco de Paula Santander")
        login = Client().get(reverse("login"))
        self.assertContains(login, "img/logo-ufps.png")


class FlujoProduccionTests(FixtureEstadosLoteBase):
    """
    "Trazabilidad de mi producción" en Mis Fincas: flujo por etapa, línea de
    tiempo por finca y resumen por finca, solo con datos del productor.
    """

    HOY = date(2026, 11, 28)

    def _resumen(self):
        return resumen_flujo_produccion(self.productor_id, hoy=self.HOY)

    def _etapas(self, resumen):
        return {e["codigo"]: e for e in resumen["flujo"]["etapas"]}

    # ------------------------------ servicio ------------------------------
    def test_cuenta_lotes_y_kilos_por_etapa(self):
        self._lote("FLJ01", self.recoleccion)
        self._lote("FLJ02", self.recoleccion)
        self._lote("FLJ03", self.almacenado)
        resumen = self._resumen()
        etapas = self._etapas(resumen)
        self.assertEqual(etapas["RECOLECCION"]["lotes"], 2)
        self.assertEqual(etapas["RECOLECCION"]["kg"], Decimal("200.00"))
        self.assertEqual(etapas["ALMACENADO"]["lotes"], 1)
        self.assertEqual(etapas["VENDIDO"]["lotes"], 0)
        self.assertEqual(resumen["flujo"]["kg_cosechados"], Decimal("1000.00"))
        self.assertEqual(resumen["flujo"]["kg_en_lotes"], Decimal("300.00"))
        self.assertEqual(resumen["flujo"]["kg_sin_lotear"], Decimal("700.00"))
        self.assertEqual(resumen["flujo"]["en_lotes_pct"], 30)
        self.assertEqual(etapas["RECOLECCION"]["porcentaje"], 67)

    def test_usa_el_nombre_del_catalogo_para_cada_etapa(self):
        self._lote("FLJ04", self.beneficio, etapa_beneficio="LAVADO", fecha_etapa=date(2026, 10, 5))
        etapas = self._etapas(self._resumen())
        self.assertEqual(etapas["BENEFICIO"]["nombre"], "En Beneficio")
        self.assertEqual(etapas["PUBLICADO"]["nombre"], "Publicado")

    def test_el_estado_secado_retirado_cuenta_como_beneficio(self):
        self._lote("FLJ05", self.secado)
        etapas = self._etapas(self._resumen())
        self.assertEqual(etapas["BENEFICIO"]["lotes"], 1)

    def test_lote_sin_estado_va_a_la_etapa_sin_estado(self):
        Lote.objects.create(codigo="FLJ06", cosecha=self.cosecha, cantidad=Decimal("50.00"))
        resumen = self._resumen()
        otra = self._etapas(resumen)["OTRO"]
        self.assertEqual(otra["nombre"], "Sin estado")
        self.assertEqual(otra["lotes"], 1)

    def test_lote_vendido_cuenta_en_vendido_aunque_siga_publicado(self):
        lote = self._lote("FLJ07", self.almacenado)
        Lote.objects.filter(pk=lote.pk).update(estado_comercial=Lote.EstadoComercial.VENDIDO)
        etapas = self._etapas(self._resumen())
        self.assertEqual(etapas["VENDIDO"]["lotes"], 1)
        self.assertEqual(etapas["ALMACENADO"]["lotes"], 0)

    def test_no_cuenta_lotes_inactivos_ni_de_otros_productores(self):
        lote = self._lote("FLJ08", self.recoleccion)
        Lote.objects.filter(pk=lote.pk).update(activo=False)
        finca = Finca.objects.create(
            nombre="Finca Ajena Flujo", productor_id=uuid.uuid4(),
            municipio=Municipio.objects.filter(nombre="Toledo").first(), activo=True,
        )
        cosecha = Cosecha.objects.create(
            finca=finca, variedad=self.cosecha.variedad, fecha_cosecha=date(2026, 9, 1),
            cantidad_total=Decimal("700.00"), cantidad_disponible=Decimal("600.00"), activo=True,
        )
        Lote.objects.create(codigo="FLJAJENO", cosecha=cosecha, cantidad=Decimal("100.00"),
                            estado_lote=self.recoleccion)
        resumen = self._resumen()
        self.assertEqual(resumen["flujo"]["total_lotes"], 0)
        self.assertEqual([t["nombre"] for t in resumen["tarjetas"]], ["Finca Estados"])

    def test_sin_cosechas_no_hay_nada_que_mostrar(self):
        Cosecha.objects.filter(pk=self.cosecha.pk).update(activo=False)
        resumen = self._resumen()
        self.assertEqual(resumen["total_cosechas"], 0)
        self.assertEqual(resumen["linea"]["carriles"], [])
        self.assertEqual(resumen["tarjetas"], [])

    # --------------------------- línea de tiempo ---------------------------
    def test_lote_en_recoleccion_tiene_un_tramo_hasta_hoy(self):
        self._lote("FLJ09", self.recoleccion)
        carril = self._resumen()["linea"]["carriles"][0]
        self.assertEqual(carril["finca"], "Finca Estados")
        lote = carril["lotes"][0]
        self.assertEqual(lote["codigo"], "FLJ09")
        self.assertEqual([t["codigo"] for t in lote["tramos"]], ["RECOLECCION"])
        self.assertIn("1 oct → hoy (58 días)", lote["tramos"][0]["tip"])

    def test_lote_en_beneficio_pasa_por_recoleccion_y_beneficio(self):
        self._lote("FLJ10", self.beneficio, etapa_beneficio="FERMENTACION", fecha_etapa=date(2026, 10, 5))
        lote = self._resumen()["linea"]["carriles"][0]["lotes"][0]
        self.assertEqual([t["codigo"] for t in lote["tramos"]], ["RECOLECCION", "BENEFICIO"])
        self.assertIn("5 oct → hoy", lote["tramos"][1]["tip"])

    def test_lote_publicado_y_vendido_muestra_hitos(self):
        lote = self._lote("FLJ11", self.almacenado)
        publicado = self._estado("PUBLICADO", "Publicado")
        Lote.objects.filter(pk=lote.pk).update(
            estado_lote=publicado, publicado_en_catalogo=True,
            creado_en=timezone.make_aware(datetime(2026, 10, 2, 9, 0)),
            fecha_publicacion=timezone.make_aware(datetime(2026, 11, 10, 9, 0)),
        )
        carril = self._resumen()["linea"]["carriles"][0]
        fila = carril["lotes"][0]
        self.assertEqual([h["tipo"] for h in fila["hitos"]], ["publicado"])
        self.assertIn("10 nov", fila["hitos"][0]["tip"])
        self.assertEqual(fila["tramos"][-1]["codigo"], "PUBLICADO")

    def test_marca_los_lotes_que_llevan_mas_de_30_dias_en_una_etapa_previa(self):
        self._lote("FLJ12", self.recoleccion)
        resumen = self._resumen()
        self.assertEqual(resumen["kpis"]["atencion"], 1)
        fila = resumen["linea"]["carriles"][0]["lotes"][0]
        self.assertTrue(fila["alerta"])
        self.assertEqual(fila["alerta_texto"], "58 d en Recolección")
        reciente = resumen_flujo_produccion(self.productor_id, hoy=date(2026, 10, 20))
        self.assertEqual(reciente["kpis"]["atencion"], 0)

    def test_posiciones_estan_entre_0_y_100(self):
        self._lote("FLJ13", self.recoleccion)
        linea = self._resumen()["linea"]
        self.assertTrue(0 <= linea["hoy_pct"] <= 100)
        tramo = linea["carriles"][0]["lotes"][0]["tramos"][0]
        self.assertTrue(0 <= tramo["izquierda"] <= 100)
        self.assertEqual(linea["meses"][0]["nombre"], "Sep")

    # ---------------------------- tarjetas y tabla ----------------------------
    def test_tarjeta_de_finca_resume_kilos_lotes_y_procesos(self):
        self._lote("FLJ14", self.recoleccion)
        tarjeta = self._resumen()["tarjetas"][0]
        self.assertEqual(tarjeta["nombre"], "Finca Estados")
        self.assertEqual(tarjeta["ubicacion"], "Toledo, Norte de Santander")
        self.assertEqual(tarjeta["kg_cosechados_texto"], "1.000")
        self.assertEqual(tarjeta["en_lotes_pct"], 10)
        self.assertEqual(tarjeta["lotes"], 1)
        self.assertEqual(tarjeta["ultima_cosecha_texto"], "1 oct")
        self.assertEqual(tarjeta["procesos"][0]["nombre"], "Lavado Estados")
        codigos = [p["codigo"] for p in tarjeta["partes"]]
        self.assertEqual(codigos, ["RECOLECCION", "SINLOTEAR"])

    def test_tabla_lista_cada_lote_con_su_etapa(self):
        self._lote("FLJ15", self.recoleccion)
        fila = self._resumen()["tabla"][0]
        self.assertEqual(fila["codigo"], "FLJ15")
        self.assertEqual(fila["etapa"], "Recolección")
        self.assertEqual(fila["dias"], 58)
        self.assertTrue(fila["atencion"])

    def test_formato_de_kilos_con_separador_de_miles(self):
        from fincas.services import _kg_texto
        self.assertEqual(_kg_texto(Decimal("12345.50")), "12.345,5")
        self.assertEqual(_kg_texto(Decimal("1000")), "1.000")
        self.assertEqual(_kg_texto(Decimal("0.25")), "0,25")

    # ------------------------------- pantalla -------------------------------
    def test_mis_fincas_dibuja_flujo_linea_de_tiempo_y_tarjetas(self):
        self._lote("FLJ16", self.recoleccion)
        resp = self.client.get(reverse("mis_fincas"))
        self.assertContains(resp, "Trazabilidad de mi producción")
        self.assertContains(resp, "Cómo va tu producción")
        self.assertContains(resp, "Línea de tiempo de tus lotes")
        self.assertContains(resp, "Resumen por finca")
        self.assertContains(resp, "tz-etapa-recoleccion")
        self.assertContains(resp, "FLJ16")
        self.assertContains(resp, "trazabilidad_flujo.js")
        self.assertContains(resp, "Ver los lotes como tabla")

    def test_mis_fincas_ya_no_carga_chartjs_ni_los_canvas(self):
        self._lote("FLJ17", self.recoleccion)
        resp = self.client.get(reverse("mis_fincas"))
        self.assertNotContains(resp, "chart.umd")
        self.assertNotContains(resp, "<canvas")
        self.assertNotContains(resp, "grafico-kg-cosecha")

    def test_mis_fincas_no_muestra_datos_de_otro_productor(self):
        self._lote("FLJ18", self.recoleccion)
        finca = Finca.objects.create(
            nombre="Finca Vecina Flujo", productor_id=uuid.uuid4(),
            municipio=Municipio.objects.filter(nombre="Toledo").first(), activo=True,
        )
        cosecha = Cosecha.objects.create(
            finca=finca, variedad=self.cosecha.variedad, fecha_cosecha=date(2026, 9, 1),
            cantidad_total=Decimal("700.00"), cantidad_disponible=Decimal("600.00"), activo=True,
        )
        Lote.objects.create(codigo="FLJVECINO", cosecha=cosecha, cantidad=Decimal("100.00"),
                            estado_lote=self.recoleccion)
        resp = self.client.get(reverse("mis_fincas"))
        self.assertNotContains(resp, "Finca Vecina Flujo")
        self.assertNotContains(resp, "FLJVECINO")

    def test_posiciones_css_usan_punto_decimal(self):
        self._lote("FLJ19", self.recoleccion)
        html = self.client.get(reverse("mis_fincas")).content.decode()
        self.assertNotRegex(html, r"style=\"left: \d+,\d+%")
        self.assertNotRegex(html, r"flex: \d+,\d+ 1 0")

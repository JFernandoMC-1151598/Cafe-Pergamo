"""Pruebas unitarias de Alertas de Completitud de Trazabilidad (HU-28)."""

import uuid

from datetime import date
from decimal import Decimal
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from fincas.models import (
    CaracteristicasCalidad,
    Cosecha,
    EtapaBeneficio,
    Finca,
    Lote,
    Municipio,
)
from fincas.services import (
    publicar_lote_en_catalogo,
    obtener_requisitos_minimos_trazabilidad_lote,
    evaluar_completitud_trazabilidad_lote,
    construir_alerta_trazabilidad_lote,
)
from catalogos.models import (
    ProcesoBeneficio,
    VariedadCafe,
)
from .base import (
    _RbacWebTestMixin,
    _iniciar_sesion_productor,
)


class HU28ST2RequisitosTrazabilidadTests(TestCase):
    """HU28-ST2 / SCRUM-300: requisitos mínimos de trazabilidad para publicación."""

    def test_lista_requisitos_cubre_origen_cosecha_beneficio_y_calidad(self):
        requisitos = obtener_requisitos_minimos_trazabilidad_lote()
        codigos = {requisito["codigo"] for requisito in requisitos}

        self.assertIn("lote_activo", codigos)
        self.assertIn("cantidad_disponible", codigos)
        self.assertIn("cosecha_activa", codigos)
        self.assertIn("origen_finca_activa", codigos)
        self.assertIn("municipio_origen", codigos)
        self.assertIn("variedad_cosecha", codigos)
        self.assertIn("proceso_beneficio", codigos)
        self.assertIn("etapas_beneficio", codigos)
        self.assertIn("registro_calidad", codigos)
        self.assertIn("datos_fisicos_sensoriales", codigos)

    def test_requisitos_incluyen_mensajes_y_rutas_de_captura(self):
        requisitos = obtener_requisitos_minimos_trazabilidad_lote()

        for requisito in requisitos:
            with self.subTest(codigo=requisito["codigo"]):
                self.assertIn("seccion", requisito)
                self.assertIn("campo", requisito)
                self.assertIn("mensaje", requisito)
                self.assertIn("ruta_captura", requisito)
                self.assertTrue(requisito["obligatorio"])

    def test_lista_requisitos_es_inmutable_para_la_integracion(self):
        requisitos = obtener_requisitos_minimos_trazabilidad_lote()

        self.assertIsInstance(requisitos, tuple)
        with self.assertRaises(AttributeError):
            requisitos.append({"codigo": "extra"})


class HU28ST5EvaluadorCompletitudTrazabilidadTests(TestCase):
    """HU28-ST5 / SCRUM-303: evaluación reutilizable de trazabilidad del lote."""

    def setUp(self):
        self.productor_id = uuid.uuid4()
        self.municipio = Municipio.objects.create(
            codigo="HU28-ST5-MUN",
            nombre="Municipio HU28 ST5",
            departamento="Norte de Santander",
        )
        self.finca = Finca.objects.create(
            nombre="Finca Evaluador HU28",
            productor_id=self.productor_id,
            municipio=self.municipio,
            activo=True,
            latitud=Decimal("7.900000"),
            longitud=Decimal("-72.500000"),
        )
        self.variedad = VariedadCafe.objects.create(
            nombre="Castillo HU28",
            especie=VariedadCafe.Especie.ARABICA,
            activo=True,
        )
        self.proceso = ProcesoBeneficio.objects.create(
            codigo="HU28-LAVADO",
            nombre="Lavado",
            activo=True,
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha=date(2026, 11, 20),
            cantidad_total=Decimal("100.00"),
            cantidad_disponible=Decimal("100.00"),
            activo=True,
        )
        self.lote = Lote.objects.create(
            codigo="LOTE-HU28-ST5",
            cosecha=self.cosecha,
            cantidad=Decimal("50.00"),
            proceso_beneficio=self.proceso,
            activo=True,
        )

    def test_lote_sin_beneficio_niccalidad_detecta_campos_faltantes(self):
        evaluacion = evaluar_completitud_trazabilidad_lote(self.lote)

        self.assertFalse(evaluacion["cumple_requisitos_minimos"])
        self.assertFalse(evaluacion["publicacion_permitida"])
        codigos = {faltante["codigo"] for faltante in evaluacion["faltantes"]}
        self.assertIn("etapas_beneficio", codigos)
        self.assertIn("registro_calidad", codigos)

    def test_lote_sin_calidad_pero_con_etapas_permite_detectarla(self):
        EtapaBeneficio.objects.create(
            lote=self.lote,
            etapa=EtapaBeneficio.TipoEtapa.DESPULPADO,
            fecha=date(2026, 11, 21),
        )

        evaluacion = evaluar_completitud_trazabilidad_lote(self.lote)

        codigos = {faltante["codigo"] for faltante in evaluacion["faltantes"]}
        self.assertNotIn("etapas_beneficio", codigos)
        self.assertIn("registro_calidad", codigos)
        self.assertIn("datos_fisicos_sensoriales", codigos)

    def test_lote_completo_aprueba_requisitos_y_alcanza_100(self):
        EtapaBeneficio.objects.create(
            lote=self.lote,
            etapa=EtapaBeneficio.TipoEtapa.DESPULPADO,
            fecha=date(2026, 11, 21),
        )
        CaracteristicasCalidad.objects.create(
            lote=self.lote,
            humedad=Decimal("11.50"),
            puntaje_taza=Decimal("86.50"),
            perfil_sensorial="Chocolate y frutos rojos",
        )

        evaluacion = evaluar_completitud_trazabilidad_lote(self.lote)

        self.assertTrue(evaluacion["cumple_requisitos_minimos"])
        self.assertTrue(evaluacion["publicacion_permitida"])
        self.assertEqual(evaluacion["porcentaje"], 100)
        self.assertEqual(evaluacion["faltantes"], [])


class HU28ST3ContenidoAlertaTrazabilidadTests(TestCase):
    """HU28-ST3 / SCRUM-301: payload de alerta y enlaces de captura."""

    def setUp(self):
        self.municipio = Municipio.objects.create(
            codigo="HU28-ST3-MUN",
            nombre="Municipio HU28 ST3",
            departamento="Norte de Santander",
        )
        self.finca = Finca.objects.create(
            nombre="Finca Alerta HU28",
            productor_id=uuid.uuid4(),
            municipio=self.municipio,
            activo=True,
            latitud=Decimal("7.900000"),
            longitud=Decimal("-72.500000"),
        )
        self.variedad = VariedadCafe.objects.create(
            nombre="Castillo HU28 ST3",
            especie=VariedadCafe.Especie.ARABICA,
            activo=True,
        )
        self.proceso = ProcesoBeneficio.objects.create(
            codigo="HU28-ST3-LAVADO",
            nombre="Lavado",
            activo=True,
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha=date(2026, 11, 20),
            cantidad_total=Decimal("100.00"),
            cantidad_disponible=Decimal("100.00"),
            activo=True,
        )
        self.lote = Lote.objects.create(
            codigo="LOTE-HU28-ST3",
            cosecha=self.cosecha,
            cantidad=Decimal("50.00"),
            proceso_beneficio=self.proceso,
            activo=True,
        )

    def test_alerta_lista_etapas_calidad_mensajes_y_enlaces(self):
        alerta = construir_alerta_trazabilidad_lote(self.lote)

        self.assertEqual(alerta["tipo"], "TRAZABILIDAD_INCOMPLETA")
        self.assertFalse(alerta["puede_publicar"])
        self.assertIn("no puede publicarse", alerta["mensaje"])
        codigos = {item["codigo"] for item in alerta["alertas"]}
        self.assertIn("etapas_beneficio", codigos)
        self.assertIn("registro_calidad", codigos)
        self.assertIn("datos_fisicos_sensoriales", codigos)

        for item in alerta["alertas"]:
            self.assertTrue(item["mensaje"])
            self.assertTrue(item["seccion"])
            self.assertTrue(item["campo"])
            self.assertTrue(item["enlace_captura"].startswith("/"))

    def test_alerta_completa_no_reporta_campos_faltantes(self):
        EtapaBeneficio.objects.create(
            lote=self.lote,
            etapa=EtapaBeneficio.TipoEtapa.DESPULPADO,
            fecha=date(2026, 11, 21),
        )
        CaracteristicasCalidad.objects.create(
            lote=self.lote,
            humedad=Decimal("11.50"),
            puntaje_taza=Decimal("86.50"),
        )

        alerta = construir_alerta_trazabilidad_lote(self.lote)

        self.assertEqual(alerta["tipo"], "TRAZABILIDAD_COMPLETA")
        self.assertTrue(alerta["puede_publicar"])
        self.assertEqual(alerta["alertas"], [])
        self.assertEqual(alerta["campos_faltantes"], [])


class HU28ST1IntegracionPublicacionAlertaTests(_RbacWebTestMixin, TestCase):
    """HU28-ST1 / SCRUM-299: bloqueo e integración de alertas en publicación."""

    def setUp(self):
        self.productor_id = uuid.uuid4()
        self.municipio = Municipio.objects.create(
            codigo="HU28-ST1-MUN",
            nombre="Municipio HU28 ST1",
            departamento="Norte de Santander",
        )
        self.finca = Finca.objects.create(
            nombre="Finca Publicacion HU28",
            productor_id=self.productor_id,
            municipio=self.municipio,
            activo=True,
            latitud=Decimal("7.900000"),
            longitud=Decimal("-72.500000"),
        )
        self.variedad = VariedadCafe.objects.create(
            nombre="Castillo HU28 ST1",
            especie=VariedadCafe.Especie.ARABICA,
            activo=True,
        )
        self.proceso = ProcesoBeneficio.objects.create(
            codigo="HU28-ST1-LAVADO",
            nombre="Lavado",
            activo=True,
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha=date(2026, 11, 20),
            cantidad_total=Decimal("100.00"),
            cantidad_disponible=Decimal("100.00"),
            activo=True,
        )
        self.lote = Lote.objects.create(
            codigo="LOTE-HU28-ST1",
            cosecha=self.cosecha,
            cantidad=Decimal("50.00"),
            proceso_beneficio=self.proceso,
            activo=True,
        )
        self._parchear_rbac_web()

    def test_publicacion_incompleta_deniega_y_mantiene_lote_privado(self):
        with self.assertRaises(ValidationError) as ctx:
            publicar_lote_en_catalogo(
                lote_id=self.lote.pk,
                productor_id=self.productor_id,
            )

        self.assertIn("publicacion", ctx.exception.message_dict)
        self.lote.refresh_from_db()
        self.assertFalse(self.lote.publicado_en_catalogo)

    def test_detalle_muestra_alerta_con_enlaces_de_captura(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)

        respuesta = self.client.get(
            reverse("lote_detalle", kwargs={"pk": self.lote.pk})
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "alerta-trazabilidad")
        self.assertContains(respuesta, "Información de trazabilidad incompleta")
        self.assertContains(respuesta, "Completar")

    def test_alerta_lote_sin_calidad_identifica_enlace_calidad(self):
        EtapaBeneficio.objects.create(
            lote=self.lote,
            etapa=EtapaBeneficio.TipoEtapa.DESPULPADO,
            fecha=date(2026, 11, 21),
        )

        alerta = construir_alerta_trazabilidad_lote(self.lote)
        codigos = {item["codigo"] for item in alerta["alertas"]}

        self.assertIn("registro_calidad", codigos)
        self.assertIn("datos_fisicos_sensoriales", codigos)
        enlaces = [item["enlace_captura"] for item in alerta["alertas"]]
        self.assertTrue(
            any(reverse("lote_calidad", kwargs={"pk": self.lote.pk}) in enlace for enlace in enlaces)
        )


class HU28ST4PruebasCompletitudTrazabilidadTests(TestCase):
    """HU28-ST4 / SCRUM-302: detección de faltantes y publicación completa."""

    def setUp(self):
        self.productor_id = uuid.uuid4()
        municipio = Municipio.objects.create(
            codigo="HU28-ST4-MUN",
            nombre="Municipio HU28 ST4",
            departamento="Norte de Santander",
        )
        finca = Finca.objects.create(
            nombre="Finca Pruebas HU28",
            productor_id=self.productor_id,
            municipio=municipio,
            activo=True,
            latitud=Decimal("7.900000"),
            longitud=Decimal("-72.500000"),
        )
        variedad = VariedadCafe.objects.create(
            nombre="Castillo HU28 ST4",
            especie=VariedadCafe.Especie.ARABICA,
            activo=True,
        )
        cosecha = Cosecha.objects.create(
            finca=finca,
            variedad=variedad,
            fecha_cosecha=date(2026, 11, 20),
            cantidad_total=Decimal("100.00"),
            cantidad_disponible=Decimal("100.00"),
            activo=True,
        )
        proceso = ProcesoBeneficio.objects.create(
            codigo="HU28-ST4-LAVADO",
            nombre="Lavado",
            activo=True,
        )
        self.lote = Lote.objects.create(
            codigo="LOTE-HU28-ST4",
            cosecha=cosecha,
            cantidad=Decimal("50.00"),
            proceso_beneficio=proceso,
            activo=True,
        )

    def _registrar_etapa_beneficio(self):
        return EtapaBeneficio.objects.create(
            lote=self.lote,
            etapa=EtapaBeneficio.TipoEtapa.DESPULPADO,
            fecha=date(2026, 11, 21),
        )

    def test_lote_sin_beneficio_informa_el_requisito_exacto(self):
        CaracteristicasCalidad.objects.create(
            lote=self.lote,
            humedad=Decimal("11.50"),
            puntaje_taza=Decimal("86.50"),
        )

        alerta = construir_alerta_trazabilidad_lote(self.lote)

        self.assertFalse(alerta["puede_publicar"])
        self.assertEqual(
            alerta["campos_faltantes"],
            ["El lote debe tener al menos una etapa de beneficio registrada."],
        )

    def test_lote_sin_calidad_informa_los_requisitos_exactos(self):
        self._registrar_etapa_beneficio()

        alerta = construir_alerta_trazabilidad_lote(self.lote)

        self.assertFalse(alerta["puede_publicar"])
        self.assertEqual(
            alerta["campos_faltantes"],
            [
                "El lote debe tener un registro de características físicas y sensoriales.",
                "La calidad debe incluir puntaje en taza o porcentaje de humedad.",
            ],
        )

    def test_lote_parcialmente_completo_detalla_el_parametro_de_calidad_faltante(self):
        self._registrar_etapa_beneficio()
        CaracteristicasCalidad.objects.create(
            lote=self.lote,
            perfil_sensorial="Chocolate y frutos rojos",
        )

        alerta = construir_alerta_trazabilidad_lote(self.lote)

        self.assertFalse(alerta["puede_publicar"])
        self.assertEqual(
            alerta["campos_faltantes"],
            ["La calidad debe incluir puntaje en taza o porcentaje de humedad."],
        )

    def test_lote_completo_al_cien_por_ciento_se_publica(self):
        self._registrar_etapa_beneficio()
        CaracteristicasCalidad.objects.create(
            lote=self.lote,
            humedad=Decimal("11.50"),
            puntaje_taza=Decimal("86.50"),
            perfil_sensorial="Chocolate y frutos rojos",
        )

        evaluacion = evaluar_completitud_trazabilidad_lote(self.lote)
        self.assertEqual(evaluacion["porcentaje"], 100)
        self.assertTrue(evaluacion["publicacion_permitida"])
        self.assertEqual(evaluacion["faltantes"], [])

        lote_publicado = publicar_lote_en_catalogo(
            lote_id=self.lote.pk,
            productor_id=self.productor_id,
        )

        self.assertTrue(lote_publicado.publicado_en_catalogo)
        self.assertIsNotNone(lote_publicado.fecha_publicacion)

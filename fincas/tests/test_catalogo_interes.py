"""Pruebas unitarias de Publicación, Catálogo Comercial y Manifestación de Interés."""

import json
import uuid

from datetime import date
from decimal import Decimal
from unittest.mock import (
    MagicMock,
    patch,
)
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.db.models.deletion import ProtectedError
from django.test import (
    Client,
    TestCase,
)
from django.urls import reverse
from django.utils import timezone
from fincas.models import (
    BitacoraPublicacionLote,
    CaracteristicasCalidad,
    Cosecha,
    EtapaBeneficio,
    Finca,
    Lote,
    ManifestacionInteres,
    Municipio,
)
from fincas.services import (
    listar_manifestaciones_interes_comprador,
    registrar_avance_negociacion,
    despublicar_lote_de_catalogo,
    filtrar_catalogo_lotes,
    listar_manifestaciones_interes_productor,
    lotes_disponibles_en_catalogo,
    marcar_manifestacion_interes_vista,
    normalizar_filtros_catalogo,
    obtener_opciones_filtro_catalogo,
    publicar_lote_en_catalogo,
    registrar_manifestacion_interes,
    validar_lote_para_publicacion,
)
from fincas.views import (
    MENSAJE_CATALOGO_SIN_RESULTADOS_FILTRADO,
    MENSAJE_CATALOGO_VACIO,
)
from catalogos.models import (
    EstadoLote,
    ProcesoBeneficio,
    VariedadCafe,
)
from .base import (
    _RbacWebTestMixin,
    _iniciar_sesion_con_rol,
    _iniciar_sesion_productor,
    _iniciar_sesion_comprador,
    _jwt_bearer_headers,
)


class TestScrum241ValidacionInformacionMinimaPublicacion(TestCase):
    """
    Subtarea: SCRUM-241 / HU19-ST4: Definir la validación de información mínima
    para publicar un lote.

    Criterios de Aceptación (DoD):
    1. Solo se publican lotes con información mínima completa.
    2. La información mínima requerida incluye trazabilidad y calidad:
       - Lote activo y con cantidad mayor a 0 kg.
       - Cosecha asociada activa.
       - Finca asociada activa con municipio asignado (trazabilidad de origen).
       - Variedad de café asignada a la cosecha.
       - Proceso de beneficio asignado al lote (Lavado, Honey, Natural, etc.).
       - Registro de características de calidad asociado, con al menos puntaje
         en taza (SCA) o porcentaje de humedad reportado.
    """

    def setUp(self):
        self.municipio = Municipio.objects.create(
            codigo="MUN-TEST-HU19",
            nombre="Arboledas (HU19)",
            departamento="Norte de Santander",
            activo=True,
        )
        self.productor_id = uuid.uuid4()
        self.finca = Finca.objects.create(
            nombre="Finca Trazable",
            productor_id=self.productor_id,
            municipio=self.municipio,
            activo=True,
        )
        self.variedad = VariedadCafe.objects.create(
            nombre="Castillo",
            especie=VariedadCafe.Especie.ARABICA,
            activo=True,
        )
        self.proceso = ProcesoBeneficio.objects.create(
            codigo="LAVADO_HU19",
            nombre="Lavado",
            activo=True,
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha="2026-07-15",
            cantidad_total=Decimal("600.00"),
            cantidad_disponible=Decimal("600.00"),
            activo=True,
        )
        self.lote = Lote.objects.create(
            codigo="LOTE-HU19-01",
            cosecha=self.cosecha,
            cantidad=Decimal("150.00"),
            proceso_beneficio=self.proceso,
            activo=True,
        )
        EtapaBeneficio.objects.create(
            lote=self.lote,
            etapa=EtapaBeneficio.TipoEtapa.DESPULPADO,
            fecha=date(2026, 7, 16),
        )
        self.calidad = CaracteristicasCalidad.objects.create(
            lote=self.lote,
            puntaje_taza=Decimal("86.50"),
            humedad=Decimal("11.20"),
            merma=Decimal("1.50"),
            perfil_sensorial="Notas a chocolate y frutos rojos",
        )

    def test_lote_completo_con_trazabilidad_y_calidad_es_valido(self):
        """Un lote con todos los requisitos de trazabilidad y calidad aprueba la validación (True, [])."""
        es_valido, errores = validar_lote_para_publicacion(self.lote)
        self.assertTrue(es_valido)
        self.assertEqual(errores, [])

    def test_lote_con_calidad_solo_humedad_es_valido(self):
        """Si solo cuenta con humedad (sin puntaje en taza), es válido para publicación."""
        self.calidad.puntaje_taza = None
        self.calidad.save()
        self.lote.refresh_from_db()

        es_valido, errores = validar_lote_para_publicacion(self.lote)
        self.assertTrue(es_valido)
        self.assertEqual(errores, [])

    def test_lote_con_calidad_solo_puntaje_taza_es_valido(self):
        """Si solo cuenta con puntaje en taza (sin humedad), es válido para publicación."""
        self.calidad.humedad = None
        self.calidad.save()
        self.lote.refresh_from_db()

        es_valido, errores = validar_lote_para_publicacion(self.lote)
        self.assertTrue(es_valido)
        self.assertEqual(errores, [])

    def test_lote_sin_registro_de_calidad_es_invalido(self):
        """Un lote sin evaluación de calidad (HU-15) no puede ser publicado."""
        self.calidad.delete()
        # Forzamos refresco de relación OneToOne
        lote_sin_calidad = Lote.objects.get(pk=self.lote.pk)

        es_valido, errores = validar_lote_para_publicacion(lote_sin_calidad)
        self.assertFalse(es_valido)
        self.assertTrue(any("calidad" in e.lower() for e in errores))

    def test_lote_con_calidad_sin_puntaje_ni_humedad_es_invalido(self):
        """Un registro de calidad vacío (sin puntaje ni humedad) es rechazado."""
        self.calidad.puntaje_taza = None
        self.calidad.humedad = None
        self.calidad.save()
        self.lote.refresh_from_db()

        es_valido, errores = validar_lote_para_publicacion(self.lote)
        self.assertFalse(es_valido)
        self.assertTrue(any("puntaje en taza o el porcentaje de humedad" in e for e in errores))

    def test_lote_sin_proceso_beneficio_es_invalido(self):
        """Un lote sin proceso de beneficio asignado es rechazado por falta de trazabilidad técnica."""
        self.lote.proceso_beneficio = None
        self.lote.save()

        es_valido, errores = validar_lote_para_publicacion(self.lote)
        self.assertFalse(es_valido)
        self.assertTrue(any("proceso de beneficio" in e.lower() for e in errores))

    def test_lote_sin_variedad_en_cosecha_es_invalido(self):
        """Una cosecha sin variedad de café no puede publicar sus lotes."""
        self.cosecha.variedad = None
        self.cosecha.save()
        self.lote.refresh_from_db()

        es_valido, errores = validar_lote_para_publicacion(self.lote)
        self.assertFalse(es_valido)
        self.assertTrue(any("variedad" in e.lower() for e in errores))

    def test_lote_sin_municipio_en_finca_es_invalido(self):
        """Una finca sin municipio no garantiza georreferenciación en el catálogo."""
        self.lote.cosecha.finca.municipio = None

        es_valido, errores = validar_lote_para_publicacion(self.lote)
        self.assertFalse(es_valido)
        self.assertTrue(any("municipio" in e.lower() for e in errores))

    def test_lote_inactivo_es_invalido(self):
        """Un lote inactivo no puede publicarse."""
        self.lote.activo = False
        self.lote.save()

        es_valido, errores = validar_lote_para_publicacion(self.lote)
        self.assertFalse(es_valido)
        self.assertTrue(any("inactivo" in e.lower() for e in errores))

    def test_lote_con_cantidad_cero_es_invalido(self):
        """Un lote con cantidad 0 no puede publicarse en el catálogo."""
        self.lote.cantidad = Decimal("0.00")
        self.lote.save()

        es_valido, errores = validar_lote_para_publicacion(self.lote)
        self.assertFalse(es_valido)
        self.assertTrue(any("mayor a cero" in e.lower() for e in errores))

    def test_cosecha_inactiva_o_finca_inactiva_es_invalida(self):
        """Cosecha o finca inactiva invalida la publicación."""
        self.cosecha.activo = False
        self.cosecha.save()
        self.lote.refresh_from_db()

        es_valido, errores = validar_lote_para_publicacion(self.lote)
        self.assertFalse(es_valido)
        self.assertTrue(any("cosecha" in e.lower() and "inactiva" in e.lower() for e in errores))


class TestScrum240ServiciosPublicacionYBitacora(TestCase):
    """
    Subtareas:
    - SCRUM-240 / HU19-ST2: Implementar la regla de negocio para habilitar la publicación.
    - SCRUM-243 / HU19-ST3: Actualizar el estado del lote en el catálogo público.
    - SCRUM-244 / HU19-ST6: Registrar la publicación del lote para trazabilidad.
    """

    def setUp(self):
        self.municipio = Municipio.objects.create(
            codigo="MUN-SRV-HU19",
            nombre="Salazar (Servicio)",
            departamento="Norte de Santander",
            activo=True,
        )
        self.productor_id = uuid.uuid4()
        self.finca = Finca.objects.create(
            nombre="Finca La Esperanza",
            productor_id=self.productor_id,
            municipio=self.municipio,
            vereda="El Porvenir",
            latitud=Decimal("7.889100"),
            longitud=Decimal("-72.507800"),
            activo=True,
        )
        self.variedad = VariedadCafe.objects.create(
            nombre="Caturra",
            especie=VariedadCafe.Especie.ARABICA,
            activo=True,
        )
        self.proceso = ProcesoBeneficio.objects.create(
            codigo="HONEY_HU19",
            nombre="Honey",
            activo=True,
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha="2026-08-01",
            cantidad_total=Decimal("800.00"),
            cantidad_disponible=Decimal("800.00"),
            activo=True,
        )
        self.lote = Lote.objects.create(
            codigo="LOT-SRV-01",
            cosecha=self.cosecha,
            cantidad=Decimal("200.00"),
            proceso_beneficio=self.proceso,
            activo=True,
        )
        self.calidad = CaracteristicasCalidad.objects.create(
            lote=self.lote,
            puntaje_taza=Decimal("87.25"),
            humedad=Decimal("10.80"),
            merma=Decimal("1.20"),
            perfil_sensorial="Miel, panela y jazmín",
        )
        EtapaBeneficio.objects.create(
            lote=self.lote,
            etapa=EtapaBeneficio.TipoEtapa.DESPULPADO,
            fecha=date(2026, 8, 2),
        )

    def test_publicar_lote_exitoso_actualiza_estado_y_registra_bitacora(self):
        """Al publicar exitosamente, se activa la bandera, fecha, precio y se crea el registro inmutable en bitácora."""
        lote_pub = publicar_lote_en_catalogo(
            lote_id=self.lote.id,
            productor_id=self.productor_id,
            precio_referencial=Decimal("26500.00"),
            realizado_por_id=str(self.productor_id),
            realizado_por_correo="productor.finca@cafepergamo.test",
            observaciones="Lote especial de altura",
        )

        self.assertTrue(lote_pub.publicado_en_catalogo)
        self.assertIsNotNone(lote_pub.fecha_publicacion)
        self.assertEqual(lote_pub.precio_referencial, Decimal("26500.00"))

        # Verificación de bitácora inmutable (SCRUM-244 / HU19-ST6)
        registros = BitacoraPublicacionLote.objects.filter(lote=self.lote)
        self.assertEqual(registros.count(), 1)
        bita = registros.first()
        self.assertEqual(bita.accion, "PUBLICAR")
        self.assertEqual(bita.realizado_por_correo, "productor.finca@cafepergamo.test")
        self.assertEqual(bita.observaciones, "Lote especial de altura")

        # Verificación del snapshot de trazabilidad almacenado
        snapshot = bita.detalles_trazabilidad
        self.assertEqual(snapshot["lote"]["codigo"], "LOT-SRV-01")
        self.assertEqual(snapshot["finca"]["nombre"], "Finca La Esperanza")
        self.assertEqual(snapshot["finca"]["municipio"], "Salazar (Servicio)")
        self.assertEqual(snapshot["cosecha"]["variedad"], "Caturra")
        self.assertEqual(snapshot["proceso_beneficio"], "Honey")
        self.assertEqual(snapshot["calidad"]["puntaje_taza"], 87.25)

    def test_publicar_lote_sin_precio_mantiene_precio_none(self):
        """El precio referencial es opcional para el productor."""
        lote_pub = publicar_lote_en_catalogo(
            lote_id=self.lote.id,
            productor_id=self.productor_id,
            precio_referencial=None,
        )
        self.assertTrue(lote_pub.publicado_en_catalogo)
        self.assertIsNone(lote_pub.precio_referencial)

    def test_publicar_lote_con_precio_invalido_falla(self):
        """Un precio referencial cero o negativo es rechazado con ValidationError."""
        with self.assertRaises(ValidationError) as ctx:
            publicar_lote_en_catalogo(
                lote_id=self.lote.id,
                productor_id=self.productor_id,
                precio_referencial=Decimal("0.00"),
            )
        self.assertIn("precio_referencial", ctx.exception.message_dict)

    def test_publicar_lote_ajeno_lanza_error_de_permiso(self):
        """Aislamiento entre productores: no se puede publicar el lote de otro productor."""
        otro_productor = uuid.uuid4()
        with self.assertRaises(ValidationError) as ctx:
            publicar_lote_en_catalogo(
                lote_id=self.lote.id,
                productor_id=otro_productor,
            )
        self.assertIn("permiso", ctx.exception.message_dict)

    def test_publicar_lote_incompleto_lanza_validation_error_con_lista(self):
        """Si falta información mínima, el servicio lanza ValidationError con lista de detalles."""
        self.calidad.delete()
        with self.assertRaises(ValidationError) as ctx:
            publicar_lote_en_catalogo(
                lote_id=self.lote.id,
                productor_id=self.productor_id,
            )
        self.assertIn("publicacion", ctx.exception.message_dict)
        self.assertTrue(len(ctx.exception.message_dict["publicacion"]) >= 1)

    def test_despublicar_lote_exitoso_actualiza_estado_y_bitacora(self):
        """Retirar un lote del catálogo cambia su estado y genera la traza en la bitácora."""
        # Publicamos primero
        publicar_lote_en_catalogo(lote_id=self.lote.id, productor_id=self.productor_id)

        # Ahora despublicamos
        lote_retirado = despublicar_lote_de_catalogo(
            lote_id=self.lote.id,
            productor_id=self.productor_id,
            realizado_por_id=str(self.productor_id),
            realizado_por_correo="test@cafe.com",
            motivo="Vendido a comprador local",
        )

        self.assertFalse(lote_retirado.publicado_en_catalogo)

        # La bitácora debe tener 2 eventos: PUBLICAR y DESPUBLICAR
        historial = BitacoraPublicacionLote.objects.filter(lote=self.lote).order_by("creado_en", "id")
        self.assertEqual(historial.count(), 2)
        ultimo_evento = historial.last()
        self.assertEqual(ultimo_evento.accion, "DESPUBLICAR")
        self.assertEqual(ultimo_evento.observaciones, "Vendido a comprador local")

    def test_despublicar_lote_no_publicado_lanza_validation_error(self):
        """Intentar retirar un lote que no estaba publicado genera un error controlado."""
        with self.assertRaises(ValidationError) as ctx:
            despublicar_lote_de_catalogo(
                lote_id=self.lote.id,
                productor_id=self.productor_id,
            )
        self.assertIn("publicacion", ctx.exception.message_dict)


class TestScrum239EndpointsRestPublicacion(TestCase):
    """
    Subtarea: SCRUM-239 / HU19-ST1: Crear la acción o endpoint para publicar un lote.
    Endpoints:
    - POST /fincas/api/lotes/<pk>/publicar/
    - POST /fincas/api/lotes/<pk>/despublicar/
    - GET /fincas/api/lotes/<pk>/validar-publicacion/
    """

    def setUp(self):
        self.client = Client()
        self.municipio = Municipio.objects.create(
            codigo="MUN-API-HU19",
            nombre="Bochalema (API)",
            departamento="Norte de Santander",
            activo=True,
        )
        self.productor_id = uuid.uuid4()
        self.finca = Finca.objects.create(
            nombre="Finca API",
            productor_id=self.productor_id,
            municipio=self.municipio,
            activo=True,
        )
        self.variedad = VariedadCafe.objects.create(
            nombre="Geisha",
            especie=VariedadCafe.Especie.ARABICA,
            activo=True,
        )
        self.proceso = ProcesoBeneficio.objects.create(
            codigo="NATURAL_API",
            nombre="Natural",
            activo=True,
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha="2026-07-20",
            cantidad_total=Decimal("500.00"),
            cantidad_disponible=Decimal("500.00"),
            activo=True,
        )
        self.lote = Lote.objects.create(
            codigo="LOT-API-01",
            cosecha=self.cosecha,
            cantidad=Decimal("100.00"),
            proceso_beneficio=self.proceso,
            activo=True,
        )
        self.calidad = CaracteristicasCalidad.objects.create(
            lote=self.lote,
            puntaje_taza=Decimal("89.00"),
            humedad=Decimal("10.50"),
        )
        EtapaBeneficio.objects.create(
            lote=self.lote,
            etapa=EtapaBeneficio.TipoEtapa.DESPULPADO,
            fecha=date(2026, 7, 21),
        )
        self.url_publicar = reverse("api_lote_publicar", kwargs={"pk": self.lote.pk})
        self.url_despublicar = reverse("api_lote_despublicar", kwargs={"pk": self.lote.pk})
        self.url_validar = reverse("api_lote_validar_publicacion", kwargs={"pk": self.lote.pk})

    def test_api_publicar_sin_autenticacion_retorna_401(self):
        """Petición anónima es rechazada con HTTP 401 Unauthorized."""
        response = self.client.post(self.url_publicar, {}, content_type="application/json")
        self.assertEqual(response.status_code, 401)

    @patch("fincas.views.Usuario")
    def test_api_publicar_lote_ajeno_retorna_403(self, mock_usuario_model):
        """Petición con usuario que no es dueño del lote retorna HTTP 403 Forbidden."""
        productor_ajeno = uuid.uuid4()
        mock_usuario_model.objects.filter.return_value.first.return_value = MagicMock(id=productor_ajeno)

        response = self.client.post(
            self.url_publicar,
            {"precio_referencial": "28000.00"},
            content_type="application/json",
            **_jwt_bearer_headers(),
        )
        self.assertEqual(response.status_code, 403)
        self.assertIn("error", response.json())

    @patch("fincas.views.Usuario")
    def test_api_publicar_lote_incompleto_retorna_400_con_detalles(self, mock_usuario_model):
        """Petición para lote incompleto retorna HTTP 400 Bad Request con lista de requisitos pendientes."""
        self.calidad.delete()
        mock_usuario_model.objects.filter.return_value.first.return_value = MagicMock(id=self.productor_id)

        response = self.client.post(
            self.url_publicar,
            {},
            content_type="application/json",
            **_jwt_bearer_headers(),
        )
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertIn("error", data)
        self.assertIn("detalles", data)
        self.assertTrue(len(data["detalles"]) >= 1)

    @patch("fincas.views.Usuario")
    def test_api_publicar_lote_exitoso_retorna_200(self, mock_usuario_model):
        """Petición válida publica el lote y retorna HTTP 200 OK con payload estructurado."""
        mock_usuario_model.objects.filter.return_value.first.return_value = MagicMock(id=self.productor_id)

        response = self.client.post(
            self.url_publicar,
            {
                "precio_referencial": "32000.00",
                "observaciones": "Microlote Geisha Natural",
            },
            content_type="application/json",
            **_jwt_bearer_headers(),
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("mensaje", data)
        self.assertTrue(data["lote"]["publicado_en_catalogo"])
        self.assertEqual(data["lote"]["precio_referencial"], "32000.00")

        self.lote.refresh_from_db()
        self.assertTrue(self.lote.publicado_en_catalogo)

    @patch("fincas.views.Usuario")
    def test_api_despublicar_lote_exitoso_retorna_200(self, mock_usuario_model):
        """Petición válida despublica el lote y retorna HTTP 200 OK."""
        publicar_lote_en_catalogo(lote_id=self.lote.id, productor_id=self.productor_id)
        mock_usuario_model.objects.filter.return_value.first.return_value = MagicMock(id=self.productor_id)

        response = self.client.post(
            self.url_despublicar,
            {"motivo": "Retiro por ajuste de inventario"},
            content_type="application/json",
            **_jwt_bearer_headers(),
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIn("mensaje", data)
        self.assertFalse(data["lote"]["publicado_en_catalogo"])

        self.lote.refresh_from_db()
        self.assertFalse(self.lote.publicado_en_catalogo)

    @patch("fincas.views.Usuario")
    def test_api_validar_publicacion_retorna_200_con_estado(self, mock_usuario_model):
        """GET /fincas/api/lotes/<pk>/validar-publicacion/ responde 200 OK con checklist."""
        mock_usuario_model.objects.filter.return_value.first.return_value = MagicMock(id=self.productor_id)

        response = self.client.get(
            self.url_validar,
            **_jwt_bearer_headers(),
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["puede_publicar"])
        self.assertEqual(data["errores"], [])
        self.assertEqual(data["codigo"], "LOT-API-01")


class TestScrum242VistasWebPublicacionYCatalogo(_RbacWebTestMixin, TestCase):
    """
    Subtareas:
    - SCRUM-242 / HU19-ST5: Mostrar mensajes de error cuando el lote no pueda publicarse.
    - SCRUM-243 / HU19-ST3: Actualizar el estado del lote en el catálogo público.
    """

    def setUp(self):
        self.client = Client()
        self._parchear_rbac_web()
        self.municipio = Municipio.objects.create(
            codigo="MUN-WEB-HU19",
            nombre="Chinácota (Web)",
            departamento="Norte de Santander",
            activo=True,
        )
        self.productor_id = uuid.uuid4()
        self.finca = Finca.objects.create(
            nombre="Finca La Cabaña",
            productor_id=self.productor_id,
            municipio=self.municipio,
            activo=True,
        )
        self.variedad = VariedadCafe.objects.create(
            nombre="Tabi",
            especie=VariedadCafe.Especie.ARABICA,
            activo=True,
        )
        self.proceso = ProcesoBeneficio.objects.create(
            codigo="LAVADO_WEB",
            nombre="Lavado",
            activo=True,
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha="2026-08-10",
            cantidad_total=Decimal("400.00"),
            cantidad_disponible=Decimal("400.00"),
            activo=True,
        )
        self.lote = Lote.objects.create(
            codigo="LOT-WEB-01",
            cosecha=self.cosecha,
            cantidad=Decimal("120.00"),
            proceso_beneficio=self.proceso,
            activo=True,
        )
        self.calidad = CaracteristicasCalidad.objects.create(
            lote=self.lote,
            puntaje_taza=Decimal("85.50"),
            humedad=Decimal("11.00"),
        )
        EtapaBeneficio.objects.create(
            lote=self.lote,
            etapa=EtapaBeneficio.TipoEtapa.DESPULPADO,
            fecha=date(2026, 8, 11),
        )
        self.url_publicar_web = reverse("lote_publicar", kwargs={"pk": self.lote.pk})
        self.url_despublicar_web = reverse("lote_despublicar", kwargs={"pk": self.lote.pk})
        self.url_mis_lotes = reverse("mis_lotes")
        self.url_catalogo = reverse("catalogo")

    def test_web_publicar_lote_sin_sesion_redirige_a_login(self):
        """Petición web sin sesión iniciada redirige al login."""
        response = self.client.post(self.url_publicar_web, {})
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_web_publicar_lote_exitoso_redirige_a_mis_lotes_con_mensaje_exito(self):
        """Publicación web válida actualiza el lote y redirige a 'mis_lotes' con mensaje de éxito."""
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)

        response = self.client.post(
            self.url_publicar_web,
            {
                "precio_referencial": "24000.00",
                "observaciones": "Lote seleccionado de alta cordillera",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.url_mis_lotes)

        self.lote.refresh_from_db()
        self.assertTrue(self.lote.publicado_en_catalogo)
        self.assertEqual(self.lote.precio_referencial, Decimal("24000.00"))

    def test_web_publicar_lote_incompleto_muestra_mensaje_error(self):
        """Publicar un lote incompleto desde la interfaz genera un mensaje flash de error detallado."""
        self.calidad.delete()
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)

        response = self.client.post(self.url_publicar_web, {})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.url_mis_lotes)

        self.lote.refresh_from_db()
        self.assertFalse(self.lote.publicado_en_catalogo)

    def test_web_despublicar_lote_exitoso_redirige_a_mis_lotes(self):
        """Retirar lote desde la interfaz cambia su estado y redirige."""
        publicar_lote_en_catalogo(lote_id=self.lote.id, productor_id=self.productor_id)
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)

        response = self.client.post(
            self.url_despublicar_web,
            {"motivo": "Fin de inventario"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.url_mis_lotes)

        self.lote.refresh_from_db()
        self.assertFalse(self.lote.publicado_en_catalogo)

    def test_web_mis_lotes_renderiza_estado_y_botones_de_catalogo(self):
        """La vista 'Mis Lotes' muestra las columnas de catálogo público y los botones de acción."""
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.get(self.url_mis_lotes)

        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")
        self.assertIn("Catálogo Público", content)
        self.assertIn("LOT-WEB-01", content)
        self.assertIn("Publicar", content)

    def test_web_catalogo_muestra_lotes_publicados_y_excluye_no_publicados(self):
        """El catálogo comercial solo renderiza lotes con publicado_en_catalogo=True."""
        # Lote 1: publicado
        publicar_lote_en_catalogo(
            lote_id=self.lote.id,
            productor_id=self.productor_id,
            precio_referencial=Decimal("29000.00"),
        )

        # Lote 2: NO publicado
        lote_no_pub = Lote.objects.create(
            codigo="LOT-OCULTO-02",
            cosecha=self.cosecha,
            cantidad=Decimal("50.00"),
            proceso_beneficio=self.proceso,
            publicado_en_catalogo=False,
            activo=True,
        )

        response = self.client.get(self.url_catalogo)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        self.assertIn("LOT-WEB-01", content)
        self.assertIn("Finca La Cabaña", content)
        self.assertIn("Chinácota (Web)", content)
        self.assertIn("Tabi", content)
        self.assertIn("85.5", content)
        self.assertIn("29000.00", content)

        # El lote no publicado NO debe aparecer en el catálogo público
        self.assertNotIn("LOT-OCULTO-02", content)


class FiltradoCatalogoComercialHU20Tests(TestCase):
    """
    Suite integral de pruebas para el filtrado del catálogo comercial (HU-20).
    Cubre:
    - SCRUM-246 / HU20-ST1: Interfaz y controles de la barra de filtros.
    - SCRUM-247 / HU20-ST2: Desplegable de municipios con lotes disponibles.
    - SCRUM-248 / HU20-ST4: Reglas, normalización y validación de filtros.
    - SCRUM-249 / HU20-ST5: Consultas de filtrado individual y combinadas con AND.
    - SCRUM-250 / HU20-ST3: Endpoint REST /fincas/api/catalogo/ y respuestas 200/400.
    - SCRUM-251 / HU20-ST6: Filtrado por calidad mínima en taza (SCA).
    - SCRUM-252 / HU20-ST7: Manejo de estado sin resultados con mensajes y botón limpiar.
    - SCRUM-253 / HU20-ST8: Cobertura integral de pruebas unitarias y de integración.
    """

    def setUp(self):
        self.client = Client()
        self.url_catalogo_web = reverse("catalogo")
        self.url_catalogo_api = reverse("api_catalogo")

        self.productor_id = uuid.uuid4()

        # Municipios (utilizar existentes de la fixture o crear si no existen)
        self.mun_toledo = Municipio.objects.filter(nombre="Toledo", departamento="Norte de Santander").first()
        if not self.mun_toledo:
            self.mun_toledo = Municipio.objects.create(codigo="MUN_TOL_20", nombre="Toledo", departamento="Norte de Santander", activo=True)

        self.mun_chinacota = Municipio.objects.filter(nombre="Chinácota", departamento="Norte de Santander").first()
        if not self.mun_chinacota:
            self.mun_chinacota = Municipio.objects.create(codigo="MUN_CHI_20", nombre="Chinácota", departamento="Norte de Santander", activo=True)

        self.mun_salazar = Municipio.objects.filter(nombre="Salazar", departamento="Norte de Santander").first()
        if not self.mun_salazar:
            self.mun_salazar = Municipio.objects.create(codigo="MUN_SAL_20", nombre="Salazar", departamento="Norte de Santander", activo=True)

        # Fincas
        self.finca_toledo = Finca.objects.create(
            nombre="Finca El Roble",
            productor_id=self.productor_id,
            municipio=self.mun_toledo,
            vereda="El Hato",
            activo=True,
        )
        self.finca_chinacota = Finca.objects.create(
            nombre="Finca Bella Vista",
            productor_id=self.productor_id,
            municipio=self.mun_chinacota,
            vereda="Iscalá",
            activo=True,
        )
        self.finca_inactiva = Finca.objects.create(
            nombre="Finca Inactiva",
            productor_id=self.productor_id,
            municipio=self.mun_toledo,
            activo=False,
        )

        # Variedades
        self.var_castillo = VariedadCafe.objects.create(nombre="Castillo HU20", especie=VariedadCafe.Especie.ARABICA, activo=True)
        self.var_geisha = VariedadCafe.objects.create(nombre="Geisha HU20", especie=VariedadCafe.Especie.ARABICA, activo=True)
        self.var_bourbon = VariedadCafe.objects.create(nombre="Bourbon HU20", especie=VariedadCafe.Especie.ARABICA, activo=True)

        # Procesos
        self.proc_lavado = ProcesoBeneficio.objects.create(codigo="PROC_LAV_20", nombre="Lavado HU20", orden=1, activo=True)
        self.proc_natural = ProcesoBeneficio.objects.create(codigo="PROC_NAT_20", nombre="Natural HU20", orden=2, activo=True)
        self.proc_honey = ProcesoBeneficio.objects.create(codigo="PROC_HON_20", nombre="Honey HU20", orden=3, activo=True)

        # Cosechas
        self.cosecha_toledo = Cosecha.objects.create(
            finca=self.finca_toledo,
            variedad=self.var_castillo,
            fecha_cosecha="2026-09-01",
            cantidad_total=Decimal("500.00"),
            cantidad_disponible=Decimal("300.00"),
            activo=True,
        )
        self.cosecha_chinacota = Cosecha.objects.create(
            finca=self.finca_chinacota,
            variedad=self.var_geisha,
            fecha_cosecha="2026-09-15",
            cantidad_total=Decimal("200.00"),
            cantidad_disponible=Decimal("120.00"),
            activo=True,
        )
        self.cosecha_inactiva = Cosecha.objects.create(
            finca=self.finca_toledo,
            variedad=self.var_castillo,
            fecha_cosecha="2026-08-01",
            cantidad_total=Decimal("100.00"),
            cantidad_disponible=Decimal("100.00"),
            activo=False,
        )

        # Lotes publicados disponibles
        # Lote A: Toledo, Castillo, Lavado, 86.5 SCA
        self.lote_a = Lote.objects.create(
            codigo="LOT-TOL-01",
            cosecha=self.cosecha_toledo,
            cantidad=Decimal("100.00"),
            proceso_beneficio=self.proc_lavado,
            publicado_en_catalogo=True,
            precio_referencial=Decimal("26000.00"),
            activo=True,
        )
        self.calidad_a = CaracteristicasCalidad.objects.create(
            lote=self.lote_a,
            puntaje_taza=Decimal("86.50"),
            humedad=Decimal("11.20"),
            perfil_sensorial="Notas a chocolate y jazmín",
        )

        # Lote B: Chinácota, Geisha, Natural, 89.0 SCA
        self.lote_b = Lote.objects.create(
            codigo="LOT-CHI-02",
            cosecha=self.cosecha_chinacota,
            cantidad=Decimal("80.00"),
            proceso_beneficio=self.proc_natural,
            publicado_en_catalogo=True,
            precio_referencial=Decimal("45000.00"),
            activo=True,
        )
        self.calidad_b = CaracteristicasCalidad.objects.create(
            lote=self.lote_b,
            puntaje_taza=Decimal("89.00"),
            humedad=Decimal("10.50"),
            perfil_sensorial="Notas a mandarina y bergamota",
        )

        # Lote C: Toledo, Castillo, Natural, solo humedad (sin puntaje en taza)
        self.lote_c = Lote.objects.create(
            codigo="LOT-TOL-03",
            cosecha=self.cosecha_toledo,
            cantidad=Decimal("50.00"),
            proceso_beneficio=self.proc_natural,
            publicado_en_catalogo=True,
            precio_referencial=Decimal("22000.00"),
            activo=True,
        )
        self.calidad_c = CaracteristicasCalidad.objects.create(
            lote=self.lote_c,
            humedad=Decimal("11.80"),
            perfil_sensorial="Frutos secos y panela",
        )

        # Lotes NO disponibles que deben ser SIEMPRE excluidos
        # Lote agotado (cantidad = 0)
        self.lote_agotado = Lote.objects.create(
            codigo="LOT-AGOTADO",
            cosecha=self.cosecha_toledo,
            cantidad=Decimal("0.00"),
            proceso_beneficio=self.proc_lavado,
            publicado_en_catalogo=True,
            activo=True,
        )
        # Lote no publicado
        self.lote_no_publicado = Lote.objects.create(
            codigo="LOT-NO-PUB",
            cosecha=self.cosecha_toledo,
            cantidad=Decimal("100.00"),
            proceso_beneficio=self.proc_lavado,
            publicado_en_catalogo=False,
            activo=True,
        )
        # Lote inactivo
        self.lote_inactivo = Lote.objects.create(
            codigo="LOT-INACTIVO",
            cosecha=self.cosecha_toledo,
            cantidad=Decimal("100.00"),
            proceso_beneficio=self.proc_lavado,
            publicado_en_catalogo=True,
            activo=False,
        )
        # Lote con cosecha inactiva
        self.lote_cosecha_inactiva = Lote.objects.create(
            codigo="LOT-COS-INACT",
            cosecha=self.cosecha_inactiva,
            cantidad=Decimal("100.00"),
            proceso_beneficio=self.proc_lavado,
            publicado_en_catalogo=True,
            activo=True,
        )

    # --------------------------------------------------------------------------
    # Subtarea: SCRUM-248 / HU20-ST4 (Criterios y reglas de filtrado)
    # --------------------------------------------------------------------------
    def test_lotes_disponibles_filtra_solo_lotes_validos(self):
        """El queryset base solo contiene lotes publicados, activos, con stock y cosecha/finca activa."""
        disponibles = list(lotes_disponibles_en_catalogo())
        self.assertIn(self.lote_a, disponibles)
        self.assertIn(self.lote_b, disponibles)
        self.assertIn(self.lote_c, disponibles)

        self.assertNotIn(self.lote_agotado, disponibles)
        self.assertNotIn(self.lote_no_publicado, disponibles)
        self.assertNotIn(self.lote_inactivo, disponibles)
        self.assertNotIn(self.lote_cosecha_inactiva, disponibles)
        self.assertEqual(len(disponibles), 3)

    def test_normalizar_filtros_catalogo_valida_correctamente(self):
        """La función normaliza parámetros válidos y captura errores con mensajes descriptivos."""
        # Caso válido
        params_validos = {
            "municipio": str(self.mun_toledo.id),
            "variedad": str(self.var_castillo.id),
            "proceso": str(self.proc_lavado.id),
            "puntaje_min": "85.5",
            "q": "   café de altura   ",
        }
        filtros, errores = normalizar_filtros_catalogo(params_validos)
        self.assertEqual(errores, {})
        self.assertEqual(filtros["municipio"], self.mun_toledo.id)
        self.assertEqual(filtros["variedad"], self.var_castillo.id)
        self.assertEqual(filtros["proceso"], self.proc_lavado.id)
        self.assertEqual(filtros["puntaje_min"], Decimal("85.5"))
        self.assertEqual(filtros["q"], "café de altura")

        # Caso con errores
        params_invalidos = {
            "municipio": "letras_en_vez_de_id",
            "variedad": "-5",
            "puntaje_min": "105.0",
        }
        filtros_inv, errores_inv = normalizar_filtros_catalogo(params_invalidos)
        self.assertIn("municipio", errores_inv)
        self.assertIn("variedad", errores_inv)
        self.assertIn("puntaje_min", errores_inv)

    # --------------------------------------------------------------------------
    # Subtarea: SCRUM-247 / HU20-ST2 (Filtro por municipio)
    # --------------------------------------------------------------------------
    def test_filtrar_por_municipio(self):
        """Filtrar por municipio retorna solo lotes cuya finca pertenezca a dicho municipio."""
        lotes_toledo = list(filtrar_catalogo_lotes(municipio=self.mun_toledo.id))
        self.assertIn(self.lote_a, lotes_toledo)
        self.assertIn(self.lote_c, lotes_toledo)
        self.assertNotIn(self.lote_b, lotes_toledo)

        lotes_chinacota = list(filtrar_catalogo_lotes(municipio=self.mun_chinacota.id))
        self.assertEqual(lotes_chinacota, [self.lote_b])

    # --------------------------------------------------------------------------
    # Subtarea: SCRUM-249 / HU20-ST5 (Filtro por variedad y proceso)
    # --------------------------------------------------------------------------
    def test_filtrar_por_variedad(self):
        """Filtrar por variedad retorna lotes de la variedad especificada."""
        lotes_castillo = list(filtrar_catalogo_lotes(variedad=self.var_castillo.id))
        self.assertIn(self.lote_a, lotes_castillo)
        self.assertIn(self.lote_c, lotes_castillo)
        self.assertNotIn(self.lote_b, lotes_castillo)

        lotes_geisha = list(filtrar_catalogo_lotes(variedad=self.var_geisha.id))
        self.assertEqual(lotes_geisha, [self.lote_b])

    def test_filtrar_por_proceso(self):
        """Filtrar por proceso retorna lotes procesados con ese método de beneficio."""
        lotes_lavado = list(filtrar_catalogo_lotes(proceso=self.proc_lavado.id))
        self.assertEqual(lotes_lavado, [self.lote_a])

        lotes_natural = list(filtrar_catalogo_lotes(proceso=self.proc_natural.id))
        self.assertIn(self.lote_b, lotes_natural)
        self.assertIn(self.lote_c, lotes_natural)
        self.assertNotIn(self.lote_a, lotes_natural)

    # --------------------------------------------------------------------------
    # Subtarea: SCRUM-251 / HU20-ST6 (Filtro por calidad mínima SCA)
    # --------------------------------------------------------------------------
    def test_filtrar_por_calidad_minima_puntaje_taza(self):
        """Filtrar por puntaje mínimo en taza excluye lotes con puntaje menor o sin evaluación."""
        # >= 86.0 incluye Lote A (86.5) y Lote B (89.0), excluye Lote C (sin puntaje)
        lotes_86 = list(filtrar_catalogo_lotes(puntaje_min=Decimal("86.00")))
        self.assertIn(self.lote_a, lotes_86)
        self.assertIn(self.lote_b, lotes_86)
        self.assertNotIn(self.lote_c, lotes_86)

        # >= 88.0 incluye solo Lote B (89.0)
        lotes_88 = list(filtrar_catalogo_lotes(puntaje_min=Decimal("88.00")))
        self.assertEqual(lotes_88, [self.lote_b])

    # --------------------------------------------------------------------------
    # Subtarea: SCRUM-249 / HU20-ST5 (Búsqueda por texto y filtros combinados AND)
    # --------------------------------------------------------------------------
    def test_filtrar_por_busqueda_libre_q(self):
        """La búsqueda de texto coincide por código, finca, vereda, municipio y perfil sensorial."""
        # Por código
        self.assertEqual(list(filtrar_catalogo_lotes(q="LOT-CHI")), [self.lote_b])
        # Por nombre de finca
        self.assertEqual(list(filtrar_catalogo_lotes(q="Bella Vista")), [self.lote_b])
        # Por vereda
        self.assertEqual(list(filtrar_catalogo_lotes(q="Iscalá")), [self.lote_b])
        # Por perfil sensorial
        self.assertEqual(list(filtrar_catalogo_lotes(q="bergamota")), [self.lote_b])
        self.assertEqual(list(filtrar_catalogo_lotes(q="chocolate")), [self.lote_a])

    def test_filtros_combinados_con_logica_and(self):
        """Varios filtros aplicados a la vez se combinan con AND estricto."""
        # Toledo + Proceso Natural -> Lote C
        res = list(filtrar_catalogo_lotes(municipio=self.mun_toledo.id, proceso=self.proc_natural.id))
        self.assertEqual(res, [self.lote_c])

        # Toledo + Proceso Natural + puntaje_min 85 -> Vacío (Lote C no tiene puntaje >= 85)
        res_vacio = list(
            filtrar_catalogo_lotes(
                municipio=self.mun_toledo.id,
                proceso=self.proc_natural.id,
                puntaje_min=Decimal("85.00"),
            )
        )
        self.assertEqual(res_vacio, [])

    # --------------------------------------------------------------------------
    # Subtarea: SCRUM-247 / HU20-ST2 (Opciones disponibles para desplegables)
    # --------------------------------------------------------------------------
    def test_obtener_opciones_filtro_catalogo_solo_incluye_existentes(self):
        """Los desplegables solo ofrecen opciones que tengan al menos un lote disponible."""
        opciones = obtener_opciones_filtro_catalogo()

        # Toledo y Chinácota tienen lotes; Salazar NO tiene
        muns = list(opciones["municipios"])
        self.assertIn(self.mun_toledo, muns)
        self.assertIn(self.mun_chinacota, muns)
        self.assertNotIn(self.mun_salazar, muns)

        # Castillo y Geisha tienen lotes; Bourbon NO tiene
        vars_list = list(opciones["variedades"])
        self.assertIn(self.var_castillo, vars_list)
        self.assertIn(self.var_geisha, vars_list)
        self.assertNotIn(self.var_bourbon, vars_list)

        # Lavado y Natural tienen lotes; Honey NO tiene
        procs = list(opciones["procesos"])
        self.assertIn(self.proc_lavado, procs)
        self.assertIn(self.proc_natural, procs)
        self.assertNotIn(self.proc_honey, procs)

    # --------------------------------------------------------------------------
    # Subtarea: SCRUM-250 / HU20-ST3 (API REST del catálogo)
    # --------------------------------------------------------------------------
    def test_api_catalogo_endpoint_publico_200(self):
        """GET /fincas/api/catalogo/ responde 200 sin autenticación con el catálogo completo."""
        response = self.client.get(self.url_catalogo_api)
        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertEqual(data["total"], 3)
        self.assertEqual(len(data["resultados"]), 3)
        codigos = [item["codigo"] for item in data["resultados"]]
        self.assertIn("LOT-TOL-01", codigos)
        self.assertIn("LOT-CHI-02", codigos)
        self.assertIn("LOT-TOL-03", codigos)

    def test_api_catalogo_con_filtros_combinados(self):
        """GET /fincas/api/catalogo/?municipio=...&puntaje_min=88 filtra y responde solo lotes coincidentes."""
        url = f"{self.url_catalogo_api}?municipio={self.mun_chinacota.id}&puntaje_min=88.0"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertEqual(data["total"], 1)
        self.assertEqual(data["resultados"][0]["codigo"], "LOT-CHI-02")
        self.assertEqual(data["resultados"][0]["finca"], "Finca Bella Vista")
        self.assertEqual(data["resultados"][0]["puntaje_taza"], "89.00")

    def test_api_catalogo_sin_resultados_devuelve_mensaje_amigable(self):
        """Cuando los filtros no arrojan resultados, la API devuelve total 0 y mensaje descriptivo."""
        url = f"{self.url_catalogo_api}?q=palabra_que_no_existe_en_ningun_lote"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        data = response.json()

        self.assertEqual(data["total"], 0)
        self.assertEqual(data["resultados"], [])
        self.assertEqual(data["mensaje"], MENSAJE_CATALOGO_SIN_RESULTADOS_FILTRADO)

    def test_api_catalogo_parametros_invalidos_responde_400(self):
        """Parámetros no numéricos o fuera de rango en la API responden 400 Bad Request."""
        url = f"{self.url_catalogo_api}?municipio=abc&puntaje_min=150"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 400)
        data = response.json()
        self.assertIn("error", data)
        self.assertIn("municipio", data["detalles"])
        self.assertIn("puntaje_min", data["detalles"])

    # --------------------------------------------------------------------------
    # Subtarea: SCRUM-246, SCRUM-252 (Vista Web del Catálogo y Estados Vacíos)
    # --------------------------------------------------------------------------
    def test_web_catalogo_renderiza_barra_de_filtros_y_opciones(self):
        """La vista web del catálogo renderiza la barra de filtros con los desplegables poblados."""
        response = self.client.get(self.url_catalogo_web)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        self.assertIn("Filtrar Lotes Disponibles", content)
        self.assertIn("id_filtro_municipio", content)
        self.assertIn("id_filtro_variedad", content)
        self.assertIn("id_filtro_proceso", content)
        self.assertIn("id_filtro_puntaje_min", content)
        self.assertIn("id_filtro_q", content)

        # Municipios con lotes deben aparecer en el HTML
        self.assertIn("Toledo", content)
        self.assertIn("Chinácota", content)
        # Salazar NO debe aparecer en el select
        self.assertNotIn("<option value=\"\" >Salazar", content)

    def test_web_catalogo_filtrado_exitoso_muestra_chips_activos(self):
        """Al filtrar por GET, la vista web muestra los lotes filtrados y los badges de filtros activos."""
        url = f"{self.url_catalogo_web}?municipio={self.mun_chinacota.id}&puntaje_min=88"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        self.assertIn("LOT-CHI-02", content)
        self.assertNotIn("LOT-TOL-01", content)
        self.assertIn("Filtros activos:", content)
        self.assertIn("≥ 88 pts SCA", content)

    def test_web_catalogo_sin_resultados_muestra_mensaje_y_boton_limpiar(self):
        """Si un filtro no arroja resultados, muestra el mensaje amigable y el botón para limpiar filtros."""
        url = f"{self.url_catalogo_web}?q=inexistente9999"
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        self.assertIn("No hay lotes que coincidan con los filtros", content)
        self.assertIn(MENSAJE_CATALOGO_SIN_RESULTADOS_FILTRADO, content)
        self.assertIn("Ver todos los lotes disponibles", content)

    def test_web_catalogo_completamente_vacio_muestra_mensaje_general(self):
        """Si no hay ningún lote publicado en el catálogo, muestra el estado general vacío."""
        Lote.objects.all().delete()
        response = self.client.get(self.url_catalogo_web)
        self.assertEqual(response.status_code, 200)
        content = response.content.decode("utf-8")

        self.assertIn("No hay lotes publicados en este momento", content)
        self.assertIn(MENSAJE_CATALOGO_VACIO, content)


class CatalogoDisenoVitrinaTests(TestCase):
    """Rediseño visual del catálogo: hero, filtros flotantes y tarjetas de lote."""

    def setUp(self):
        self.client = Client()
        self.url = reverse("catalogo")
        self.productor_id = uuid.uuid4()
        mun = Municipio.objects.filter(departamento="Norte de Santander").first() or Municipio.objects.create(
            codigo="MUN_DIS_01", nombre="Cúcuta", departamento="Norte de Santander", activo=True
        )
        finca = Finca.objects.create(
            nombre="Finca Vitrina", productor_id=self.productor_id, municipio=mun, vereda="La Ingeniera", activo=True
        )
        variedad = VariedadCafe.objects.create(nombre="Caturra Vitrina", especie=VariedadCafe.Especie.ARABICA, activo=True)
        proceso = ProcesoBeneficio.objects.create(codigo="PROC_VIT_01", nombre="Honey Vitrina", orden=1, activo=True)
        estado = EstadoLote.objects.get_or_create(codigo="PUBLICADO", defaults={"nombre": "Publicado", "activo": True})[0]
        cosecha = Cosecha.objects.create(
            finca=finca, variedad=variedad, fecha_cosecha="2026-09-01",
            cantidad_total=Decimal("600.00"), cantidad_disponible=Decimal("300.00"), activo=True,
        )
        self.lote = Lote.objects.create(
            codigo="LOTE-VITRINA-1", cosecha=cosecha, cantidad=Decimal("300.00"), proceso_beneficio=proceso,
            estado_lote=estado, publicado_en_catalogo=True, precio_referencial=Decimal("25000.00"), activo=True,
        )

    def test_muestra_hero_con_resumen_del_catalogo(self):
        html = self.client.get(self.url).content.decode("utf-8")
        self.assertIn("cat-hero", html)
        self.assertIn("1</strong> lote en el catálogo", html)
        self.assertIn("Trazabilidad verificada", html)

    def test_tarjeta_muestra_datos_del_lote_con_foto_decorativa(self):
        html = self.client.get(self.url).content.decode("utf-8")
        self.assertIn("cat-card", html)
        self.assertIn("cat-proceso-honey", html)
        self.assertIn("Lote LOTE-VITRINA-1", html)
        self.assertIn("Finca Vitrina", html)
        self.assertIn("Caturra Vitrina", html)
        self.assertIn("Honey Vitrina", html)
        self.assertIn("300.00 kg", html)
        self.assertIn("$25000.00", html)

    def test_lote_sin_precio_muestra_a_convenir(self):
        Lote.objects.filter(pk=self.lote.pk).update(precio_referencial=None)
        self.assertContains(self.client.get(self.url), "A convenir")

    def test_ya_no_usa_estilos_azules_por_defecto_de_bootstrap(self):
        html = self.client.get(self.url).content.decode("utf-8")
        self.assertNotIn("bg-primary", html)
        self.assertNotIn("btn-primary", html)
        self.assertNotIn("#4f46e5", html)

    def test_conserva_controles_del_formulario_de_filtros(self):
        html = self.client.get(self.url).content.decode("utf-8")
        for ident in (
            "form-filtros-catalogo", "btn-aplicar-filtros", "id_filtro_municipio",
            "id_filtro_variedad", "id_filtro_proceso", "id_filtro_puntaje_min", "id_filtro_q",
        ):
            self.assertIn(ident, html)

    def test_tarjetas_no_reutilizan_fotos_del_resto_del_sitio(self):
        from django.contrib.staticfiles import finders
        html = self.client.get(self.url).content.decode("utf-8")
        self.assertNotIn("cat-foto-", html)
        css = open(finders.find("css/styles.css"), encoding="utf-8").read()
        inicio = css.index(".cat-card-media {")
        fin = css.index(".cat-proceso-anaerobico")
        bloque = css[inicio:fin]
        for foto in ("card-finca", "card-catalogo", "card-trazabilidad", "hero-coffee"):
            self.assertNotIn(foto, bloque)


class CatalogoImagenPorProcesoTests(CatalogoDisenoVitrinaTests):
    """La foto de cada tarjeta depende del proceso de beneficio del lote."""

    def _proceso(self, nombre):
        ProcesoBeneficio.objects.filter(pk=self.lote.proceso_beneficio_id).update(nombre=nombre)

    def test_filtro_reconoce_los_procesos_habituales(self):
        from usuarios.templatetags.catalogo_tags import foto_proceso
        casos = {
            "Lavado (Húmedo)": "lavado", "Beneficio húmedo": "lavado", "Washed": "lavado",
            "Honey (Miel)": "honey", "Miel amarilla": "honey",
            "Natural": "natural", "Secado natural al sol": "natural",
            "Anaeróbico": "anaerobico", "Natural anaeróbico": "anaerobico", "Fermentación controlada": "anaerobico",
            "Descafeinado": "generico", "": "generico", None: "generico",
        }
        for nombre, esperado in casos.items():
            with self.subTest(nombre=nombre):
                self.assertEqual(foto_proceso(nombre), esperado)

    def test_tarjeta_usa_la_clase_del_proceso(self):
        for nombre, clase in (
            ("Lavado (Húmedo)", "cat-proceso-lavado"), ("Honey (Miel)", "cat-proceso-honey"),
            ("Natural", "cat-proceso-natural"), ("Anaeróbico", "cat-proceso-anaerobico"),
        ):
            with self.subTest(nombre=nombre):
                self._proceso(nombre)
                self.assertContains(self.client.get(self.url), clase)

    def test_proceso_desconocido_usa_la_imagen_generica(self):
        self._proceso("Descafeinado")
        html = self.client.get(self.url).content.decode("utf-8")
        self.assertIn("cat-proceso-generico", html)

    def test_tarjeta_no_muestra_etiqueta_de_imagen_ilustrativa(self):
        self.assertNotContains(self.client.get(self.url), "Imagen ilustrativa")

    def test_imagenes_por_proceso_existen_en_estaticos(self):
        from django.contrib.staticfiles import finders
        for nombre in ("lavado", "honey", "natural", "anaerobico", "generico"):
            self.assertIsNotNone(finders.find("img/procesos/%s.jpg" % nombre), nombre)


class TestScrum264EndpointManifestarInteres(_RbacWebTestMixin, TestCase):
    """
    Pruebas unitarias y de integración para la exposición del endpoint
    y servicio de manifestación de interés sobre lotes (HU-22 / SCRUM-264).
    """

    def setUp(self):
        self.client = Client()
        self._parchear_rbac_web()
        self.municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first()
        if not self.municipio:
            self.municipio = Municipio.objects.create(
                codigo="MUN-TOLEDO-HU22",
                nombre="Toledo",
                departamento="Norte de Santander",
                activo=True,
            )

        self.productor_id = uuid.uuid4()
        self.comprador_id = uuid.uuid4()
        self.otro_comprador_id = uuid.uuid4()

        self.finca = Finca.objects.create(
            nombre="Finca La Esperanza HU22",
            productor_id=self.productor_id,
            municipio=self.municipio,
            vereda="El Diamante",
            activo=True,
        )

        self.variedad = VariedadCafe.objects.create(
            nombre="Castillo HU22",
            especie=VariedadCafe.Especie.ARABICA,
            activo=True,
        )

        self.proceso = ProcesoBeneficio.objects.create(
            codigo="LAVADO_HU22",
            nombre="Lavado Tradicional",
            activo=True,
        )

        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha="2026-08-10",
            cantidad_total=Decimal("1200.00"),
            cantidad_disponible=Decimal("600.00"),
            activo=True,
        )

        self.lote_publicado = Lote.objects.create(
            codigo="LOTE-HU22-001",
            cosecha=self.cosecha,
            proceso_beneficio=self.proceso,
            cantidad=Decimal("350.00"),
            precio_referencial=Decimal("18500.00"),
            publicado_en_catalogo=True,
            activo=True,
        )

        self.lote_no_publicado = Lote.objects.create(
            codigo="LOTE-HU22-002",
            cosecha=self.cosecha,
            proceso_beneficio=self.proceso,
            cantidad=Decimal("250.00"),
            publicado_en_catalogo=False,
            activo=True,
        )

        self.lote_inactivo = Lote.objects.create(
            codigo="LOTE-HU22-003",
            cosecha=self.cosecha,
            proceso_beneficio=self.proceso,
            cantidad=Decimal("100.00"),
            publicado_en_catalogo=True,
            activo=False,
        )

    def _iniciar_sesion(self, usuario_id, correo="comprador@example.com", rol="COMPRADOR"):
        session = self.client.session
        session["usuario_id"] = str(usuario_id)
        session["correo"] = correo
        session["usuario_email"] = correo
        session["rol"] = rol
        session.save()

    def test_servicio_valida_existencia_lote(self):
        """Lote inexistente arroja ValidationError informando que no existe."""
        with self.assertRaises(ValidationError) as ctx:
            registrar_manifestacion_interes(
                lote_id=999999,
                comprador_id=self.comprador_id,
            )
        self.assertIn("lote", ctx.exception.message_dict)

    def test_servicio_valida_lote_inactivo(self):
        """Lote inactivo no puede recibir manifestaciones de interés."""
        with self.assertRaises(ValidationError) as ctx:
            registrar_manifestacion_interes(
                lote_id=self.lote_inactivo.id,
                comprador_id=self.comprador_id,
            )
        self.assertIn("lote", ctx.exception.message_dict)
        self.assertIn("activo", ctx.exception.message_dict["lote"][0])

    def test_servicio_valida_lote_no_publicado_en_catalogo(self):
        """Lote no publicado en catálogo comercial rechaza manifestación."""
        with self.assertRaises(ValidationError) as ctx:
            registrar_manifestacion_interes(
                lote_id=self.lote_no_publicado.id,
                comprador_id=self.comprador_id,
            )
        self.assertIn("lote", ctx.exception.message_dict)
        self.assertIn("catálogo", ctx.exception.message_dict["lote"][0])

    def test_servicio_rechaza_interes_propio_productor(self):
        """Un productor no puede manifestar interés sobre su propio lote."""
        with self.assertRaises(ValidationError) as ctx:
            registrar_manifestacion_interes(
                lote_id=self.lote_publicado.id,
                comprador_id=self.productor_id,
            )
        self.assertIn("comprador", ctx.exception.message_dict)
        self.assertIn("propio lote", ctx.exception.message_dict["comprador"][0])

    def test_servicio_valida_cantidad_positiva(self):
        """Cantidad menor o igual a cero es rechazada."""
        with self.assertRaises(ValidationError) as ctx:
            registrar_manifestacion_interes(
                lote_id=self.lote_publicado.id,
                comprador_id=self.comprador_id,
                cantidad_kg=Decimal("0.00"),
            )
        self.assertIn("cantidad_kg", ctx.exception.message_dict)

    def test_servicio_valida_cantidad_no_exceda_stock_disponible(self):
        """Cantidad mayor al stock del lote (350 kg) es rechazada."""
        with self.assertRaises(ValidationError) as ctx:
            registrar_manifestacion_interes(
                lote_id=self.lote_publicado.id,
                comprador_id=self.comprador_id,
                cantidad_kg=Decimal("400.00"),
            )
        self.assertIn("cantidad_kg", ctx.exception.message_dict)
        self.assertIn("superar el stock", ctx.exception.message_dict["cantidad_kg"][0])

    def test_servicio_manifestacion_exitosa_por_id_o_codigo(self):
        """Registro exitoso devuelve el contrato con los datos esperados."""
        res_id = registrar_manifestacion_interes(
            lote_id=self.lote_publicado.id,
            comprador_id=self.comprador_id,
            comprador_correo="comprador@cafes.com",
            cantidad_kg=Decimal("150.00"),
            mensaje="Interesado en adquirir muestra inicial.",
            telefono_contacto="+57 312 0000000",
        )
        self.assertEqual(res_id["lote_id"], self.lote_publicado.id)
        self.assertEqual(res_id["lote_codigo"], "LOTE-HU22-001")
        self.assertEqual(res_id["estado"], "REGISTRADO")
        self.assertTrue(res_id["notificado"])
        self.assertEqual(res_id["cantidad_kg"], "150.00")

        # Prueba con código textual
        res_cod = registrar_manifestacion_interes(
            lote_id=self.lote_publicado.codigo,
            comprador_id=self.comprador_id,
        )
        self.assertEqual(res_cod["lote_codigo"], "LOTE-HU22-001")

    def test_vista_web_rechaza_metodo_get(self):
        """El endpoint web solo admite POST (405 Method Not Allowed)."""
        url = reverse("lote_manifestar_interes_web", kwargs={"pk": self.lote_publicado.pk})
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 405)

    def test_vista_web_redirecciona_a_login_si_es_anonimo(self):
        """Usuario no autenticado es redirigido a login al intentar POST tradicional."""
        url = reverse("lote_manifestar_interes_web", kwargs={"pk": self.lote_publicado.pk})
        resp = self.client.post(url, {"cantidad_kg": "50.00"})
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("login"), resp.url)

    def test_vista_web_ajax_responde_401_si_es_anonimo(self):
        """Petición asíncrona no autenticada responde 401 Unauthorized JSON."""
        url = reverse("lote_manifestar_interes_web", kwargs={"pk": self.lote_publicado.pk})
        resp = self.client.post(
            url,
            data=json.dumps({"cantidad_kg": "50.00"}),
            content_type="application/json",
            headers={"x-requested-with": "XMLHttpRequest"},
        )
        self.assertEqual(resp.status_code, 401)
        data = resp.json()
        self.assertFalse(data["ok"])

    def test_vista_web_post_exitoso_y_redireccion(self):
        """Comprador autenticado registra interés y es redirigido con mensaje exitoso."""
        self._iniciar_sesion(self.comprador_id)
        url = reverse("lote_manifestar_interes_web", kwargs={"pk": self.lote.pk if hasattr(self, 'lote') else self.lote_publicado.pk})
        resp = self.client.post(
            url,
            {
                "cantidad_kg": "100.00",
                "mensaje": "Quiero cotizar este lote",
                "telefono_contacto": "3001234567",
                "next": reverse("catalogo"),
            },
            follow=False,
        )
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse("catalogo"))
        # Verificar mensaje en el storage de mensajes
        messages = list(get_messages(resp.wsgi_request))
        self.assertTrue(any("manifestación de interés" in str(m) for m in messages))

    def test_vista_web_ajax_post_exitoso_retorna_201_json(self):
        """Petición AJAX autenticada retorna 201 Created con payload estructurado."""
        self._iniciar_sesion(self.comprador_id)
        url = reverse("lote_manifestar_interes_web", kwargs={"pk": self.lote_publicado.pk})
        resp = self.client.post(
            url,
            data=json.dumps({
                "cantidad_kg": "80.00",
                "mensaje": "Oferta formal de compra",
            }),
            content_type="application/json",
            headers={"x-requested-with": "XMLHttpRequest"},
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertIn("notificada al productor", data["mensaje"])
        self.assertEqual(data["data"]["cantidad_kg"], "80.00")

    def test_api_rest_interes_requiere_autenticacion(self):
        """El endpoint REST responde 401 si no hay usuario autenticado."""
        url = reverse("api_lote_manifestar_interes", kwargs={"pk": self.lote_publicado.pk})
        resp = self.client.post(url, data={}, content_type="application/json")
        self.assertEqual(resp.status_code, 401)

    def test_api_rest_interes_post_exitoso(self):
        """El endpoint REST registra la manifestación y responde 201 Created."""
        self._iniciar_sesion(self.comprador_id)
        url = reverse("api_lote_manifestar_interes", kwargs={"pk": self.lote_publicado.pk})
        payload = {
            "cantidad_kg": "50.00",
            "mensaje": "Interés desde API Móvil",
            "telefono_contacto": "+57 320 1112233",
        }
        resp = self.client.post(url, data=json.dumps(payload), content_type="application/json")
        self.assertEqual(resp.status_code, 201)
        body = resp.json()
        self.assertIn("manifestacion", body)
        self.assertEqual(body["manifestacion"]["lote_codigo"], "LOTE-HU22-001")
        self.assertEqual(body["manifestacion"]["estado"], "REGISTRADO")

    def test_api_rest_interes_valida_datos_invalidos(self):
        """El endpoint REST rechaza datos no válidos con 400 Bad Request."""
        self._iniciar_sesion(self.comprador_id)
        url = reverse("api_lote_manifestar_interes", kwargs={"pk": self.lote_publicado.pk})
        payload = {
            "cantidad_kg": "-10.00",  # Cantidad negativa
        }
        resp = self.client.post(url, data=json.dumps(payload), content_type="application/json")
        self.assertEqual(resp.status_code, 400)


class TestScrum265InterfazManifestarInteresYCatalogo(_RbacWebTestMixin, TestCase):
    """
    Pruebas unitarias de interfaz y feedback UX para la acción de manifestar interés
    en el catálogo y ficha digital (HU22-ST6 / SCRUM-265, HU22-ST7 / SCRUM-266).
    """

    def setUp(self):
        self.client = Client()
        self._parchear_rbac_web()
        self.municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first()
        if not self.municipio:
            self.municipio = Municipio.objects.create(
                codigo="MUN-TOLEDO-UI",
                nombre="Toledo",
                departamento="Norte de Santander",
                activo=True,
            )

        self.productor_id = uuid.uuid4()
        self.comprador_id = uuid.uuid4()

        self.finca = Finca.objects.create(
            nombre="Finca Vista Hermosa",
            productor_id=self.productor_id,
            municipio=self.municipio,
            vereda="Santa Inés",
            activo=True,
        )

        self.variedad = VariedadCafe.objects.create(
            nombre="Bourbon Rosado",
            especie=VariedadCafe.Especie.ARABICA,
            activo=True,
        )

        self.proceso = ProcesoBeneficio.objects.create(
            codigo="HONEY_UI",
            nombre="Honey",
            activo=True,
        )

        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha="2026-09-01",
            cantidad_total=Decimal("800.00"),
            cantidad_disponible=Decimal("400.00"),
            activo=True,
        )

        self.lote = Lote.objects.create(
            codigo="LOT-UI-2026-01",
            cosecha=self.cosecha,
            proceso_beneficio=self.proceso,
            cantidad=Decimal("200.00"),
            precio_referencial=Decimal("22000.00"),
            publicado_en_catalogo=True,
            activo=True,
        )

        self.calidad = CaracteristicasCalidad.objects.create(
            lote=self.lote,
            puntaje_taza=Decimal("86.50"),
            humedad=Decimal("11.20"),
            perfil_sensorial="Notas florales, jazmín y miel.",
        )

    def _iniciar_sesion(self, usuario_id, correo="comprador.ui@example.com", rol="COMPRADOR"):
        session = self.client.session
        session["usuario_id"] = str(usuario_id)
        session["correo"] = correo
        session["usuario_email"] = correo
        session["rol"] = rol
        session.save()

    def test_catalogo_muestra_boton_manifestar_interes_en_tarjeta(self):
        """La grilla del catálogo incluye el botón interactivo de manifestar interés por cada lote."""
        url = reverse("catalogo")
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Manifestar Interés")
        self.assertContains(resp, f'id="btn-manifestar-interes-{self.lote.id}"')
        self.assertContains(resp, 'data-bs-target="#modalManifestarInteres"')
        self.assertContains(resp, f'data-lote-codigo="{self.lote.codigo}"')

    def test_catalogo_incluye_modal_de_formulario_y_modal_de_confirmacion(self):
        """La plantilla catalogo.html contiene el modal de captura y el modal de éxito (SCRUM-266)."""
        url = reverse("catalogo")
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'id="modalManifestarInteres"')
        self.assertContains(resp, 'name="cantidad_kg"')
        self.assertContains(resp, 'name="mensaje"')
        self.assertContains(resp, 'name="telefono_contacto"')
        self.assertContains(resp, 'id="modalConfirmacionInteresExito"')
        self.assertContains(resp, "¡Interés Manifestado con Éxito!")

    def test_ficha_digital_muestra_boton_y_modal_de_interes_comercial(self):
        """La Ficha Digital pública consolida la sección comercial con botón y modal de interés."""
        url = reverse("lote_ficha_digital_web", kwargs={"codigo": self.lote.codigo})
        # Quien consulta la ficha como comprador/visitante no gestiona lotes: la sección comercial es suya.
        with patch(
            "usuarios.templatetags.rbac_tags.usuario_tiene_permiso",
            side_effect=lambda rol, permiso: permiso not in ("lotes.consultar", "lotes.crear"),
        ):
            resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'id="btn-manifestar-interes-ficha"')
        self.assertContains(resp, 'id="modalManifestarInteresFicha"')
        self.assertContains(resp, 'id="modalConfirmacionInteresFichaExito"')

    def test_confirmacion_al_comprador_via_ajax_devuelve_payload_de_exito(self):
        """El flujo asíncrono responde confirmación estructurada para el feedback del comprador."""
        self._iniciar_sesion(self.comprador_id)
        url = reverse("lote_manifestar_interes_web", kwargs={"pk": self.lote.pk})
        resp = self.client.post(
            url,
            data=json.dumps({"cantidad_kg": "50.00", "mensaje": "Solicitud de prueba"}),
            content_type="application/json",
            headers={"x-requested-with": "XMLHttpRequest"},
        )
        self.assertEqual(resp.status_code, 201)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertIn("notificada al productor", data["mensaje"])
        self.assertEqual(data["data"]["lote_codigo"], self.lote.codigo)


class TestScrum267PruebasRegistroYNotificacionInteres(TestCase):
    """
    Batería exhaustiva de pruebas unitarias y de integración para certificar el
    cumplimiento de los criterios de aceptación de la HU-22 (SCRUM-267):
    - Criterio 1: La manifestación queda registrada.
    - Criterio 2: La manifestación es notificada al productor/comercializador del lote.
    """

    def setUp(self):
        self.client = Client()
        self.municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first()
        if not self.municipio:
            self.municipio = Municipio.objects.create(
                codigo="MUN-TOLEDO-ST8",
                nombre="Toledo",
                departamento="Norte de Santander",
                activo=True,
            )

        self.productor_id = uuid.uuid4()
        self.comprador_1_id = uuid.uuid4()
        self.comprador_2_id = uuid.uuid4()

        self.finca = Finca.objects.create(
            nombre="Finca La Samaria",
            productor_id=self.productor_id,
            municipio=self.municipio,
            vereda="El Roble",
            activo=True,
        )

        self.variedad = VariedadCafe.objects.create(
            nombre="Geisha Especial",
            especie=VariedadCafe.Especie.ARABICA,
            activo=True,
        )

        self.proceso = ProcesoBeneficio.objects.create(
            codigo="ANAEROBICO_ST8",
            nombre="Anaeróbico 72h",
            activo=True,
        )

        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha="2026-09-15",
            cantidad_total=Decimal("1500.00"),
            cantidad_disponible=Decimal("1500.00"),
            activo=True,
        )

        self.lote_a = Lote.objects.create(
            codigo="LOT-ST8-001",
            cosecha=self.cosecha,
            proceso_beneficio=self.proceso,
            cantidad=Decimal("500.00"),
            precio_referencial=Decimal("28000.00"),
            publicado_en_catalogo=True,
            activo=True,
        )

        self.lote_b = Lote.objects.create(
            codigo="LOT-ST8-002",
            cosecha=self.cosecha,
            proceso_beneficio=self.proceso,
            cantidad=Decimal("300.00"),
            precio_referencial=Decimal("25000.00"),
            publicado_en_catalogo=True,
            activo=True,
        )

    def test_criterio1_registro_completo_con_contrato_estructurado(self):
        """Certifica Criterio 1: La manifestación queda registrada con todos los metadatos necesarios."""
        resultado = registrar_manifestacion_interes(
            lote_id=self.lote_a.id,
            comprador_id=self.comprador_1_id,
            comprador_correo="comprador.especial@mercado.com",
            cantidad_kg=Decimal("250.00"),
            mensaje="Interés en lote para exportación a Europa.",
            telefono_contacto="+57 315 8889900",
        )

        self.assertIsNotNone(resultado["id"])
        self.assertTrue(resultado["id"].startswith("INT-"))
        self.assertEqual(resultado["lote_id"], self.lote_a.id)
        self.assertEqual(resultado["lote_codigo"], "LOT-ST8-001")
        self.assertEqual(resultado["finca_nombre"], "Finca La Samaria")
        self.assertEqual(resultado["productor_id"], str(self.productor_id))
        self.assertEqual(resultado["comprador_id"], str(self.comprador_1_id))
        self.assertEqual(resultado["comprador_correo"], "comprador.especial@mercado.com")
        self.assertEqual(resultado["cantidad_kg"], "250.00")
        self.assertEqual(resultado["mensaje"], "Interés en lote para exportación a Europa.")
        self.assertEqual(resultado["telefono_contacto"], "+57 315 8889900")
        self.assertEqual(resultado["estado"], "REGISTRADO")

    def test_criterio2_notificacion_al_productor_del_lote(self):
        """Certifica Criterio 2: La manifestación es notificada al productor del lote con la información requerida."""
        resultado = registrar_manifestacion_interes(
            lote_id=self.lote_a.id,
            comprador_id=self.comprador_1_id,
            comprador_correo="juan.comprador@tostadores.com",
            cantidad_kg=Decimal("100.00"),
            mensaje="Propuesta de compra inmediata para despacho en Bucaramanga.",
            telefono_contacto="+57 301 5554433",
        )

        # La respuesta confirma que se generó la notificación
        self.assertTrue(resultado["notificado"])
        # Incluye los canales de contacto requeridos para la notificación
        self.assertEqual(resultado["productor_id"], str(self.productor_id))
        self.assertIn("La Samaria", resultado["productor_nombre"])
        self.assertEqual(resultado["comprador_correo"], "juan.comprador@tostadores.com")

    def test_multiples_compradores_en_el_mismo_lote_tienen_solicitudes_unicas(self):
        """Dos compradores distintos registran interés en el mismo lote de forma independiente."""
        reg1 = registrar_manifestacion_interes(
            lote_id=self.lote_a.id,
            comprador_id=self.comprador_1_id,
            comprador_correo="comprador1@example.com",
            cantidad_kg=Decimal("100.00"),
        )
        reg2 = registrar_manifestacion_interes(
            lote_id=self.lote_a.id,
            comprador_id=self.comprador_2_id,
            comprador_correo="comprador2@example.com",
            cantidad_kg=Decimal("150.00"),
        )

        self.assertNotEqual(reg1["id"], reg2["id"])
        self.assertNotEqual(reg1["comprador_id"], reg2["comprador_id"])
        self.assertEqual(reg1["lote_codigo"], reg2["lote_codigo"])
        self.assertEqual(reg1["estado"], "REGISTRADO")
        self.assertEqual(reg2["estado"], "REGISTRADO")

    def test_un_mismo_comprador_puede_manifestar_interes_en_multiples_lotes(self):
        """Un comprador registra interés en dos lotes distintos con éxito."""
        reg_lote_a = registrar_manifestacion_interes(
            lote_id=self.lote_a.id,
            comprador_id=self.comprador_1_id,
            cantidad_kg=Decimal("200.00"),
        )
        reg_lote_b = registrar_manifestacion_interes(
            lote_id=self.lote_b.id,
            comprador_id=self.comprador_1_id,
            cantidad_kg=Decimal("100.00"),
        )

        self.assertEqual(reg_lote_a["lote_codigo"], "LOT-ST8-001")
        self.assertEqual(reg_lote_b["lote_codigo"], "LOT-ST8-002")
        self.assertNotEqual(reg_lote_a["id"], reg_lote_b["id"])

    def test_limite_exacto_de_stock_disponible_es_admitido(self):
        """Solicitar exactamente todo el stock del lote (500 kg) es válido."""
        resultado = registrar_manifestacion_interes(
            lote_id=self.lote_a.id,
            comprador_id=self.comprador_1_id,
            cantidad_kg=Decimal("500.00"),
        )
        self.assertEqual(resultado["cantidad_kg"], "500.00")

    def test_superar_stock_incluso_por_un_gramo_es_rechazado(self):
        """Solicitar 500.01 kg sobre un stock de 500.00 kg es rechazado."""
        with self.assertRaises(ValidationError) as ctx:
            registrar_manifestacion_interes(
                lote_id=self.lote_a.id,
                comprador_id=self.comprador_1_id,
                cantidad_kg=Decimal("500.01"),
            )
        self.assertIn("cantidad_kg", ctx.exception.message_dict)
        self.assertIn("superar el stock", ctx.exception.message_dict["cantidad_kg"][0])

    def test_preservacion_de_caracteres_especiales_y_tildes(self):
        """Mensajes con tildes, signos de puntuación y saltos de línea se preservan íntegros."""
        mensaje_complejo = "¡Hola! ¿Tienen disponibilidad de envío a Medellín? Interesado en 150 kg café año 2026."
        resultado = registrar_manifestacion_interes(
            lote_id=self.lote_a.id,
            comprador_id=self.comprador_1_id,
            mensaje=mensaje_complejo,
        )
        self.assertEqual(resultado["mensaje"], mensaje_complejo)

    def test_mock_disparo_notificacion_externa(self):
        """Simula y verifica que el flujo dispara correctamente el mecanismo de notificación."""
        # Se captura 'ahora_fijo' ANTES de iniciar el parche: con persistencia
        # real (ManifestacionInteres.full_clean/save), notificado_en debe ser
        # un datetime de verdad, no el MagicMock que devolvia timezone.now()
        # si se le llamaba ya con el parche activo pero sin return_value fijo.
        ahora_fijo = timezone.now()
        with patch("fincas.services.timezone.now", return_value=ahora_fijo):
            resultado = registrar_manifestacion_interes(
                lote_id=self.lote_a.id,
                comprador_id=self.comprador_1_id,
                comprador_correo="test@comprador.com",
            )
            self.assertEqual(resultado["fecha_registro"], ahora_fijo.isoformat())
            self.assertTrue(resultado["notificado"])


class ManifestacionInteresHU22Tests(TestCase):
    """
    HU-22 (SCRUM-231): Manifestar interés sobre un lote específico.

    Subtareas propias (DT):
    - SCRUM-260 / HU22-ST1: Definir el mecanismo de notificación al
      productor/comercializador (in-app, sin correo -- RNF: el proyecto
      no tiene EMAIL_BACKEND configurado).
    - SCRUM-261 / HU22-ST2: Modelar y persistir la manifestación de
      interés.
    - SCRUM-262 / HU22-ST3: Diseñar el flujo de manifestación de interés
      para un lote (comprador -> servicio -> persistencia -> notificación
      in-app -> panel del productor).
    - SCRUM-263 / HU22-ST4: Validar permisos y existencia del lote antes
      de registrar el interés.

    Estas pruebas también protegen el "contrato" de datos (claves del
    diccionario que retorna `registrar_manifestacion_interes`) del que
    ya dependen las subtareas ST5-ST8 de Luis Francisco
    (rama francisco-epi6-hu22, commits b5ce830/e440b53/1211c21).
    """

    def setUp(self):
        self.municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first()
        self.productor_id = uuid.uuid4()
        self.comprador_id = uuid.uuid4()
        self.finca = Finca.objects.create(
            nombre="Finca El Mirador", productor_id=self.productor_id, municipio=self.municipio
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca, fecha_cosecha="2026-09-01", cantidad_total=Decimal("300.00")
        )
        self.lote = Lote.objects.create(
            codigo="LOTEHU22",
            cosecha=self.cosecha,
            cantidad=Decimal("100.00"),
            publicado_en_catalogo=True,
        )

    def _datos(self, **extra):
        datos = {
            "lote_id": self.lote,
            "comprador_id": self.comprador_id,
            "comprador_correo": "comprador@example.com",
            "cantidad_kg": "20.00",
            "mensaje": "Me interesa este lote, ¿sigue disponible?",
            "telefono_contacto": "3001234567",
        }
        datos.update(extra)
        return datos

    # --------------------------- ST2: persistencia ---------------------------

    def test_la_manifestacion_queda_persistida_en_base_de_datos(self):
        resultado = registrar_manifestacion_interes(**self._datos())
        self.assertEqual(ManifestacionInteres.objects.count(), 1)
        manifestacion = ManifestacionInteres.objects.get()
        self.assertEqual(manifestacion.lote_id, self.lote.pk)
        self.assertEqual(str(manifestacion.comprador_id), str(self.comprador_id))
        self.assertEqual(manifestacion.cantidad_kg, Decimal("20.00"))
        self.assertEqual(manifestacion.mensaje, "Me interesa este lote, ¿sigue disponible?")
        self.assertEqual(resultado["id"], f"INT-{manifestacion.pk:06d}")

    def test_se_pueden_registrar_varias_manifestaciones_sobre_el_mismo_lote(self):
        registrar_manifestacion_interes(**self._datos())
        otro_comprador = uuid.uuid4()
        registrar_manifestacion_interes(**self._datos(comprador_id=otro_comprador, cantidad_kg="5.00"))
        self.assertEqual(ManifestacionInteres.objects.filter(lote=self.lote).count(), 2)

    def test_el_contrato_de_respuesta_mantiene_las_claves_que_ya_usan_las_subtareas_st5_st8(self):
        resultado = registrar_manifestacion_interes(**self._datos())
        claves_esperadas = {
            "id", "lote_id", "lote_codigo", "finca_nombre", "productor_id",
            "productor_nombre", "productor_correo", "comprador_id", "comprador_correo",
            "cantidad_kg", "mensaje", "telefono_contacto", "fecha_registro",
            "estado", "notificado",
        }
        self.assertEqual(set(resultado.keys()), claves_esperadas)
        self.assertEqual(resultado["lote_codigo"], "LOTEHU22")
        self.assertEqual(resultado["estado"], ManifestacionInteres.EstadoManifestacion.REGISTRADO)

    def test_acepta_identificar_el_lote_por_codigo_en_lugar_del_objeto(self):
        resultado = registrar_manifestacion_interes(**self._datos(lote_id="LOTEHU22"))
        self.assertEqual(resultado["lote_id"], self.lote.pk)

    def test_la_cantidad_de_interes_es_opcional(self):
        resultado = registrar_manifestacion_interes(**self._datos(cantidad_kg=None))
        self.assertIsNone(resultado["cantidad_kg"])
        self.assertIsNone(ManifestacionInteres.objects.get().cantidad_kg)

    # --------------------------- ST1: notificación in-app ---------------------------

    def test_al_registrarse_queda_notificado_de_inmediato_sin_usar_correo(self):
        resultado = registrar_manifestacion_interes(**self._datos())
        manifestacion = ManifestacionInteres.objects.get()
        self.assertTrue(resultado["notificado"])
        self.assertIsNotNone(manifestacion.notificado_en)

    def test_el_productor_puede_listar_las_manifestaciones_recibidas_sobre_sus_lotes(self):
        registrar_manifestacion_interes(**self._datos())
        otro_productor_id = uuid.uuid4()
        otra_finca = Finca.objects.create(
            nombre="Finca Ajena", productor_id=otro_productor_id, municipio=self.municipio
        )
        otra_cosecha = Cosecha.objects.create(
            finca=otra_finca, fecha_cosecha="2026-09-02", cantidad_total=Decimal("50.00")
        )
        otro_lote = Lote.objects.create(
            codigo="LOTEAJENO", cosecha=otra_cosecha, cantidad=Decimal("50.00"), publicado_en_catalogo=True
        )
        registrar_manifestacion_interes(**self._datos(lote_id=otro_lote, comprador_id=uuid.uuid4()))

        recibidas = listar_manifestaciones_interes_productor(productor_id=self.productor_id)
        self.assertEqual(recibidas.count(), 1)
        self.assertEqual(recibidas.first().lote_id, self.lote.pk)

    def test_marcar_como_vista_actualiza_estado_y_fecha(self):
        registrar_manifestacion_interes(**self._datos())
        manifestacion = ManifestacionInteres.objects.get()
        self.assertFalse(manifestacion.vista_por_productor)

        marcar_manifestacion_interes_vista(manifestacion_id=manifestacion.pk, productor_id=self.productor_id)

        manifestacion.refresh_from_db()
        self.assertTrue(manifestacion.vista_por_productor)
        self.assertIsNotNone(manifestacion.vista_en)

    def test_listar_solo_no_vistas_excluye_las_ya_marcadas(self):
        registrar_manifestacion_interes(**self._datos())
        manifestacion = ManifestacionInteres.objects.get()
        marcar_manifestacion_interes_vista(manifestacion_id=manifestacion.pk, productor_id=self.productor_id)

        pendientes = listar_manifestaciones_interes_productor(productor_id=self.productor_id, solo_no_vistas=True)
        self.assertEqual(pendientes.count(), 0)

    # --------------------------- ST4: permisos y existencia del lote ---------------------------

    def test_rechaza_marcar_como_vista_una_manifestacion_de_un_lote_que_no_es_del_productor(self):
        registrar_manifestacion_interes(**self._datos())
        manifestacion = ManifestacionInteres.objects.get()
        productor_ajeno = uuid.uuid4()
        with self.assertRaises(ValidationError) as ctx:
            marcar_manifestacion_interes_vista(manifestacion_id=manifestacion.pk, productor_id=productor_ajeno)
        self.assertIn("permiso", ctx.exception.message_dict)
        manifestacion.refresh_from_db()
        self.assertFalse(manifestacion.vista_por_productor)

    def test_rechaza_lote_inexistente(self):
        with self.assertRaises(ValidationError) as ctx:
            registrar_manifestacion_interes(**self._datos(lote_id=999999))
        self.assertIn("lote", ctx.exception.message_dict)
        self.assertEqual(ManifestacionInteres.objects.count(), 0)

    def test_rechaza_lote_inactivo(self):
        self.lote.activo = False
        self.lote.save(update_fields=["activo"])
        with self.assertRaises(ValidationError) as ctx:
            registrar_manifestacion_interes(**self._datos())
        self.assertIn("lote", ctx.exception.message_dict)

    def test_rechaza_lote_no_publicado_en_catalogo(self):
        self.lote.publicado_en_catalogo = False
        self.lote.save(update_fields=["publicado_en_catalogo"])
        with self.assertRaises(ValidationError) as ctx:
            registrar_manifestacion_interes(**self._datos())
        self.assertIn("lote", ctx.exception.message_dict)
        self.assertEqual(ManifestacionInteres.objects.count(), 0)

    def test_rechaza_sin_comprador_identificado(self):
        with self.assertRaises(ValidationError) as ctx:
            registrar_manifestacion_interes(**self._datos(comprador_id=None))
        self.assertIn("comprador", ctx.exception.message_dict)

    def test_rechaza_que_el_propio_productor_manifieste_interes_sobre_su_lote(self):
        with self.assertRaises(ValidationError) as ctx:
            registrar_manifestacion_interes(**self._datos(comprador_id=self.productor_id))
        self.assertIn("comprador", ctx.exception.message_dict)
        self.assertEqual(ManifestacionInteres.objects.count(), 0)

    def test_rechaza_cantidad_no_positiva(self):
        with self.assertRaises(ValidationError) as ctx:
            registrar_manifestacion_interes(**self._datos(cantidad_kg="0"))
        self.assertIn("cantidad_kg", ctx.exception.message_dict)

    def test_rechaza_cantidad_mayor_al_stock_disponible_del_lote(self):
        with self.assertRaises(ValidationError) as ctx:
            registrar_manifestacion_interes(**self._datos(cantidad_kg="500.00"))
        self.assertIn("cantidad_kg", ctx.exception.message_dict)
        self.assertEqual(ManifestacionInteres.objects.count(), 0)

    def test_rechaza_mensaje_demasiado_largo(self):
        with self.assertRaises(ValidationError) as ctx:
            registrar_manifestacion_interes(**self._datos(mensaje="x" * 1001))
        self.assertIn("mensaje", ctx.exception.message_dict)

    def test_operacion_atomica_no_guarda_nada_si_falla_una_validacion(self):
        with self.assertRaises(ValidationError):
            registrar_manifestacion_interes(**self._datos(cantidad_kg="500.00"))
        self.assertFalse(ManifestacionInteres.objects.exists())

    def test_no_se_puede_borrar_un_lote_con_manifestaciones_de_interes(self):
        registrar_manifestacion_interes(**self._datos())
        with self.assertRaises(ProtectedError):
            self.lote.delete()
        self.assertTrue(Lote.objects.filter(pk=self.lote.pk).exists())


class RestriccionRolComercioHU22Tests(TestCase):
    """
    HU22: restringir las vistas de gestion comercial por rol -- "quien es
    comprador tiene las vistas de comprador y quien es productor tiene las
    vistas de productor" (pedido explicito del usuario). Un comprador no
    debe poder crear/consultar fincas, lotes o cosechas, ni publicar lotes
    ni registrar etapas de beneficio (exclusivas del productor); y, a la
    inversa, un productor no debe poder manifestar interes sobre un lote
    (exclusiva del comprador).

    Se valida contra la matriz RBAC real tal como esta sembrada en
    Supabase (MATRIZ_RBAC_VIGENTE, en usuarios/tests.py), simulada de
    punta a punta con la misma tecnica que ya usa HU04-ST6
    (usuarios.tests.MatrizPermisosSecurityTests /
    _mockear_matriz_real), en vez de solo confiar en que cada vista por
    separado llama al decorador correcto.
    """

    def setUp(self):
        self.client = Client()
        self.municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first()
        self.productor_id = uuid.uuid4()
        self.finca = Finca.objects.create(
            nombre="Finca HU22 Restriccion", productor_id=self.productor_id, municipio=self.municipio
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca, fecha_cosecha="2026-09-01", cantidad_total=Decimal("300.00")
        )
        self.lote = Lote.objects.create(
            codigo="LOTERESTR", cosecha=self.cosecha, cantidad=Decimal("100.00"),
            publicado_en_catalogo=True,
        )

        from usuarios.tests import _mockear_matriz_real

        parche = patch("usuarios.models.RolPermiso")
        mock_rol_permiso = parche.start()
        self.addCleanup(parche.stop)
        _mockear_matriz_real(mock_rol_permiso)

    # ------------------------ COMPRADOR: vistas vedadas ------------------------

    def test_comprador_no_puede_ver_el_formulario_de_registrar_finca(self):
        _iniciar_sesion_comprador(self.client)
        response = self.client.get(reverse("finca_registro"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("home"))

    def test_comprador_no_puede_ver_mis_fincas(self):
        _iniciar_sesion_comprador(self.client)
        response = self.client.get(reverse("mis_fincas"))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("home"))

    def test_comprador_no_puede_ver_el_formulario_de_registrar_cosecha(self):
        _iniciar_sesion_comprador(self.client)
        response = self.client.get(reverse("cosecha_registro"))
        self.assertEqual(response.status_code, 302)

    def test_comprador_no_puede_ver_el_formulario_de_registrar_lote(self):
        _iniciar_sesion_comprador(self.client)
        response = self.client.get(reverse("lote_registro"))
        self.assertEqual(response.status_code, 302)

    def test_comprador_no_puede_ver_mis_lotes(self):
        _iniciar_sesion_comprador(self.client)
        response = self.client.get(reverse("mis_lotes"))
        self.assertEqual(response.status_code, 302)

    def test_comprador_no_puede_registrar_etapa_de_beneficio(self):
        _iniciar_sesion_comprador(self.client)
        response = self.client.get(reverse("lote_etapa_registro", kwargs={"pk": self.lote.pk}))
        self.assertEqual(response.status_code, 302)

    def test_comprador_no_puede_publicar_un_lote(self):
        _iniciar_sesion_comprador(self.client)
        response = self.client.post(reverse("lote_publicar", kwargs={"pk": self.lote.pk}))
        self.assertEqual(response.status_code, 302)

    def test_comprador_anonimo_sin_sesion_redirige_a_login(self):
        response = self.client.get(reverse("mis_fincas"))
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    # ------------------------ PRODUCTOR: sigue pudiendo como siempre ------------------------

    def test_productor_si_puede_ver_el_formulario_de_registrar_finca(self):
        _iniciar_sesion_productor(self.client)
        response = self.client.get(reverse("finca_registro"))
        self.assertEqual(response.status_code, 200)

    def test_productor_si_puede_ver_mis_fincas(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.get(reverse("mis_fincas"))
        self.assertEqual(response.status_code, 200)

    def test_productor_si_puede_ver_mis_lotes(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.get(reverse("mis_lotes"))
        self.assertEqual(response.status_code, 200)

    def test_productor_si_puede_ver_el_formulario_de_registrar_lote(self):
        # self.productor_id es dueno de self.finca/self.cosecha (con saldo
        # disponible), para ejercitar el 200 real y no la redireccion de
        # negocio "debe tener una cosecha con saldo" (ajena al permiso RBAC).
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.get(reverse("lote_registro"))
        self.assertEqual(response.status_code, 200)

    # ------------------------ manifestar interes: solo el comprador ------------------------

    def test_comprador_si_puede_manifestar_interes(self):
        _iniciar_sesion_comprador(self.client)
        response = self.client.post(
            reverse("lote_manifestar_interes_web", kwargs={"pk": self.lote.pk}),
            {"mensaje": "Interesado en este lote"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("catalogo"))

        from fincas.models import ManifestacionInteres
        self.assertTrue(ManifestacionInteres.objects.filter(lote=self.lote).exists())

    def test_productor_no_puede_manifestar_interes(self):
        _iniciar_sesion_productor(self.client)
        response = self.client.post(
            reverse("lote_manifestar_interes_web", kwargs={"pk": self.lote.pk}),
            {"mensaje": "Interesado en este lote"},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("home"))

        from fincas.models import ManifestacionInteres
        self.assertFalse(ManifestacionInteres.objects.filter(lote=self.lote).exists())

    # ------------------------ navegacion: botones ocultos segun el rol ------------------------

    def test_comprador_no_ve_el_boton_mi_panel_ni_registrar_finca_en_el_home(self):
        _iniciar_sesion_comprador(self.client)
        respuesta_home = self.client.get(reverse("home"))
        # No basta con buscar el texto "Mi Panel": tambien aparece dentro de
        # un comentario HTML del template. Lo que de verdad importa es que no
        # exista el enlace clickeable (su href real).
        self.assertNotContains(respuesta_home, reverse("mis_fincas"))
        self.assertNotContains(respuesta_home, reverse("finca_registro"))

        respuesta_catalogo = self.client.get(reverse("catalogo"))
        self.assertNotContains(respuesta_catalogo, reverse("mis_lotes"))

    def test_productor_si_ve_el_boton_mi_panel_y_registrar_finca_en_el_home(self):
        _iniciar_sesion_productor(self.client)
        respuesta_home = self.client.get(reverse("home"))
        self.assertContains(respuesta_home, "Mi Panel")
        self.assertContains(respuesta_home, "Registrar Finca")


class PanelManifestacionesInteresProductorHU22Tests(TestCase):
    """
    HU22 (SCRUM-231): el productor necesita un lugar real donde ver las
    manifestaciones de interes que recibio sobre sus lotes publicados (el
    mecanismo de notificacion in-app de ST1/SCRUM-260). Cubre:

    - El boton "Interesados" en Mis Lotes solo lo ve quien tiene permiso de
      'lotes.consultar' (productor), nunca un comprador.
    - El panel de manifestaciones solo muestra las de los lotes del
      productor que inicio sesion, nunca las de otro productor.
    - Marcar una manifestacion como vista funciona de verdad (POST real) y
      queda reflejado tanto en el detalle como en el contador de "sin ver".
    - El boton "Manifestar Interés" del catalogo ahora se oculta para quien no
      tiene el permiso 'manifestaciones_interes.crear' (p.ej. un productor
      autenticado), no solo para los anonimos.
    """

    def setUp(self):
        self.client = Client()

        from usuarios.tests import _mockear_matriz_real
        self._parche_matriz = patch("usuarios.models.RolPermiso")
        mock_rol_permiso = self._parche_matriz.start()
        self.addCleanup(self._parche_matriz.stop)
        _mockear_matriz_real(mock_rol_permiso)

        self.municipio = Municipio.objects.create(
            nombre="Toledo HU22P", departamento="Norte de Santander"
        )
        self.productor_id = uuid.uuid4()
        self.otro_productor_id = uuid.uuid4()

        self.finca = Finca.objects.create(
            nombre="Finca Panel HU22",
            productor_id=self.productor_id,
            municipio=self.municipio,
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca, fecha_cosecha="2026-09-01", cantidad_total=Decimal("300.00")
        )
        self.lote = Lote.objects.create(
            codigo="LOTEPANELHU22",
            cosecha=self.cosecha,
            cantidad=Decimal("100.00"),
            publicado_en_catalogo=True,
        )

        self.finca_ajena = Finca.objects.create(
            nombre="Finca Ajena HU22",
            productor_id=self.otro_productor_id,
            municipio=self.municipio,
        )
        self.cosecha_ajena = Cosecha.objects.create(
            finca=self.finca_ajena, fecha_cosecha="2026-09-01", cantidad_total=Decimal("100.00")
        )
        self.lote_ajeno = Lote.objects.create(
            codigo="LOTEAJENOHU22",
            cosecha=self.cosecha_ajena,
            cantidad=Decimal("50.00"),
            publicado_en_catalogo=True,
        )

    # ------------------------ boton "Interesados" en Mis Lotes ------------------------

    def test_productor_ve_el_boton_interesados_en_mis_lotes(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        respuesta = self.client.get(reverse("mis_lotes"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, reverse("mis_manifestaciones_interes"))
        self.assertContains(respuesta, "Interesados")

    def test_comprador_no_puede_acceder_al_panel_de_manifestaciones(self):
        _iniciar_sesion_comprador(self.client)
        respuesta = self.client.get(reverse("mis_manifestaciones_interes"))
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(respuesta.url, reverse("home"))

    def test_anonimo_redirige_a_login_al_entrar_al_panel(self):
        respuesta = self.client.get(reverse("mis_manifestaciones_interes"))
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn(reverse("login"), respuesta.url)

    # ------------------------ el productor ve sus propias manifestaciones ------------------------

    def test_productor_ve_la_manifestacion_real_que_le_mandaron(self):
        comprador_id = uuid.uuid4()
        registrar_manifestacion_interes(
            lote_id=self.lote.pk,
            comprador_id=comprador_id,
            comprador_correo="comprador.panel@example.com",
            mensaje="Quiero este cafe",
            cantidad_kg=Decimal("20.00"),
        )

        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        respuesta = self.client.get(reverse("mis_manifestaciones_interes"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "LOTEPANELHU22")
        self.assertContains(respuesta, "comprador.panel@example.com")
        self.assertContains(respuesta, "Quiero este cafe")
        self.assertContains(respuesta, "Nuevo")

    def test_productor_no_ve_manifestaciones_de_lotes_ajenos(self):
        registrar_manifestacion_interes(
            lote_id=self.lote_ajeno.pk,
            comprador_id=uuid.uuid4(),
            comprador_correo="otro.comprador@example.com",
        )

        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        respuesta = self.client.get(reverse("mis_manifestaciones_interes"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, "LOTEAJENOHU22")
        self.assertNotContains(respuesta, "otro.comprador@example.com")

    def test_panel_vacio_muestra_mensaje_de_estado_vacio(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        respuesta = self.client.get(reverse("mis_manifestaciones_interes"))
        self.assertContains(respuesta, "Todavía no has recibido manifestaciones de interés")

    def test_contador_de_sin_ver_aparece_en_mis_lotes(self):
        registrar_manifestacion_interes(
            lote_id=self.lote.pk,
            comprador_id=uuid.uuid4(),
            comprador_correo="contador@example.com",
        )
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        respuesta = self.client.get(reverse("mis_lotes"))
        self.assertContains(respuesta, "1")

    # ------------------------ marcar como vista ------------------------

    def test_productor_puede_marcar_su_manifestacion_como_vista(self):
        registrar_manifestacion_interes(
            lote_id=self.lote.pk,
            comprador_id=uuid.uuid4(),
            comprador_correo="marcar@example.com",
        )
        manifestacion_id = ManifestacionInteres.objects.get(
            lote=self.lote, comprador_correo="marcar@example.com"
        ).pk

        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        respuesta = self.client.post(
            reverse("manifestacion_interes_marcar_vista", kwargs={"pk": manifestacion_id})
        )
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(respuesta.url, reverse("mis_manifestaciones_interes"))

        manifestacion = ManifestacionInteres.objects.get(pk=manifestacion_id)
        self.assertTrue(manifestacion.vista_por_productor)

    def test_otro_productor_no_puede_marcar_como_vista_una_manifestacion_ajena(self):
        registrar_manifestacion_interes(
            lote_id=self.lote.pk,
            comprador_id=uuid.uuid4(),
            comprador_correo="ajena@example.com",
        )
        manifestacion_id = ManifestacionInteres.objects.get(
            lote=self.lote, comprador_correo="ajena@example.com"
        ).pk

        _iniciar_sesion_productor(self.client, usuario_id=self.otro_productor_id)
        self.client.post(
            reverse("manifestacion_interes_marcar_vista", kwargs={"pk": manifestacion_id})
        )

        manifestacion = ManifestacionInteres.objects.get(pk=manifestacion_id)
        self.assertFalse(manifestacion.vista_por_productor)

    def test_marcar_como_vista_rechaza_metodo_get(self):
        registrar_manifestacion_interes(
            lote_id=self.lote.pk,
            comprador_id=uuid.uuid4(),
            comprador_correo="getmetodo@example.com",
        )
        manifestacion_id = ManifestacionInteres.objects.get(
            lote=self.lote, comprador_correo="getmetodo@example.com"
        ).pk

        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        respuesta = self.client.get(
            reverse("manifestacion_interes_marcar_vista", kwargs={"pk": manifestacion_id})
        )
        self.assertEqual(respuesta.status_code, 405)

    # ------------------------ "Manifestar Interés" ahora oculto tambien para el productor ------------------------

    def test_boton_me_interesa_oculto_para_productor_en_el_catalogo(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        respuesta = self.client.get(reverse("catalogo"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, "Manifestar Interés")

    def test_boton_me_interesa_visible_para_comprador_en_el_catalogo(self):
        _iniciar_sesion_comprador(self.client)
        respuesta = self.client.get(reverse("catalogo"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Manifestar Interés")


class MisInteresesCompradorTests(TestCase):
    """
    Panel "Mis intereses" del comprador: lista de solo lectura con las
    manifestaciones de interés que él envió y el estado de sus negociaciones.
    Cubre el servicio, la autorización por rol y la privacidad entre compradores.
    """

    def setUp(self):
        self.client = Client()
        municipio, _ = Municipio.objects.get_or_create(
            codigo="MUN-INT",
            defaults={"nombre": "Toledo INT", "departamento": "Norte de Santander", "activo": True},
        )
        self.productor_id = uuid.uuid4()
        self.comprador_id = uuid.uuid4()
        self.otro_comprador_id = uuid.uuid4()
        finca = Finca.objects.create(
            nombre="Finca Intereses", productor_id=self.productor_id, municipio=municipio, vereda="La Palma", activo=True
        )
        variedad = VariedadCafe.objects.create(nombre="Castillo INT", especie=VariedadCafe.Especie.ARABICA, activo=True)
        proceso = ProcesoBeneficio.objects.create(codigo="LAVADO_INT", nombre="Lavado INT", activo=True)
        cosecha = Cosecha.objects.create(
            finca=finca, variedad=variedad, fecha_cosecha="2026-08-10",
            cantidad_total=Decimal("1200.00"), cantidad_disponible=Decimal("600.00"), activo=True,
        )
        self.lote = Lote.objects.create(
            codigo="LOTE-INT-001", cosecha=cosecha, proceso_beneficio=proceso,
            cantidad=Decimal("350.00"), precio_referencial=Decimal("18500.00"),
            publicado_en_catalogo=True, activo=True,
        )
        self.url = reverse("mis_intereses")

    def _interes(self, comprador_id, **extra):
        datos = {"lote": self.lote, "comprador_id": comprador_id, "cantidad_kg": Decimal("100.00")}
        datos.update(extra)
        return ManifestacionInteres.objects.create(**datos)

    # ------------------------------- servicio -------------------------------
    def test_servicio_devuelve_solo_los_intereses_del_comprador(self):
        propio = self._interes(self.comprador_id)
        self._interes(self.otro_comprador_id)
        filas = listar_manifestaciones_interes_comprador(comprador_id=self.comprador_id)
        self.assertEqual([f["manifestacion"].pk for f in filas], [propio.pk])

    def test_servicio_sin_comprador_devuelve_lista_vacia(self):
        self._interes(self.comprador_id)
        self.assertEqual(listar_manifestaciones_interes_comprador(comprador_id=None), [])

    def test_sin_negociacion_el_estado_es_enviada(self):
        self._interes(self.comprador_id)
        fila = listar_manifestaciones_interes_comprador(comprador_id=self.comprador_id)[0]
        self.assertEqual(fila["estado"], "ENVIADA")
        self.assertIsNone(fila["negociacion"])
        self.assertFalse(fila["cerrada"])

    def test_con_avances_refleja_estado_y_ultimo_avance(self):
        manifestacion = self._interes(self.comprador_id)
        registrar_avance_negociacion(
            manifestacion_id=manifestacion.pk, productor_id=self.productor_id,
            cantidad_kg="100.00", precio_por_kg="18000.00",
        )
        registrar_avance_negociacion(
            manifestacion_id=manifestacion.pk, productor_id=self.productor_id,
            cantidad_kg="120.00", precio_por_kg="18300.00",
        )
        fila = listar_manifestaciones_interes_comprador(comprador_id=self.comprador_id)[0]
        self.assertEqual(fila["estado"], "EN_NEGOCIACION")
        self.assertEqual(fila["total_avances"], 2)
        self.assertEqual(fila["ultimo_avance"].precio_por_kg, Decimal("18300.00"))
        self.assertFalse(fila["cerrada"])

    def test_una_negociacion_aceptada_queda_cerrada_con_precio_acordado(self):
        manifestacion = self._interes(self.comprador_id)
        registrar_avance_negociacion(
            manifestacion_id=manifestacion.pk, productor_id=self.productor_id,
            estado="ACEPTADA", cantidad_kg="100.00", precio_por_kg="18000.00",
        )
        fila = listar_manifestaciones_interes_comprador(comprador_id=self.comprador_id)[0]
        self.assertEqual(fila["estado"], "ACEPTADA")
        self.assertTrue(fila["cerrada"])
        self.assertEqual(fila["precio_acordado_por_kg"], Decimal("18000.00"))

    # --------------------------------- vista ---------------------------------
    def test_el_comprador_ve_su_panel_y_no_el_de_otros(self):
        self._interes(self.comprador_id, mensaje="Quiero este lote")
        otro_lote = Lote.objects.create(
            codigo="LOTE-INT-AJENO", cosecha=self.lote.cosecha, cantidad=Decimal("50.00"),
            publicado_en_catalogo=True, activo=True,
        )
        ManifestacionInteres.objects.create(lote=otro_lote, comprador_id=self.otro_comprador_id)
        _iniciar_sesion_con_rol(self.client, "COMPRADOR", usuario_id=self.comprador_id)
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "LOTE-INT-001")
        self.assertContains(resp, "Quiero este lote")
        self.assertNotContains(resp, "LOTE-INT-AJENO")

    def test_sin_intereses_muestra_el_estado_vacio(self):
        _iniciar_sesion_con_rol(self.client, "COMPRADOR", usuario_id=self.comprador_id)
        resp = self.client.get(self.url)
        self.assertContains(resp, "Todavía no has manifestado interés")

    def test_el_panel_es_de_solo_lectura_sin_formularios_de_negociacion(self):
        manifestacion = self._interes(self.comprador_id)
        _iniciar_sesion_con_rol(self.client, "COMPRADOR", usuario_id=self.comprador_id)
        resp = self.client.get(self.url)
        self.assertNotContains(resp, reverse("manifestacion_interes_negociacion", kwargs={"pk": manifestacion.pk}))
        self.assertNotContains(resp, "Registrar avance")

    def test_el_productor_no_entra_al_panel_del_comprador(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        resp = self.client.get(self.url)
        self.assertNotEqual(resp.status_code, 200)

    def test_un_visitante_sin_sesion_no_entra(self):
        resp = self.client.get(self.url)
        self.assertNotEqual(resp.status_code, 200)

    # ---------------------------------- menú ----------------------------------
    def test_el_menu_del_comprador_muestra_mis_intereses_y_oculta_catalogos_maestros(self):
        _iniciar_sesion_con_rol(self.client, "COMPRADOR", usuario_id=self.comprador_id)
        resp = self.client.get(reverse("catalogo"))
        self.assertContains(resp, "Mis intereses")
        self.assertNotContains(resp, reverse("administrar_trazabilidad"))

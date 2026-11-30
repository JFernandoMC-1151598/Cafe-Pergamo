"""
Pruebas complementarias de analítica y panel del productor (Fase 1 refactor).

Archivo independiente de `fincas/tests.py` para ampliar cobertura de backend
y API REST (filtros combinados, JWT y resumen de panel) sin generar conflictos
con cambios en curso de frontend.
"""

from datetime import date
from decimal import Decimal
import uuid

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse
from rest_framework_simplejwt.tokens import AccessToken

from catalogos.models import VariedadCafe
from fincas.models import Cosecha, Finca, Lote, ManifestacionInteres, Municipio
from fincas.services import obtener_metricas_dashboard, resumen_panel_productor


class DashboardFiltrosYJWTRestTests(TestCase):
    """Cobertura adicional de filtros multicriterio, JWT y permisos RBAC en Dashboard."""

    @classmethod
    def setUpTestData(cls):
        cls.url_dashboard_api = reverse("api_v1_dashboard_indicadores")
        cls.productor_id = uuid.uuid4()
        cls.otro_productor_id = uuid.uuid4()
        cls.comprador_id = uuid.uuid4()

        cls.mun_toledo = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first() or Municipio.objects.create(
            codigo="MUN-TOL-EXT",
            nombre="Toledo",
            departamento="Norte de Santander",
            activo=True,
        )
        cls.var_castillo = VariedadCafe.objects.create(
            nombre="Castillo Extra",
            especie=VariedadCafe.Especie.ARABICA,
            activo=True,
        )

        cls.finca_1 = Finca.objects.create(
            nombre="Finca Norte Extra",
            productor_id=cls.productor_id,
            municipio=cls.mun_toledo,
            latitud=Decimal("7.310000"),
            longitud=Decimal("-72.480000"),
            activo=True,
        )
        cls.finca_2 = Finca.objects.create(
            nombre="Finca Sur Extra",
            productor_id=cls.productor_id,
            municipio=cls.mun_toledo,
            activo=True,
        )

        # Cosecha en octubre (con saldo sin repartir de 100 kg)
        cls.cosecha_oct = Cosecha.objects.create(
            finca=cls.finca_1,
            variedad=cls.var_castillo,
            fecha_cosecha=date(2026, 10, 10),
            cantidad_total=Decimal("500.00"),
            cantidad_disponible=Decimal("100.00"),
            activo=True,
        )
        cls.lote_oct = Lote.objects.create(
            cosecha=cls.cosecha_oct,
            codigo="LOT-EXT-OCT",
            cantidad=Decimal("400.00"),
            publicado_en_catalogo=True,
            estado_comercial=Lote.EstadoComercial.DISPONIBLE,
        )

        # Cosecha en noviembre en finca_2 (reservado, no publicado)
        cls.cosecha_nov = Cosecha.objects.create(
            finca=cls.finca_2,
            variedad=cls.var_castillo,
            fecha_cosecha=date(2026, 11, 20),
            cantidad_total=Decimal("300.00"),
            cantidad_disponible=Decimal("0.00"),
            activo=True,
        )
        cls.lote_nov = Lote.objects.create(
            cosecha=cls.cosecha_nov,
            codigo="LOT-EXT-NOV",
            cantidad=Decimal("300.00"),
            publicado_en_catalogo=False,
            estado_comercial=Lote.EstadoComercial.RESERVADO,
        )

        # Usuario espejo Django para autenticación JWT
        cls.django_user = User.objects.create_user(
            username="extra_dash_user",
            email="extra_dash@cafepergamo.com",
            password="unused-password-123",
        )

    def setUp(self):
        self.client = Client()

    def test_filtros_combinados_finca_estado_y_rango_fechas(self):
        """Valida la combinación simultánea de finca_id, estado_comercial y fechas."""
        data_nov = obtener_metricas_dashboard(
            usuario=self.productor_id,
            rol_override="PRODUCTOR",
            filtros={
                "finca_id": self.finca_2.pk,
                "estado_comercial": "RESERVADO",
                "fecha_inicio": "2026-11-01",
                "fecha_fin": "2026-11-30",
            },
        )
        self.assertEqual(data_nov["resumen_general"]["total_lotes"], 1)
        self.assertEqual(data_nov["resumen_general"]["total_cosechas"], 1)
        self.assertEqual(data_nov["indicadores_comercializacion"]["volumen_total_producido_kg"], 300.0)
        self.assertEqual(data_nov["indicadores_comercializacion"]["volumen_disponible_catalogo_kg"], 0.0)

        data_vacia = obtener_metricas_dashboard(
            usuario=self.productor_id,
            rol_override="PRODUCTOR",
            filtros={
                "finca_id": self.finca_1.pk,
                "estado_comercial": "RESERVADO",
            },
        )
        self.assertEqual(data_vacia["resumen_general"]["total_lotes"], 0)

    def test_api_dashboard_con_jwt_y_rechazo_operario_403(self):
        """Verifica autenticación Bearer JWT en la API y rechazo 403 para OPERARIO_CAMPO."""
        token = AccessToken.for_user(self.django_user)
        token["rol"] = "ASOCIACION"
        resp_ok = self.client.get(
            self.url_dashboard_api,
            HTTP_AUTHORIZATION=f"Bearer {str(token)}",
        )
        self.assertEqual(resp_ok.status_code, 200)
        self.assertTrue(resp_ok.data["es_asociacion_o_admin"])

        token_operario = AccessToken.for_user(self.django_user)
        token_operario["rol"] = "OPERARIO_CAMPO"
        resp_403 = self.client.get(
            self.url_dashboard_api,
            HTTP_AUTHORIZATION=f"Bearer {str(token_operario)}",
        )
        self.assertEqual(resp_403.status_code, 403)

    def test_resumen_panel_productor_indicadores_gps_publicados_e_interesados(self):
        """Valida fincas con/sin GPS, lotes publicados, kg sin lotear e interesados nuevos."""
        ManifestacionInteres.objects.create(
            lote=self.lote_oct,
            comprador_id=self.comprador_id,
            comprador_correo="interesado@cafe.com",
            cantidad_kg=Decimal("50.00"),
            mensaje="Interesado en el lote de octubre.",
            vista_por_productor=False,
        )

        panel = resumen_panel_productor(self.productor_id)
        self.assertEqual(panel["total_fincas"], 2)
        self.assertEqual(panel["fincas_con_gps"], 1)
        self.assertEqual(panel["fincas_sin_gps"], 1)
        self.assertEqual(panel["lotes_publicados"], 1)
        self.assertEqual(panel["interesados_nuevos"], 1)
        self.assertEqual(panel["kg_sin_lotes"], 100.0)

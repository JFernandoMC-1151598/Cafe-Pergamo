"""Pruebas unitarias de Cosechas, Lotes, Calidad y Estado Comercial."""

import uuid

from decimal import Decimal
from unittest.mock import (
    MagicMock,
    patch,
)
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import (
    Client,
    TestCase,
)
from django.urls import reverse
from rest_framework_simplejwt.tokens import AccessToken
from fincas.forms import (
    CaracteristicasCalidadForm,
    CosechaRegistroForm,
)
from fincas.models import (
    CaracteristicasCalidad,
    Cosecha,
    Finca,
    HistorialEstadoLote,
    Lote,
    Municipio,
)
from fincas.services import (
    crear_caracteristicas_calidad,
    crear_cosecha,
    crear_lote,
    editar_caracteristicas_calidad,
    generar_codigo_lote,
    transicionar_estado_comercial,
)
from catalogos.models import (
    EstadoLote,
    ProcesoBeneficio,
    VariedadCafe,
)
from .base import (
    _RbacWebTestMixin,
    _lotes_publicados,
    _iniciar_sesion_productor,
    _jwt_bearer_headers,
)


class CrearLoteServicioTests(TestCase):
    """
    Pruebas del servicio `crear_lote` (HU13-ST2 / SCRUM-142), que aplica
    las tres reglas de negocio pedidas por Jira: código único
    alfanumérico, cantidad del lote no mayor al saldo disponible de la
    cosecha, y descuento transaccional automático de ese saldo.

    También satisface, a nivel de servicio, SCRUM-147 / HU013-ST6
    ("Cubrir con pruebas la creación de lotes, validando el código
    único, la restricción de cantidad y el flujo exitoso de registro"):
    cada una de esas tres cosas tiene su propio test en esta clase.
    """

    def setUp(self):
        self.municipio = Municipio.objects.create(codigo="TEST_LOTE_SERV_MUN", nombre="Salazar (prueba)")
        self.finca = Finca.objects.create(
            nombre="Finca El Progreso",
            productor_id=uuid.uuid4(),
            municipio=self.municipio,
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            fecha_cosecha="2026-04-10",
            cantidad_total=Decimal("1000.00"),
        )

    def test_crea_lote_con_codigo_explicito_y_descuenta_saldo(self):
        """SCRUM-146 / HU013-ST5: el saldo de la cosecha refleja la cantidad usada por el lote."""
        lote = crear_lote(cosecha_id=self.cosecha.pk, cantidad=Decimal("300.00"), codigo="L0001")
        self.assertEqual(lote.codigo, "L0001")
        self.assertEqual(lote.cantidad, Decimal("300.00"))

        self.cosecha.refresh_from_db()
        self.assertEqual(self.cosecha.cantidad_disponible, Decimal("700.00"))

    def test_genera_codigo_automaticamente_si_no_se_proporciona(self):
        lote = crear_lote(cosecha_id=self.cosecha.pk, cantidad=Decimal("50.00"))
        self.assertTrue(lote.codigo.isalnum())
        self.assertTrue(lote.codigo.startswith(f"LOTE{self.cosecha.pk}"))

    def test_generar_codigo_lote_coincide_con_el_que_usa_crear_lote(self):
        """`generar_codigo_lote` es la misma función que `crear_lote` usa internamente."""
        codigo_esperado = generar_codigo_lote(self.cosecha)
        lote = crear_lote(cosecha_id=self.cosecha.pk, cantidad=Decimal("50.00"))
        self.assertEqual(lote.codigo, codigo_esperado)

    def test_rechaza_codigo_no_alfanumerico(self):
        with self.assertRaises(ValidationError) as ctx:
            crear_lote(cosecha_id=self.cosecha.pk, cantidad=Decimal("10.00"), codigo="L-0001!!")
        self.assertIn("codigo", ctx.exception.message_dict)

    def test_rechaza_codigo_duplicado(self):
        """
        HU013-ST3 / SCRUM-143: validación de unicidad a nivel de
        APLICACIÓN -- `crear_lote` rechaza el duplicado (incluso con
        distinto uso de mayúsculas/minúsculas) antes de intentar
        persistirlo, con un ValidationError claro en vez de dejar que
        la base de datos reviente con un IntegrityError genérico.
        """
        crear_lote(cosecha_id=self.cosecha.pk, cantidad=Decimal("10.00"), codigo="UNICO123")
        with self.assertRaises(ValidationError) as ctx:
            crear_lote(cosecha_id=self.cosecha.pk, cantidad=Decimal("10.00"), codigo="unico123")
        self.assertIn("codigo", ctx.exception.message_dict)

    def test_codigo_unico_tambien_se_exige_a_nivel_de_persistencia(self):
        """
        HU013-ST3 / SCRUM-143: validación de unicidad a nivel de
        PERSISTENCIA -- el campo `Lote.codigo` tiene `unique=True` en el
        modelo (y en la migración 0005), así que aunque algún código
        futuro cree un `Lote` directamente por fuera de `crear_lote()`
        (saltándose la validación de aplicación), la base de datos
        sigue rechazando el duplicado exacto.
        """
        Lote.objects.create(codigo="DBUNICO001", cosecha=self.cosecha, cantidad=Decimal("5.00"))
        with self.assertRaises(IntegrityError):
            Lote.objects.create(codigo="DBUNICO001", cosecha=self.cosecha, cantidad=Decimal("5.00"))

    def test_rechaza_cantidad_que_supera_el_saldo_disponible(self):
        """
        SCRUM-145 / HU013-ST4: "Verificar que la cantidad ingresada para el
        lote no supere la cantidad disponible en la cosecha asociada y
        mostrar un error cuando no cumpla la regla."
        """
        with self.assertRaises(ValidationError) as ctx:
            crear_lote(cosecha_id=self.cosecha.pk, cantidad=Decimal("1500.00"))
        self.assertIn("cantidad", ctx.exception.message_dict)

        self.cosecha.refresh_from_db()
        self.assertEqual(self.cosecha.cantidad_disponible, Decimal("1000.00"))

    def test_rechaza_cantidad_cero_o_negativa(self):
        with self.assertRaises(ValidationError):
            crear_lote(cosecha_id=self.cosecha.pk, cantidad=Decimal("0.00"))
        with self.assertRaises(ValidationError):
            crear_lote(cosecha_id=self.cosecha.pk, cantidad=Decimal("-5.00"))

    def test_rechaza_cantidad_no_numerica(self):
        with self.assertRaises(ValidationError) as ctx:
            crear_lote(cosecha_id=self.cosecha.pk, cantidad="no-es-un-numero")
        self.assertIn("cantidad", ctx.exception.message_dict)

    def test_rechaza_cosecha_inexistente(self):
        with self.assertRaises(ValidationError) as ctx:
            crear_lote(cosecha_id=999999, cantidad=Decimal("10.00"))
        self.assertIn("cosecha", ctx.exception.message_dict)

    def test_rechaza_cosecha_inactiva(self):
        self.cosecha.activo = False
        self.cosecha.save(update_fields=["activo"])
        with self.assertRaises(ValidationError) as ctx:
            crear_lote(cosecha_id=self.cosecha.pk, cantidad=Decimal("10.00"))
        self.assertIn("cosecha", ctx.exception.message_dict)

    def test_descuento_es_acumulativo_y_automatico_en_varios_lotes_sucesivos(self):
        """
        SCRUM-146 / HU013-ST5: "Descontar o reflejar la cantidad utilizada
        en la cosecha al crear un lote para mantener la trazabilidad y
        disponibilidad correcta." El descuento se aplica en cada creación,
        así que varios lotes sucesivos contra la misma cosecha siguen
        respetando el saldo restante, nunca el total original.
        """
        crear_lote(cosecha_id=self.cosecha.pk, cantidad=Decimal("400.00"))
        self.cosecha.refresh_from_db()
        self.assertEqual(self.cosecha.cantidad_disponible, Decimal("600.00"))

        crear_lote(cosecha_id=self.cosecha.pk, cantidad=Decimal("600.00"))
        self.cosecha.refresh_from_db()
        self.assertEqual(self.cosecha.cantidad_disponible, Decimal("0.00"))

        # Ya no queda saldo: un tercer lote, aunque sea mínimo, debe rechazarse.
        with self.assertRaises(ValidationError):
            crear_lote(cosecha_id=self.cosecha.pk, cantidad=Decimal("0.01"))


class ApiCrearLoteViewTests(TestCase):
    """
    Pruebas del endpoint `POST /fincas/api/lotes/` (HU13-ST2 / SCRUM-142):
    identificación del productor, aislamiento entre cuentas (una cosecha
    de otro productor nunca es visible) y traducción de las reglas de
    negocio de `crear_lote` a códigos de estado HTTP.

    También satisface, a nivel de API, SCRUM-147 / HU013-ST6: código
    único, restricción de cantidad y flujo exitoso de registro, cada uno
    con su propio test en esta clase.
    """

    def setUp(self):
        self.client = Client()
        self.url_api = reverse("api_lote_crear")
        self.municipio = Municipio.objects.create(codigo="TEST_LOTE_API_MUN", nombre="Herrán (prueba)")

    def _crear_finca_y_cosecha(self, productor_id, cantidad_total="200.00"):
        finca = Finca.objects.create(
            nombre="Finca API Lotes",
            productor_id=productor_id,
            municipio=self.municipio,
        )
        cosecha = Cosecha.objects.create(
            finca=finca,
            fecha_cosecha="2026-05-01",
            cantidad_total=Decimal(cantidad_total),
        )
        return finca, cosecha

    def test_sin_autenticacion_responde_401(self):
        response = self.client.post(
            self.url_api, {"cosecha": 1, "cantidad": "10.00"}, content_type="application/json"
        )
        self.assertEqual(response.status_code, 401)

    @patch("fincas.views.Usuario")
    def test_falta_cosecha_responde_400(self, mock_usuario_model):
        mock_usuario_model.objects.filter.return_value.first.return_value = MagicMock(id=uuid.uuid4())
        response = self.client.post(
            self.url_api, {"cantidad": "10.00"}, content_type="application/json", **_jwt_bearer_headers()
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("cosecha", response.json())

    @patch("fincas.views.Usuario")
    def test_cosecha_inexistente_responde_404(self, mock_usuario_model):
        mock_usuario_model.objects.filter.return_value.first.return_value = MagicMock(id=uuid.uuid4())
        response = self.client.post(
            self.url_api,
            {"cosecha": 999999, "cantidad": "10.00"},
            content_type="application/json",
            **_jwt_bearer_headers(),
        )
        self.assertEqual(response.status_code, 404)

    @patch("fincas.views.Usuario")
    def test_cosecha_de_otro_productor_responde_403(self, mock_usuario_model):
        """
        Aislamiento entre cuentas: un productor no puede crear lotes a
        partir de la cosecha de otro productor, aunque conozca su id.
        """
        productor_autenticado = uuid.uuid4()
        mock_usuario_model.objects.filter.return_value.first.return_value = MagicMock(id=productor_autenticado)

        _, cosecha_de_otro = self._crear_finca_y_cosecha(productor_id=uuid.uuid4())

        response = self.client.post(
            self.url_api,
            {"cosecha": cosecha_de_otro.pk, "cantidad": "10.00"},
            content_type="application/json",
            **_jwt_bearer_headers(),
        )
        self.assertEqual(response.status_code, 403)

    @patch("fincas.views.Usuario")
    def test_cantidad_supera_saldo_responde_400(self, mock_usuario_model):
        """SCRUM-145 / HU013-ST4, a nivel de API: error 400 (no 500) con el detalle del campo "cantidad"."""
        productor_autenticado = uuid.uuid4()
        mock_usuario_model.objects.filter.return_value.first.return_value = MagicMock(id=productor_autenticado)

        _, cosecha = self._crear_finca_y_cosecha(productor_id=productor_autenticado, cantidad_total="50.00")

        response = self.client.post(
            self.url_api,
            {"cosecha": cosecha.pk, "cantidad": "999.00"},
            content_type="application/json",
            **_jwt_bearer_headers(),
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("cantidad", response.json())

    @patch("fincas.views.Usuario")
    def test_creacion_exitosa_responde_201_y_descuenta_saldo(self, mock_usuario_model):
        """SCRUM-146 / HU013-ST5, a nivel de API: la respuesta y la BD reflejan el saldo ya descontado."""
        productor_autenticado = uuid.uuid4()
        mock_usuario_model.objects.filter.return_value.first.return_value = MagicMock(id=productor_autenticado)

        finca, cosecha = self._crear_finca_y_cosecha(productor_id=productor_autenticado, cantidad_total="300.00")

        response = self.client.post(
            self.url_api,
            {"cosecha": cosecha.pk, "cantidad": "120.00", "codigo": "APILOTE01"},
            content_type="application/json",
            **_jwt_bearer_headers(),
        )
        self.assertEqual(response.status_code, 201)
        cuerpo = response.json()
        self.assertEqual(cuerpo["codigo"], "APILOTE01")
        self.assertEqual(cuerpo["cantidad"], "120.00")
        self.assertEqual(cuerpo["finca"], finca.nombre)
        self.assertEqual(cuerpo["cantidad_disponible_cosecha"], "180.00")

        cosecha.refresh_from_db()
        self.assertEqual(cosecha.cantidad_disponible, Decimal("180.00"))


class CaracteristicasCalidadApiTests(TestCase):
    """Pruebas CRUD de HU15-ST1 y validaciones de HU15-ST4."""

    def setUp(self):
        municipio = Municipio.objects.create(codigo="TEST_CALIDAD_MUN", nombre="Mutiscua (prueba)")
        finca = Finca.objects.create(
            nombre="Finca Calidad",
            productor_id=uuid.uuid4(),
            municipio=municipio,
        )
        cosecha = Cosecha.objects.create(
            finca=finca,
            fecha_cosecha="2026-05-01",
            cantidad_total=Decimal("100.00"),
        )
        self.lote = Lote.objects.create(
            codigo="CALIDAD01",
            cosecha=cosecha,
            cantidad=Decimal("50.00"),
        )
        self.url = reverse("api_lote_calidad", kwargs={"lote_id": self.lote.pk})
        self.client = Client()

    def _quality_headers(self, role_code="CATADOR"):
        user = User.objects.create_user(username=f"calidad_{uuid.uuid4().hex[:8]}")
        token = AccessToken.for_user(user)
        token["role_code"] = role_code
        token["email"] = f"{user.username}@test.local"
        return {"HTTP_AUTHORIZATION": f"Bearer {token}"}

    def test_crea_consulta_y_actualiza_caracteristicas(self):
        datos = {
            "humedad": "11.50",
            "merma": "2.00",
            "puntaje_taza": "84.50",
            "perfil_sensorial": "Chocolate y caramelo",
            "observaciones": "Muestra de laboratorio",
        }
        respuesta = self.client.post(
            self.url,
            datos,
            content_type="application/json",
            **self._quality_headers(),
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        self.assertIn("lote_id", respuesta.json(), respuesta.content)
        self.assertEqual(respuesta.json()["lote_id"], self.lote.pk)
        self.assertEqual(respuesta.json()["puntaje_taza"], "84.50")

        consulta = self.client.get(self.url, **self._quality_headers("PRODUCTOR"))
        self.assertEqual(consulta.status_code, 200)
        self.assertEqual(consulta.json()["lote_codigo"], "CALIDAD01")

        actualizacion = self.client.patch(
            self.url,
            {"puntaje_taza": "86.00"},
            content_type="application/json",
            **self._quality_headers(),
        )
        self.assertEqual(actualizacion.status_code, 200)
        self.assertEqual(actualizacion.json()["puntaje_taza"], "86.00")
        self.assertEqual(CaracteristicasCalidad.objects.get(lote=self.lote).humedad, Decimal("11.50"))

    def test_no_permite_dos_registros_para_el_mismo_lote(self):
        crear_caracteristicas_calidad(lote_o_id=self.lote, humedad=Decimal("10.00"))
        respuesta = self.client.post(
            self.url,
            {"humedad": "12.00"},
            content_type="application/json",
            **self._quality_headers(),
        )
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("lote", respuesta.json())

    def test_rechaza_puntaje_fuera_de_rango(self):
        respuesta = self.client.post(
            self.url,
            {"puntaje_taza": "101.00"},
            content_type="application/json",
            **self._quality_headers(),
        )
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("puntaje_taza", respuesta.json())

    def test_rechaza_porcentajes_fisicos_fuera_de_rango(self):
        for campo, valor in (("humedad", "100.01"), ("merma", "-0.01")):
            respuesta = self.client.post(
                self.url,
                {campo: valor},
                content_type="application/json",
                **self._quality_headers(),
            )
            self.assertEqual(respuesta.status_code, 400)
            self.assertIn(campo, respuesta.json())

    def test_rechaza_formato_decimal_invalido(self):
        respuesta = self.client.post(
            self.url,
            {"humedad": "once coma cinco"},
            content_type="application/json",
            **self._quality_headers(),
        )
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("humedad", respuesta.json())

    def test_acepta_limites_validos_y_normaliza_textos(self):
        respuesta = self.client.post(
            self.url,
            {
                "humedad": "0.00",
                "merma": "100.00",
                "puntaje_taza": "100.00",
                "perfil_sensorial": "  Chocolate  ",
                "observaciones": "  Muestra válida  ",
            },
            content_type="application/json",
            **self._quality_headers(),
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.content)
        self.assertEqual(respuesta.json()["perfil_sensorial"], "Chocolate")
        self.assertEqual(respuesta.json()["observaciones"], "Muestra válida")

    def test_productor_dueno_puede_modificar_con_sesion(self):
        productor_id = self.lote.cosecha.finca.productor_id
        _iniciar_sesion_productor(self.client, productor_id)
        respuesta = self.client.post(
            self.url,
            {"humedad": "12.00"},
            content_type="application/json",
            **self._quality_headers("PRODUCTOR"),
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.content)

    def test_administrador_puede_modificar_calidad(self):
        respuesta = self.client.post(
            self.url,
            {"humedad": "12.00"},
            content_type="application/json",
            **self._quality_headers("ADMINISTRADOR"),
        )
        self.assertEqual(respuesta.status_code, 201, respuesta.content)

    def test_productor_ajeno_y_otro_rol_no_pueden_modificar(self):
        _iniciar_sesion_productor(self.client, uuid.uuid4())
        for role_code in ("PRODUCTOR", "COMPRADOR"):
            respuesta = self.client.post(
                self.url,
                {"humedad": "12.00"},
                content_type="application/json",
                **self._quality_headers(role_code),
            )
            self.assertEqual(respuesta.status_code, 403)

    def test_formulario_web_guarda_calidad_del_lote(self):
        productor_id = self.lote.cosecha.finca.productor_id
        _iniciar_sesion_productor(self.client, productor_id)
        session = self.client.session
        session["rol"] = "PRODUCTOR"
        session.save()

        respuesta = self.client.post(
            reverse("lote_calidad", kwargs={"pk": self.lote.pk}),
            {
                "humedad": "12.25",
                "merma": "1.50",
                "puntaje_taza": "85.00",
                "perfil_sensorial": "  Chocolate  ",
                "observaciones": "  Registro web  ",
            },
        )
        self.assertEqual(respuesta.status_code, 302)
        calidad = CaracteristicasCalidad.objects.get(lote=self.lote)
        self.assertEqual(calidad.humedad, Decimal("12.25"))
        self.assertEqual(calidad.perfil_sensorial, "Chocolate")

    def test_formulario_web_rechaza_usuario_sin_permiso(self):
        _iniciar_sesion_productor(self.client, uuid.uuid4())
        session = self.client.session
        session["rol"] = "COMPRADOR"
        session.save()
        respuesta = self.client.get(reverse("lote_calidad", kwargs={"pk": self.lote.pk}))
        self.assertEqual(respuesta.status_code, 403)

    def test_formulario_expone_campos_de_calidad(self):
        form = CaracteristicasCalidadForm()
        for campo in ("humedad", "merma", "puntaje_taza", "perfil_sensorial", "observaciones"):
            self.assertIn(campo, form.fields)

    def test_servicio_actualiza_y_puede_limpiar_un_campo_de_texto(self):
        registro = crear_caracteristicas_calidad(
            lote_o_id=self.lote,
            humedad=Decimal("10.00"),
            observaciones="Inicial",
        )
        editar_caracteristicas_calidad(registro, observaciones="")
        registro.refresh_from_db()
        self.assertEqual(registro.observaciones, "")


class HU16EstadoComercialModelTests(TestCase):
    """Pruebas del modelo y catálogo de estados comerciales de HU16-ST1."""

    def setUp(self):
        municipio = Municipio.objects.create(
            codigo="HU16_ST1_MUN",
            nombre="Mutiscua (HU16-ST1)",
        )
        finca = Finca.objects.create(
            nombre="Finca HU16-ST1",
            productor_id=uuid.uuid4(),
            municipio=municipio,
        )
        cosecha = Cosecha.objects.create(
            finca=finca,
            fecha_cosecha="2026-11-01",
            cantidad_total=Decimal("100.00"),
        )
        self.lote = Lote.objects.create(
            codigo="HU16ST1-001",
            cosecha=cosecha,
            cantidad=Decimal("25.00"),
        )

    def test_estado_comercial_inicia_disponible(self):
        self.assertEqual(
            self.lote.estado_comercial,
            Lote.EstadoComercial.DISPONIBLE,
        )
        self.assertEqual(
            self.lote.get_estado_comercial_display(),
            "Disponible",
        )

    def test_estado_comercial_expone_los_cinco_estados_validos(self):
        self.assertEqual(
            set(Lote.EstadoComercial.values),
            {"DISPONIBLE", "RESERVADO", "NEGOCIADO", "VENDIDO", "CERRADO"},
        )

    def test_estado_comercial_rechaza_valores_no_definidos(self):
        self.lote.estado_comercial = "INEXISTENTE"
        with self.assertRaises(ValidationError):
            self.lote.full_clean()


class HU16TransicionesEstadoComercialTests(TestCase):
    """Pruebas de las reglas de transición comercial de HU16-ST4."""

    def setUp(self):
        municipio = Municipio.objects.create(
            codigo="HU16_ST4_MUN",
            nombre="Mutiscua (HU16-ST4)",
        )
        finca = Finca.objects.create(
            nombre="Finca HU16-ST4",
            productor_id=uuid.uuid4(),
            municipio=municipio,
        )
        cosecha = Cosecha.objects.create(
            finca=finca,
            fecha_cosecha="2026-11-01",
            cantidad_total=Decimal("100.00"),
        )
        self.lote = Lote.objects.create(
            codigo="HU16ST4-001",
            cosecha=cosecha,
            cantidad=Decimal("25.00"),
        )

    def test_permite_avanzar_por_el_flujo_comercial(self):
        for estado in (
            Lote.EstadoComercial.RESERVADO,
            Lote.EstadoComercial.NEGOCIADO,
            Lote.EstadoComercial.VENDIDO,
            Lote.EstadoComercial.CERRADO,
        ):
            lote = transicionar_estado_comercial(self.lote, estado)
            self.assertEqual(lote.estado_comercial, estado)

    def test_permite_cancelar_reserva_o_negociacion(self):
        transicionar_estado_comercial(
            self.lote,
            Lote.EstadoComercial.RESERVADO,
        )
        transicionar_estado_comercial(
            self.lote,
            Lote.EstadoComercial.DISPONIBLE,
        )
        transicionar_estado_comercial(
            self.lote,
            Lote.EstadoComercial.RESERVADO,
        )
        transicionar_estado_comercial(
            self.lote,
            Lote.EstadoComercial.NEGOCIADO,
        )
        transicionar_estado_comercial(
            self.lote,
            Lote.EstadoComercial.RESERVADO,
        )
        self.lote.refresh_from_db()
        self.assertEqual(
            self.lote.estado_comercial,
            Lote.EstadoComercial.RESERVADO,
        )

    def test_rechaza_salto_de_estado_y_reapertura_de_lote_cerrado(self):
        with self.assertRaises(ValidationError):
            transicionar_estado_comercial(
                self.lote,
                Lote.EstadoComercial.VENDIDO,
            )

        self.lote.estado_comercial = Lote.EstadoComercial.CERRADO
        self.lote.save(update_fields=["estado_comercial"])
        with self.assertRaises(ValidationError):
            transicionar_estado_comercial(
                self.lote,
                Lote.EstadoComercial.DISPONIBLE,
            )

    def test_rechaza_estado_comercial_invalido(self):
        with self.assertRaises(ValidationError):
            transicionar_estado_comercial(self.lote, "INEXISTENTE")


class HU16HistorialEstadoComercialTests(TestCase):
    """Pruebas del historial de cambios de estado comercial de HU16-ST3."""

    def setUp(self):
        municipio = Municipio.objects.create(
            codigo="HU16_ST3_MUN",
            nombre="Mutiscua (HU16-ST3)",
        )
        finca = Finca.objects.create(
            nombre="Finca HU16-ST3",
            productor_id=uuid.uuid4(),
            municipio=municipio,
        )
        cosecha = Cosecha.objects.create(
            finca=finca,
            fecha_cosecha="2026-11-01",
            cantidad_total=Decimal("100.00"),
        )
        self.lote = Lote.objects.create(
            codigo="HU16ST3-001",
            cosecha=cosecha,
            cantidad=Decimal("25.00"),
        )

    def test_transicion_crea_historial_con_estado_fecha_y_usuario(self):
        lote = transicionar_estado_comercial(
            self.lote,
            Lote.EstadoComercial.RESERVADO,
            usuario_id="usuario-hu16",
            usuario_correo="productor@example.com",
            motivo="Reserva confirmada por el comprador",
        )

        historial = HistorialEstadoLote.objects.get(lote=lote)
        self.assertEqual(historial.estado_anterior, "DISPONIBLE")
        self.assertEqual(historial.estado_nuevo, "RESERVADO")
        self.assertEqual(historial.usuario_responsable_id, "usuario-hu16")
        self.assertEqual(
            historial.usuario_responsable_correo,
            "productor@example.com",
        )
        self.assertEqual(
            historial.motivo,
            "Reserva confirmada por el comprador",
        )
        self.assertIsNotNone(historial.creado_en)

    def test_cada_transicion_genera_un_registro_en_orden_inverso(self):
        transicionar_estado_comercial(
            self.lote,
            Lote.EstadoComercial.RESERVADO,
        )
        transicionar_estado_comercial(
            self.lote,
            Lote.EstadoComercial.NEGOCIADO,
        )

        historial = list(
            HistorialEstadoLote.objects.filter(lote=self.lote)
        )
        self.assertEqual(len(historial), 2)
        self.assertEqual(
            [(registro.estado_anterior, registro.estado_nuevo) for registro in historial],
            [("RESERVADO", "NEGOCIADO"), ("DISPONIBLE", "RESERVADO")],
        )

    def test_no_crea_historial_si_no_hay_cambio_real(self):
        transicionar_estado_comercial(
            self.lote,
            Lote.EstadoComercial.DISPONIBLE,
        )
        self.assertFalse(
            HistorialEstadoLote.objects.filter(lote=self.lote).exists()
        )


@_lotes_publicados
class HU16EstadoComercialApiTests(TestCase):
    """Pruebas del endpoint de consulta de estado comercial de HU16-ST5."""

    def setUp(self):
        self.productor_id = uuid.uuid4()
        municipio = Municipio.objects.create(
            codigo="HU16_ST5_MUN",
            nombre="Mutiscua (HU16-ST5)",
        )
        finca = Finca.objects.create(
            nombre="Finca HU16-ST5",
            productor_id=self.productor_id,
            municipio=municipio,
        )
        cosecha = Cosecha.objects.create(
            finca=finca,
            fecha_cosecha="2026-11-01",
            cantidad_total=Decimal("100.00"),
        )
        self.lote = Lote.objects.create(
            codigo="HU16ST5-001",
            cosecha=cosecha,
            cantidad=Decimal("25.00"),
        )
        self.url = reverse("api_lote_detalle", kwargs={"pk": self.lote.pk})

    def test_get_retorna_estado_comercial_y_fecha_de_actualizacion(self):
        respuesta = self.client.get(self.url)

        self.assertEqual(respuesta.status_code, 200)
        data = respuesta.json()
        self.assertEqual(data["estado_comercial"], "DISPONIBLE")
        self.assertIsNotNone(data["estado_comercial_actualizado_en"])
        self.assertIsNone(data["ultimo_cambio_estado"])

    def test_get_retorna_ultimo_cambio_y_su_responsable(self):
        transicionar_estado_comercial(
            self.lote,
            Lote.EstadoComercial.RESERVADO,
            usuario_id="usuario-api",
            usuario_correo="comprador@example.com",
            motivo="Reserva registrada",
        )

        # Quién hizo el cambio solo lo ve el productor dueño del lote.
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        respuesta = self.client.get(self.url)

        self.assertEqual(respuesta.status_code, 200)
        data = respuesta.json()
        self.assertEqual(data["estado_comercial"], "RESERVADO")
        self.assertEqual(
            data["ultimo_cambio_estado"]["estado_anterior"],
            "DISPONIBLE",
        )
        self.assertEqual(
            data["ultimo_cambio_estado"]["estado_nuevo"],
            "RESERVADO",
        )
        self.assertEqual(
            data["ultimo_cambio_estado"]["usuario_responsable_id"],
            "usuario-api",
        )
        self.assertEqual(
            data["ultimo_cambio_estado"]["usuario_responsable_correo"],
            "comprador@example.com",
        )

    def test_get_lote_inexistente_retorna_404(self):
        respuesta = self.client.get(
            reverse("api_lote_detalle", kwargs={"pk": 999999})
        )
        self.assertEqual(respuesta.status_code, 404)


class HU16PruebasIntegradasEstadoComercialTests(TestCase):
    """Pruebas integradas de transiciones, historial y consulta de HU16-ST6."""

    def setUp(self):
        self.productor_id = uuid.uuid4()
        municipio = Municipio.objects.create(
            codigo="HU16_ST6_MUN",
            nombre="Mutiscua (HU16-ST6)",
        )
        finca = Finca.objects.create(
            nombre="Finca HU16-ST6",
            productor_id=self.productor_id,
            municipio=municipio,
        )
        cosecha = Cosecha.objects.create(
            finca=finca,
            fecha_cosecha="2026-11-01",
            cantidad_total=Decimal("100.00"),
        )
        self.lote = Lote.objects.create(
            codigo="HU16ST6-001",
            cosecha=cosecha,
            cantidad=Decimal("25.00"),
        )
        self.url = reverse("api_lote_detalle", kwargs={"pk": self.lote.pk})

    def test_transicion_legal_actualiza_estado_y_guarda_historial(self):
        transicionar_estado_comercial(
            self.lote,
            Lote.EstadoComercial.RESERVADO,
            usuario_id="usuario-st6",
            motivo="Reserva confirmada",
        )

        self.lote.refresh_from_db()
        historial = HistorialEstadoLote.objects.get(lote=self.lote)
        self.assertEqual(self.lote.estado_comercial, "RESERVADO")
        self.assertEqual(historial.estado_anterior, "DISPONIBLE")
        self.assertEqual(historial.estado_nuevo, "RESERVADO")
        self.assertEqual(historial.usuario_responsable_id, "usuario-st6")

    def test_transicion_ilegal_rechaza_el_cambio_y_conserva_el_estado(self):
        with self.assertRaises(ValidationError):
            transicionar_estado_comercial(
                self.lote,
                Lote.EstadoComercial.VENDIDO,
            )

        self.lote.refresh_from_db()
        self.assertEqual(self.lote.estado_comercial, "DISPONIBLE")
        self.assertFalse(
            HistorialEstadoLote.objects.filter(lote=self.lote).exists()
        )

    def test_api_consulta_estado_actual_y_ultimo_cambio(self):
        transicionar_estado_comercial(
            self.lote,
            Lote.EstadoComercial.RESERVADO,
            usuario_id="usuario-api-st6",
        )

        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        respuesta = self.client.get(self.url)

        self.assertEqual(respuesta.status_code, 200)
        data = respuesta.json()
        self.assertEqual(data["estado_comercial"], "RESERVADO")
        self.assertEqual(
            data["ultimo_cambio_estado"]["estado_nuevo"],
            "RESERVADO",
        )
        self.assertEqual(
            data["ultimo_cambio_estado"]["usuario_responsable_id"],
            "usuario-api-st6",
        )


class RegistrarCosechaViewTests(_RbacWebTestMixin, TestCase):
    """Pruebas de la vista web `registrar_cosecha_view`."""

    def setUp(self):
        self.client = Client()
        self._parchear_rbac_web()
        self.url = reverse("cosecha_registro")
        self.municipio = Municipio.objects.create(codigo="TEST_COSECHA_VW_MUN", nombre="Toledo (prueba)")

    def test_redirige_a_login_si_no_hay_sesion(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_redirige_a_mis_fincas_si_el_productor_no_tiene_fincas(self):
        _iniciar_sesion_productor(self.client)
        response = self.client.get(self.url)
        self.assertRedirects(response, reverse("mis_fincas"))

    def test_formulario_solo_ofrece_fincas_del_productor_autenticado(self):
        productor_id = _iniciar_sesion_productor(self.client)
        finca_propia = Finca.objects.create(nombre="Finca Propia", productor_id=productor_id, municipio=self.municipio)
        Finca.objects.create(nombre="Finca Ajena", productor_id=uuid.uuid4(), municipio=self.municipio)

        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        fincas_en_form = list(response.context["form"].fields["finca"].queryset)
        self.assertEqual(fincas_en_form, [finca_propia])

    def test_post_crea_cosecha_exitosamente_para_finca_propia(self):
        productor_id = _iniciar_sesion_productor(self.client)
        finca = Finca.objects.create(nombre="Finca Cosechera", productor_id=productor_id, municipio=self.municipio)

        response = self.client.post(self.url, {
            "finca": finca.pk,
            "fecha_cosecha": "2026-06-01",
            "cantidad_total": "450.00",
        })
        self.assertEqual(response.status_code, 302)

        cosecha = Cosecha.objects.filter(finca=finca).first()
        self.assertIsNotNone(cosecha)
        self.assertEqual(cosecha.cantidad_total, Decimal("450.00"))
        self.assertEqual(cosecha.cantidad_disponible, Decimal("450.00"))

    def test_no_permite_registrar_cosecha_sobre_finca_ajena(self):
        """
        Aislamiento entre productores: aunque el atacante conozca el id de
        una finca de otro productor y lo mande manualmente en el POST,
        `clean_finca()` la rechaza porque el queryset ya la excluye.
        """
        productor_id = _iniciar_sesion_productor(self.client)
        Finca.objects.create(nombre="Finca Propia", productor_id=productor_id, municipio=self.municipio)
        finca_ajena = Finca.objects.create(nombre="Finca Ajena", productor_id=uuid.uuid4(), municipio=self.municipio)

        response = self.client.post(self.url, {
            "finca": finca_ajena.pk,
            "fecha_cosecha": "2026-06-01",
            "cantidad_total": "100.00",
        })
        self.assertEqual(response.status_code, 200)  # Vuelve a mostrar el formulario con el error
        self.assertFalse(Cosecha.objects.filter(finca=finca_ajena).exists())

    def test_rechaza_cantidad_total_cero_o_negativa(self):
        productor_id = _iniciar_sesion_productor(self.client)
        finca = Finca.objects.create(nombre="Finca X", productor_id=productor_id, municipio=self.municipio)

        response = self.client.post(self.url, {
            "finca": finca.pk,
            "fecha_cosecha": "2026-06-01",
            "cantidad_total": "0",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Cosecha.objects.filter(finca=finca).exists())


class RegistrarLoteViewTests(_RbacWebTestMixin, TestCase):
    """
    Pruebas de la vista web `registrar_lote_view` (SCRUM-144).

    También satisface, a nivel de formulario web, SCRUM-147 / HU013-ST6:
    código único, restricción de cantidad y flujo exitoso de registro,
    cada uno con su propio test en esta clase.
    """

    def setUp(self):
        self.client = Client()
        self._parchear_rbac_web()
        self.url = reverse("lote_registro")
        self.municipio = Municipio.objects.create(codigo="TEST_LOTE_VIEW_MUN", nombre="Herrán (prueba)")
        self.proceso = ProcesoBeneficio.objects.create(
            codigo="LAVADO", nombre="Lavado", orden=1
        )
        self.estado = EstadoLote.objects.create(
            codigo="RECIBIDO", nombre="Recibido", orden=1
        )

    def _crear_finca_y_cosecha(self, productor_id, cantidad_total="300.00"):
        finca = Finca.objects.create(nombre="Finca con Cosecha", productor_id=productor_id, municipio=self.municipio)
        cosecha = Cosecha.objects.create(
            finca=finca, fecha_cosecha="2026-06-10", cantidad_total=Decimal(cantidad_total)
        )
        return finca, cosecha

    def test_redirige_a_login_si_no_hay_sesion(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_redirige_a_registro_de_cosecha_si_no_hay_cosechas_con_saldo(self):
        productor_id = _iniciar_sesion_productor(self.client)
        Finca.objects.create(nombre="Finca Sin Cosechas", productor_id=productor_id, municipio=self.municipio)
        response = self.client.get(self.url)
        self.assertRedirects(response, reverse("cosecha_registro"))

    def test_formulario_solo_ofrece_cosechas_propias_con_saldo_disponible(self):
        productor_id = _iniciar_sesion_productor(self.client)
        _, cosecha_propia = self._crear_finca_y_cosecha(productor_id)
        _, cosecha_ajena = self._crear_finca_y_cosecha(uuid.uuid4())

        # Cosecha propia pero sin saldo disponible: tampoco debe aparecer.
        finca_sin_saldo = Finca.objects.create(nombre="Finca Sin Saldo", productor_id=productor_id, municipio=self.municipio)
        cosecha_sin_saldo = Cosecha.objects.create(
            finca=finca_sin_saldo, fecha_cosecha="2026-06-10", cantidad_total=Decimal("50.00")
        )
        cosecha_sin_saldo.cantidad_disponible = Decimal("0.00")
        cosecha_sin_saldo.save(update_fields=["cantidad_disponible"])

        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        cosechas_en_form = list(response.context["form"].fields["cosecha"].queryset)
        self.assertEqual(cosechas_en_form, [cosecha_propia])
        self.assertNotIn(cosecha_ajena, cosechas_en_form)
        self.assertNotIn(cosecha_sin_saldo, cosechas_en_form)

    def test_formulario_ya_no_pide_estado_proceso_ni_etapa(self):
        """El lote siempre nace en Recolección: esos datos se registran después, con el cambio de estado."""
        productor_id = _iniciar_sesion_productor(self.client)
        self._crear_finca_y_cosecha(productor_id)

        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        campos = response.context["form"].fields
        for ausente in ("estado_lote", "proceso_beneficio", "etapa_beneficio", "fecha_etapa"):
            self.assertNotIn(ausente, campos)
        self.assertContains(response, "siempre en")
        self.assertContains(response, "Recolección")

    def test_post_ignora_estado_y_proceso_manipulados_y_crea_en_recoleccion(self):
        productor_id = _iniciar_sesion_productor(self.client)
        _, cosecha = self._crear_finca_y_cosecha(productor_id)
        recoleccion = EstadoLote.objects.get_or_create(
            codigo="RECOLECCION", defaults={"nombre": "Recolección", "activo": True}
        )[0]
        publicado = EstadoLote.objects.create(codigo="PUBLICADO", nombre="Disponible para Venta", activo=True)

        response = self.client.post(self.url, {
            "cosecha": cosecha.pk,
            "proceso_beneficio": self.proceso.pk,
            "estado_lote": publicado.pk,
            "codigo": "MANIPULADO01",
            "cantidad": "50.00",
        })

        self.assertEqual(response.status_code, 302)
        lote = Lote.objects.get(codigo="MANIPULADO01")
        self.assertEqual(lote.estado_lote, recoleccion)
        self.assertIsNone(lote.proceso_beneficio)
        self.assertFalse(lote.publicado_en_catalogo)

    def test_post_crea_lote_exitosamente_y_descuenta_saldo(self):
        """SCRUM-146 / HU013-ST5, a nivel de formulario web: flujo exitoso de registro con saldo actualizado."""
        productor_id = _iniciar_sesion_productor(self.client)
        _, cosecha = self._crear_finca_y_cosecha(productor_id)

        response = self.client.post(self.url, {
            "cosecha": cosecha.pk,
            "proceso_beneficio": self.proceso.pk,
            "estado_lote": self.estado.pk,
            "codigo": "WEBLOTE01",
            "cantidad": "100.00",
        })
        self.assertEqual(response.status_code, 302)

        lote = Lote.objects.filter(codigo="WEBLOTE01").first()
        self.assertIsNotNone(lote)
        self.assertEqual(lote.cosecha, cosecha)
        self.assertEqual(lote.cantidad, Decimal("100.00"))

        cosecha.refresh_from_db()
        self.assertEqual(cosecha.cantidad_disponible, Decimal("200.00"))

    def test_post_sin_codigo_genera_uno_automaticamente(self):
        productor_id = _iniciar_sesion_productor(self.client)
        _, cosecha = self._crear_finca_y_cosecha(productor_id)

        response = self.client.post(self.url, {
            "cosecha": cosecha.pk,
            "proceso_beneficio": self.proceso.pk,
            "estado_lote": self.estado.pk,
            "cantidad": "50.00",
        })
        self.assertEqual(response.status_code, 302)

        lote = Lote.objects.filter(cosecha=cosecha).first()
        self.assertIsNotNone(lote)
        self.assertTrue(lote.codigo.isalnum())

    def test_cantidad_que_supera_el_saldo_se_muestra_como_error_de_formulario(self):
        """
        SCRUM-145 / HU013-ST4, a nivel de formulario web: el formulario
        reutiliza `crear_lote()`, así que un error de negocio (cantidad >
        saldo) se traduce a un error de campo visible para el usuario, no
        a una excepción sin manejar ni a un error 500.
        """
        productor_id = _iniciar_sesion_productor(self.client)
        _, cosecha = self._crear_finca_y_cosecha(productor_id, cantidad_total="50.00")

        response = self.client.post(self.url, {"cosecha": cosecha.pk, "cantidad": "999.00"})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Lote.objects.filter(cosecha=cosecha).exists())
        self.assertTrue(response.context["form"].errors)

    def test_codigo_no_alfanumerico_se_rechaza_en_el_formulario(self):
        productor_id = _iniciar_sesion_productor(self.client)
        _, cosecha = self._crear_finca_y_cosecha(productor_id)

        response = self.client.post(self.url, {
            "cosecha": cosecha.pk,
            "codigo": "no valido!!",
            "cantidad": "10.00",
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Lote.objects.filter(cosecha=cosecha).exists())
        self.assertIn("codigo", response.context["form"].errors)


class MisLotesViewTests(_RbacWebTestMixin, TestCase):
    """
    Pruebas de la vista web `mis_lotes_view`.

    Nota: esta vista no corresponde a ninguna subtarea de Jira existente --
    fue pedida directamente por el productor al revisar HU-13 en local
    ("si yo lo registré... me gustaría poder ver los lotes que tengo por
    cada finca"), distinta de HU-14 (etapas de beneficio / historial de
    beneficio), que queda para otro sprint. Aun así se prueba con el mismo
    rigor que el resto de las vistas: redirección sin sesión, aislamiento
    estricto entre productores (incluso al intentar filtrar por una finca
    ajena) y manejo correcto de un filtro inválido.
    """

    def setUp(self):
        self.client = Client()
        self._parchear_rbac_web()
        self.url = reverse("mis_lotes")
        self.municipio = Municipio.objects.create(codigo="TEST_MISLOTES_MUN", nombre="Chinácota (prueba)")

    def _crear_finca_cosecha_lote(self, productor_id, finca_nombre="Finca Propia", cantidad_total="100.00", cantidad_lote="40.00", codigo=None):
        finca = Finca.objects.create(nombre=finca_nombre, productor_id=productor_id, municipio=self.municipio)
        cosecha = Cosecha.objects.create(
            finca=finca, fecha_cosecha="2026-05-01", cantidad_total=Decimal(cantidad_total)
        )
        # crear_lote() ya genera un código automáticamente cuando no se
        # proporciona uno explícito, así que no hace falta llamar aquí a
        # generar_codigo_lote() por separado (esa función exige la instancia
        # de Cosecha como argumento -- ver fincas/services.py).
        lote = crear_lote(cosecha_id=cosecha.pk, cantidad=Decimal(cantidad_lote), codigo=codigo)
        return finca, cosecha, lote

    def test_redirige_a_login_si_no_hay_sesion(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_sin_lotes_muestra_pagina_vacia_sin_error(self):
        _iniciar_sesion_productor(self.client)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(list(response.context["lotes"]), [])

    def test_solo_muestra_los_lotes_del_productor_autenticado(self):
        productor_id = _iniciar_sesion_productor(self.client)
        _, _, lote_propio = self._crear_finca_cosecha_lote(productor_id, finca_nombre="Finca Propia")
        _, _, lote_ajeno = self._crear_finca_cosecha_lote(uuid.uuid4(), finca_nombre="Finca Ajena")

        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        lotes_mostrados = list(response.context["lotes"])
        self.assertIn(lote_propio, lotes_mostrados)
        self.assertNotIn(lote_ajeno, lotes_mostrados)

    def test_filtro_por_finca_propia_muestra_solo_sus_lotes(self):
        productor_id = _iniciar_sesion_productor(self.client)
        finca_a, _, lote_a = self._crear_finca_cosecha_lote(productor_id, finca_nombre="Finca A")
        finca_b, _, lote_b = self._crear_finca_cosecha_lote(productor_id, finca_nombre="Finca B")

        response = self.client.get(self.url, {"finca": finca_a.pk})
        self.assertEqual(response.status_code, 200)
        lotes_mostrados = list(response.context["lotes"])
        self.assertIn(lote_a, lotes_mostrados)
        self.assertNotIn(lote_b, lotes_mostrados)
        self.assertEqual(response.context["finca_seleccionada"], finca_a)

    def test_filtro_por_finca_de_otro_productor_no_devuelve_lotes_ajenos(self):
        """
        Aislamiento entre productores incluso ante manipulación del parámetro
        `?finca=<id>`: filtrar por el id de la finca de OTRO productor nunca
        debe devolver los lotes de ese productor, ni lanzar un error -- el
        queryset base ya está restringido a `productor_id`, así que el AND
        de ambos filtros simplemente no devuelve nada.
        """
        productor_id = _iniciar_sesion_productor(self.client)
        self._crear_finca_cosecha_lote(productor_id, finca_nombre="Finca Propia")
        finca_ajena, _, lote_ajeno = self._crear_finca_cosecha_lote(uuid.uuid4(), finca_nombre="Finca Ajena")

        response = self.client.get(self.url, {"finca": finca_ajena.pk})
        self.assertEqual(response.status_code, 200)
        lotes_mostrados = list(response.context["lotes"])
        self.assertNotIn(lote_ajeno, lotes_mostrados)
        self.assertEqual(lotes_mostrados, [])

    def test_filtro_no_numerico_se_ignora_sin_error_y_muestra_advertencia(self):
        productor_id = _iniciar_sesion_productor(self.client)
        _, _, lote_propio = self._crear_finca_cosecha_lote(productor_id)

        response = self.client.get(self.url, {"finca": "no-es-un-id"})
        self.assertEqual(response.status_code, 200)
        self.assertIn(lote_propio, list(response.context["lotes"]))
        mensajes = [str(m) for m in response.context["messages"]]
        self.assertTrue(any("filtro de finca" in m.lower() for m in mensajes))


class HU16EstadoComercialWebTests(_RbacWebTestMixin, TestCase):
    """Pruebas de visualización del estado comercial de HU16-ST2."""

    def setUp(self):
        self._parchear_rbac_web()
        self.client = Client()
        self.municipio = Municipio.objects.create(
            codigo="HU16_ST2_MUN",
            nombre="Mutiscua (HU16-ST2)",
        )
        self.productor_id = uuid.uuid4()
        self.finca = Finca.objects.create(
            nombre="Finca HU16-ST2",
            productor_id=self.productor_id,
            municipio=self.municipio,
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            fecha_cosecha="2026-11-01",
            cantidad_total=Decimal("100.00"),
        )
        self.lote = Lote.objects.create(
            codigo="HU16ST2-001",
            cosecha=self.cosecha,
            cantidad=Decimal("25.00"),
        )
        _iniciar_sesion_productor(self.client, self.productor_id)

    def test_listado_muestra_badge_del_estado_comercial(self):
        respuesta = self.client.get(reverse("mis_lotes"))

        self.assertEqual(respuesta.status_code, 200)
        contenido = respuesta.content.decode("utf-8")
        self.assertIn("Estado comercial", contenido)
        self.assertIn("Disponible", contenido)

    def test_detalle_muestra_estado_comercial_y_fecha(self):
        respuesta = self.client.get(
            reverse("lote_detalle", kwargs={"pk": self.lote.pk})
        )

        self.assertEqual(respuesta.status_code, 200)
        contenido = respuesta.content.decode("utf-8")
        self.assertIn("Estado comercial:", contenido)
        self.assertIn("Disponible", contenido)
        self.assertIn("Actualizado:", contenido)

    def test_listado_refleja_un_estado_distinto_despues_de_transicion(self):
        transicionar_estado_comercial(
            self.lote,
            Lote.EstadoComercial.RESERVADO,
        )
        transicionar_estado_comercial(
            self.lote,
            Lote.EstadoComercial.NEGOCIADO,
        )

        respuesta = self.client.get(reverse("mis_lotes"))

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("Negociado", respuesta.content.decode("utf-8"))


class CosechaModelTests(TestCase):
    """
    SCRUM-136, SCRUM-140 & HU13-ST1 (SCRUM-141): Pruebas unitarias del modelo,
    validaciones y restricciones de persistencia de Cosecha.
    """

    @classmethod
    def setUpTestData(cls):
        cls.municipio = Municipio.objects.create(
            codigo="MUN-COSECHA-TEST",
            nombre="Chinácota (prueba)",
            departamento="Norte de Santander",
        )
        cls.productor_id = uuid.uuid4()
        cls.finca = Finca.objects.create(
            nombre="Finca Las Delicias",
            productor_id=cls.productor_id,
            municipio=cls.municipio,
            activo=True,
        )
        cls.variedad = VariedadCafe.objects.create(
            nombre="Castillo Test",
            activo=True,
        )

    def test_cantidad_disponible_toma_el_total_por_defecto_al_crear(self):
        """Si no se indica `cantidad_disponible` al crear, arranca igual a `cantidad_total`."""
        cosecha = Cosecha.objects.create(
            finca=self.finca,
            fecha_cosecha="2026-03-01",
            cantidad_total=Decimal("500.00"),
        )
        self.assertEqual(cosecha.cantidad_disponible, Decimal("500.00"))

    def test_variedad_es_opcional(self):
        """La variedad de café (catálogo HU10) es opcional en la cosecha mínima."""
        cosecha = Cosecha.objects.create(
            finca=self.finca,
            fecha_cosecha="2026-03-01",
            cantidad_total=Decimal("120.00"),
        )
        self.assertIsNone(cosecha.variedad)

    def test_no_permite_cantidad_disponible_mayor_al_total(self):
        """
        La restricción `cosecha_disponible_no_supera_total` (CheckConstraint)
        rechaza a nivel de base de datos un saldo disponible mayor al total
        cosechado, incluso si algún código intentara forzarlo.
        """
        cosecha = Cosecha(
            finca=self.finca,
            fecha_cosecha="2026-03-01",
            cantidad_total=Decimal("100.00"),
            cantidad_disponible=Decimal("150.00"),
        )
        with self.assertRaises(IntegrityError):
            cosecha.save()

    def test_str_incluye_finca_y_saldo(self):
        cosecha = Cosecha.objects.create(
            finca=self.finca,
            fecha_cosecha="2026-03-01",
            cantidad_total=Decimal("80.00"),
        )
        self.assertIn("Las Delicias", str(cosecha))
        self.assertIn("80.00", str(cosecha))

    def test_crear_cosecha_inicializa_cantidad_disponible_igual_a_total(self):
        """Criterio: Se debe inicializar cantidad_disponible = cantidad_total."""
        cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha="2026-05-10",
            cantidad_total=Decimal("250.50"),
        )
        self.assertEqual(cosecha.cantidad_disponible, Decimal("250.50"))
        self.assertTrue(cosecha.activo)

    def test_cantidad_total_menor_o_igual_a_cero_lanza_validation_error(self):
        """Criterio: Las cantidades deben ser mayores a cero."""
        cosecha_cero = Cosecha(
            finca=self.finca,
            fecha_cosecha="2026-05-10",
            cantidad_total=Decimal("0.00"),
        )
        with self.assertRaises(ValidationError) as ctx:
            cosecha_cero.clean()
        self.assertIn("cantidad_total", ctx.exception.message_dict)

        cosecha_negativa = Cosecha(
            finca=self.finca,
            fecha_cosecha="2026-05-10",
            cantidad_total=Decimal("-10.00"),
        )
        with self.assertRaises(ValidationError) as ctx:
            cosecha_negativa.clean()
        self.assertIn("cantidad_total", ctx.exception.message_dict)

    def test_cantidad_disponible_no_supera_total(self):
        """Restricción: cantidad_disponible <= cantidad_total."""
        cosecha = Cosecha(
            finca=self.finca,
            fecha_cosecha="2026-05-10",
            cantidad_total=Decimal("100.00"),
            cantidad_disponible=Decimal("150.00"),
        )
        with self.assertRaises(ValidationError) as ctx:
            cosecha.clean()
        self.assertIn("cantidad_disponible", ctx.exception.message_dict)

    def test_rechaza_cosecha_con_finca_inactiva(self):
        """Criterio SCRUM-140: La finca debe ser válida y estar activa."""
        finca_inactiva = Finca.objects.create(
            nombre="Finca Inactiva Test",
            productor_id=self.productor_id,
            municipio=self.municipio,
            activo=False,
        )
        cosecha = Cosecha(
            finca=finca_inactiva,
            fecha_cosecha="2026-05-10",
            cantidad_total=Decimal("100.00"),
        )
        with self.assertRaises(ValidationError) as ctx:
            cosecha.clean()
        self.assertIn("finca", ctx.exception.message_dict)

    def test_rechaza_cosecha_con_variedad_inactiva(self):
        """Criterio SCRUM-140: La variedad debe ser válida contra el catálogo y estar activa."""
        variedad_inactiva = VariedadCafe.objects.create(
            nombre="Variedad Inactiva Test",
            activo=False,
        )
        cosecha = Cosecha(
            finca=self.finca,
            variedad=variedad_inactiva,
            fecha_cosecha="2026-05-10",
            cantidad_total=Decimal("100.00"),
        )
        with self.assertRaises(ValidationError) as ctx:
            cosecha.clean()
        self.assertIn("variedad", ctx.exception.message_dict)


class CrearCosechaServiceTests(TestCase):
    """
    SCRUM-137 & SCRUM-140: Pruebas unitarias del servicio de dominio `crear_cosecha`.
    """

    def setUp(self):
        self.municipio = Municipio.objects.create(
            codigo="MUN-SERV-TEST",
            nombre="Municipio Servicio Test",
            departamento="Norte de Santander",
        )
        self.productor_id = uuid.uuid4()
        self.finca = Finca.objects.create(
            nombre="Finca Buena Vista",
            productor_id=self.productor_id,
            municipio=self.municipio,
            activo=True,
        )
        self.variedad = VariedadCafe.objects.create(
            nombre="Caturra Test",
            activo=True,
        )

    def test_crear_cosecha_servicio_exitoso(self):
        cosecha = crear_cosecha(
            finca_id=self.finca.pk,
            fecha_cosecha="2026-06-15",
            cantidad_total=Decimal("300.00"),
            variedad_id=self.variedad.pk,
            productor_id=self.productor_id,
        )
        self.assertIsNotNone(cosecha.pk)
        self.assertEqual(cosecha.cantidad_total, Decimal("300.00"))
        self.assertEqual(cosecha.cantidad_disponible, Decimal("300.00"))
        self.assertEqual(cosecha.finca, self.finca)
        self.assertEqual(cosecha.variedad, self.variedad)

    def test_crear_cosecha_servicio_sin_variedad_es_valido(self):
        cosecha = crear_cosecha(
            finca_id=self.finca.pk,
            fecha_cosecha="2026-06-15",
            cantidad_total="150.00",
            variedad_id=None,
            productor_id=self.productor_id,
        )
        self.assertIsNone(cosecha.variedad)
        self.assertEqual(cosecha.cantidad_disponible, Decimal("150.00"))

    def test_crear_cosecha_servicio_con_cantidad_cero_o_negativa_falla(self):
        with self.assertRaises(ValidationError) as ctx:
            crear_cosecha(
                finca_id=self.finca.pk,
                fecha_cosecha="2026-06-15",
                cantidad_total=Decimal("0.00"),
            )
        self.assertIn("cantidad_total", ctx.exception.message_dict)

        with self.assertRaises(ValidationError) as ctx:
            crear_cosecha(
                finca_id=self.finca.pk,
                fecha_cosecha="2026-06-15",
                cantidad_total=Decimal("-50.00"),
            )
        self.assertIn("cantidad_total", ctx.exception.message_dict)

    def test_crear_cosecha_servicio_con_finca_inexistente_o_inactiva_falla(self):
        with self.assertRaises(ValidationError) as ctx:
            crear_cosecha(
                finca_id=999999,
                fecha_cosecha="2026-06-15",
                cantidad_total=Decimal("100.00"),
            )
        self.assertIn("finca", ctx.exception.message_dict)

        self.finca.activo = False
        self.finca.save()
        with self.assertRaises(ValidationError) as ctx:
            crear_cosecha(
                finca_id=self.finca.pk,
                fecha_cosecha="2026-06-15",
                cantidad_total=Decimal("100.00"),
            )
        self.assertIn("finca", ctx.exception.message_dict)

    def test_crear_cosecha_servicio_con_finca_ajena_a_productor_falla(self):
        otro_productor = uuid.uuid4()
        with self.assertRaises(ValidationError) as ctx:
            crear_cosecha(
                finca_id=self.finca.pk,
                fecha_cosecha="2026-06-15",
                cantidad_total=Decimal("100.00"),
                productor_id=otro_productor,
            )
        self.assertIn("finca", ctx.exception.message_dict)

    def test_crear_cosecha_servicio_con_variedad_inactiva_falla(self):
        variedad_inactiva = VariedadCafe.objects.create(
            nombre="Geisha Inactiva",
            activo=False,
        )
        with self.assertRaises(ValidationError) as ctx:
            crear_cosecha(
                finca_id=self.finca.pk,
                fecha_cosecha="2026-06-15",
                cantidad_total=Decimal("100.00"),
                variedad_id=variedad_inactiva.pk,
            )
        self.assertIn("variedad", ctx.exception.message_dict)


class CosechaApiTests(TestCase):
    """
    SCRUM-137: Pruebas del endpoint REST POST /fincas/api/cosechas/.
    """

    def setUp(self):
        self.client = Client()
        self.url = reverse("api_cosecha_crear")
        self.municipio = Municipio.objects.create(
            codigo="MUN-API-TEST",
            nombre="Municipio API Test",
            departamento="Norte de Santander",
        )
        self.productor_id = uuid.uuid4()
        self.finca = Finca.objects.create(
            nombre="Finca API Cafe",
            productor_id=self.productor_id,
            municipio=self.municipio,
            activo=True,
        )
        self.variedad = VariedadCafe.objects.create(
            nombre="Bourbon Test",
            activo=True,
        )

    def test_api_crear_cosecha_requiere_autenticacion(self):
        response = self.client.post(
            self.url,
            {
                "finca": self.finca.pk,
                "fecha_cosecha": "2026-07-01",
                "cantidad_total": "120.00",
            },
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)

    @patch("fincas.views.Usuario")
    def test_api_crear_cosecha_exitoso(self, mock_usuario_model):
        mock_usuario_model.objects.filter.return_value.first.return_value = MagicMock(id=self.productor_id)
        response = self.client.post(
            self.url,
            {
                "finca": self.finca.pk,
                "variedad": self.variedad.pk,
                "fecha_cosecha": "2026-07-01",
                "cantidad_total": "120.50",
            },
            content_type="application/json",
            **_jwt_bearer_headers(),
        )
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data["finca_id"], self.finca.pk)
        self.assertEqual(data["variedad_id"], self.variedad.pk)
        self.assertEqual(Decimal(str(data["cantidad_total"])), Decimal("120.50"))
        self.assertEqual(Decimal(str(data["cantidad_disponible"])), Decimal("120.50"))

    @patch("fincas.views.Usuario")
    def test_api_crear_cosecha_datos_invalidos_retorna_400(self, mock_usuario_model):
        mock_usuario_model.objects.filter.return_value.first.return_value = MagicMock(id=self.productor_id)
        response = self.client.post(
            self.url,
            {
                "finca": self.finca.pk,
                "fecha_cosecha": "2026-07-01",
                "cantidad_total": "0.00",
            },
            content_type="application/json",
            **_jwt_bearer_headers(),
        )
        self.assertEqual(response.status_code, 400)

    @patch("fincas.views.Usuario")
    def test_api_crear_cosecha_finca_inexistente_retorna_404(self, mock_usuario_model):
        mock_usuario_model.objects.filter.return_value.first.return_value = MagicMock(id=self.productor_id)
        response = self.client.post(
            self.url,
            {
                "finca": 999999,
                "fecha_cosecha": "2026-07-01",
                "cantidad_total": "50.00",
            },
            content_type="application/json",
            **_jwt_bearer_headers(),
        )
        self.assertEqual(response.status_code, 404)

    @patch("fincas.views.Usuario")
    def test_api_crear_cosecha_finca_ajena_retorna_403(self, mock_usuario_model):
        otro_productor = uuid.uuid4()
        mock_usuario_model.objects.filter.return_value.first.return_value = MagicMock(id=otro_productor)
        response = self.client.post(
            self.url,
            {
                "finca": self.finca.pk,
                "fecha_cosecha": "2026-07-01",
                "cantidad_total": "50.00",
            },
            content_type="application/json",
            **_jwt_bearer_headers(),
        )
        self.assertEqual(response.status_code, 403)


class CosechaWebFormViewTests(_RbacWebTestMixin, TestCase):
    """
    SCRUM-138: Pruebas del formulario y vista web de registro de cosechas.
    """

    def setUp(self):
        self.client = Client()
        self._parchear_rbac_web()
        self.url = reverse("cosecha_registro")
        self.municipio = Municipio.objects.create(
            codigo="MUN-WEB-TEST",
            nombre="Municipio Web Test",
            departamento="Norte de Santander",
        )
        self.productor_id = uuid.uuid4()
        self.finca = Finca.objects.create(
            nombre="Finca La Pradera",
            productor_id=self.productor_id,
            municipio=self.municipio,
            activo=True,
        )
        self.variedad = VariedadCafe.objects.create(
            nombre="Colombia Test",
            activo=True,
        )

    def test_vista_registro_cosecha_requiere_login(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    def test_vista_registro_cosecha_sin_fincas_redirige_a_mis_fincas(self):
        productor_sin_fincas = uuid.uuid4()
        _iniciar_sesion_productor(self.client, usuario_id=productor_sin_fincas)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("mis_fincas"))

    def test_vista_registro_cosecha_get_renderiza_formulario(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertIn("form", response.context)
        self.assertTemplateUsed(response, "fincas/registro_cosecha.html")

    def test_vista_registro_cosecha_post_exitoso(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.post(
            self.url,
            {
                "finca": self.finca.pk,
                "variedad": self.variedad.pk,
                "fecha_cosecha": "2026-08-01",
                "cantidad_total": "400.00",
            },
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, reverse("cosecha_registro"))
        cosecha = Cosecha.objects.filter(finca=self.finca).first()
        self.assertIsNotNone(cosecha)
        self.assertEqual(cosecha.cantidad_total, Decimal("400.00"))
        self.assertEqual(cosecha.cantidad_disponible, Decimal("400.00"))

    def test_vista_registro_cosecha_post_cantidad_invalida_muestra_error(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        response = self.client.post(
            self.url,
            {
                "finca": self.finca.pk,
                "fecha_cosecha": "2026-08-01",
                "cantidad_total": "0.00",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(Cosecha.objects.filter(finca=self.finca).exists())
        self.assertTrue(response.context["form"].errors)

    def test_formulario_rechaza_finca_ajena_y_variedad_inactiva(self):
        finca_ajena = Finca.objects.create(
            nombre="Finca Ajena",
            productor_id=uuid.uuid4(),
            municipio=self.municipio,
            activo=True,
        )
        variedad_inactiva = VariedadCafe.objects.create(
            nombre="Variedad Inactiva",
            activo=False,
        )
        form = CosechaRegistroForm(
            data={
                "finca": finca_ajena.pk,
                "variedad": variedad_inactiva.pk,
                "fecha_cosecha": "2026-08-01",
                "cantidad_total": "100.00",
            },
            productor_id=self.productor_id,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("finca", form.errors)
        self.assertIn("variedad", form.errors)

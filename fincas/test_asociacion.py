"""
Ámbito de la asociación: sus indicadores y reportes incluyen solo las fincas de los
productores afiliados, y su interfaz no ofrece acciones que son de los productores.
"""
import uuid
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import Client, TestCase
from django.urls import reverse

from .models import AfiliacionAsociacion, Cosecha, Finca, Lote, Municipio
from .reportes import obtener_datos_reporte_lotes
from .services import (
    afiliar_productor_a_asociacion,
    ids_productores_afiliados,
    obtener_metricas_dashboard,
    obtener_opciones_filtro_dashboard,
    retirar_productor_de_asociacion,
)
from .tests import _iniciar_sesion_con_rol, _iniciar_sesion_productor
from usuarios.permissions import usuario_tiene_permiso


def _perfil(rol="PRODUCTOR", activo=True, pid=None):
    return SimpleNamespace(id=pid or uuid.uuid4(), rol=SimpleNamespace(codigo=rol), activo=activo)


class _EntornoAsociacion(TestCase):
    @classmethod
    def setUpTestData(cls):
        mun = Municipio.objects.filter(departamento="Norte de Santander").first()
        cls.asociacion = uuid.uuid4()
        cls.prod_a, cls.prod_b, cls.prod_c = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
        cls.lotes = {}
        for clave, pid, kg in (("A", cls.prod_a, 100), ("B", cls.prod_b, 200), ("C", cls.prod_c, 400)):
            finca = Finca.objects.create(nombre=f"Finca {clave}", productor_id=pid, municipio=mun, activo=True)
            cosecha = Cosecha.objects.create(
                finca=finca, fecha_cosecha="2026-08-10",
                cantidad_total=Decimal(kg), cantidad_disponible=Decimal("0.00"), activo=True,
            )
            cls.lotes[clave] = Lote.objects.create(
                codigo=f"LOTE-ASOC-{clave}", cosecha=cosecha, cantidad=Decimal(kg), activo=True,
            )
        AfiliacionAsociacion.objects.create(asociacion_id=cls.asociacion, productor_id=cls.prod_a)
        AfiliacionAsociacion.objects.create(asociacion_id=cls.asociacion, productor_id=cls.prod_b)

    def setUp(self):
        self.client = Client()


class DashboardSoloConAfiliadosTests(_EntornoAsociacion):
    def _metricas(self, **kw):
        return obtener_metricas_dashboard(usuario=self.asociacion, rol_override="ASOCIACION", **kw)

    def test_la_asociacion_solo_ve_fincas_y_lotes_de_sus_afiliados(self):
        m = self._metricas()
        self.assertEqual(m["resumen_general"]["total_fincas"], 2)
        self.assertEqual(m["resumen_general"]["total_lotes"], 2)
        self.assertEqual(m["resumen_general"]["total_productores"], 2)
        self.assertEqual(m["indicadores_comercializacion"]["volumen_total_producido_kg"], 300.0)

    def test_el_administrador_sigue_viendo_todo(self):
        m = obtener_metricas_dashboard(rol_override="ADMINISTRADOR")
        self.assertEqual(m["resumen_general"]["total_fincas"], 3)

    def test_una_asociacion_sin_afiliados_ve_el_dashboard_vacio(self):
        m = obtener_metricas_dashboard(usuario=uuid.uuid4(), rol_override="ASOCIACION")
        self.assertEqual(m["resumen_general"]["total_fincas"], 0)
        self.assertEqual(m["resumen_general"]["total_lotes"], 0)

    def test_sin_usuario_identificado_no_ve_nada(self):
        m = obtener_metricas_dashboard(rol_override="ASOCIACION")
        self.assertEqual(m["resumen_general"]["total_fincas"], 0)

    def test_filtrar_por_un_productor_no_afiliado_no_filtra_datos_ajenos(self):
        m = self._metricas(filtros={"productor_id": str(self.prod_c)})
        self.assertEqual(m["resumen_general"]["total_fincas"], 0)
        m = self._metricas(filtros={"productor_id": str(self.prod_a)})
        self.assertEqual(m["resumen_general"]["total_fincas"], 1)

    def test_un_productor_retirado_deja_de_contar(self):
        retirar_productor_de_asociacion(asociacion_id=self.asociacion, productor_id=self.prod_b)
        self.assertEqual(self._metricas()["resumen_general"]["total_fincas"], 1)
        self.assertEqual(ids_productores_afiliados(self.asociacion), [self.prod_a])

    def test_las_opciones_de_filtro_solo_incluyen_fincas_afiliadas(self):
        opciones = obtener_opciones_filtro_dashboard(usuario=self.asociacion, rol_override="ASOCIACION")
        self.assertEqual({f["nombre"] for f in opciones["fincas"]}, {"Finca A", "Finca B"})

    def test_la_vista_web_y_la_api_aplican_el_mismo_ambito(self):
        _iniciar_sesion_con_rol(self.client, "ASOCIACION", usuario_id=self.asociacion)
        web = self.client.get(reverse("dashboard_indicadores"))
        self.assertEqual(web.status_code, 200)
        self.assertEqual(web.context["metricas"]["resumen_general"]["total_fincas"], 2)
        self.assertContains(web, "datos de los productores afiliados")
        api = self.client.get(reverse("api_dashboard_indicadores"))
        self.assertEqual(api.status_code, 200)
        self.assertEqual(api.json()["resumen_general"]["total_fincas"], 2)


class ReportesSoloConAfiliadosTests(_EntornoAsociacion):
    def _codigos(self, rol, usuario):
        datos = obtener_datos_reporte_lotes(usuario=usuario, rol_codigo=rol, filtros={})
        return {fila.codigo for fila in datos["filas"]}

    def test_el_reporte_de_la_asociacion_solo_trae_lotes_de_afiliados(self):
        self.assertEqual(
            self._codigos("ASOCIACION", self.asociacion), {"LOTE-ASOC-A", "LOTE-ASOC-B"}
        )

    def test_el_administrador_ve_todos_los_lotes(self):
        self.assertEqual(len(self._codigos("ADMINISTRADOR", None)), 3)


class AfiliarProductorTests(_EntornoAsociacion):
    def test_afilia_a_un_productor_activo_por_correo(self):
        nuevo = _perfil()
        with patch("fincas.services.resolver_usuario_por_correo", return_value=nuevo):
            afiliar_productor_a_asociacion(asociacion_id=self.asociacion, correo_productor="n@x.co")
        self.assertIn(nuevo.id, ids_productores_afiliados(self.asociacion))

    def test_reafilia_a_quien_se_habia_retirado(self):
        retirar_productor_de_asociacion(asociacion_id=self.asociacion, productor_id=self.prod_a)
        with patch("fincas.services.resolver_usuario_por_correo", return_value=_perfil(pid=self.prod_a)):
            afiliar_productor_a_asociacion(asociacion_id=self.asociacion, correo_productor="a@x.co")
        self.assertIn(self.prod_a, ids_productores_afiliados(self.asociacion))
        self.assertEqual(AfiliacionAsociacion.objects.filter(productor_id=self.prod_a).count(), 1)

    def test_rechaza_correos_invalidos(self):
        casos = {
            "vacío": ("", None),
            "no existe": ("x@x.co", None),
            "no es productor": ("c@x.co", _perfil(rol="COMPRADOR")),
            "inactivo": ("i@x.co", _perfil(activo=False)),
            "ya afiliado": ("a@x.co", _perfil(pid=self.prod_a)),
            "la propia asociación": ("s@x.co", _perfil(pid=self.asociacion)),
        }
        for nombre, (correo, perfil) in casos.items():
            with self.subTest(caso=nombre), patch(
                "fincas.services.resolver_usuario_por_correo", return_value=perfil
            ):
                with self.assertRaises(ValidationError):
                    afiliar_productor_a_asociacion(asociacion_id=self.asociacion, correo_productor=correo)

    def test_retirar_a_quien_no_esta_afiliado_devuelve_false(self):
        self.assertFalse(retirar_productor_de_asociacion(asociacion_id=self.asociacion, productor_id=self.prod_c))


class PanelAsociacionWebTests(_EntornoAsociacion):
    def _entrar_como_asociacion(self):
        _iniciar_sesion_con_rol(self.client, "ASOCIACION", usuario_id=self.asociacion)

    def test_el_panel_lista_solo_los_afiliados(self):
        self._entrar_como_asociacion()
        resp = self.client.get(reverse("panel_asociacion"))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.context["total_productores"], 2)
        self.assertEqual(resp.context["total_fincas"], 2)
        self.assertEqual(resp.context["total_kg"], Decimal("300.00"))
        self.assertContains(resp, "Afiliar un productor")

    def test_afiliar_y_retirar_desde_la_pantalla(self):
        self._entrar_como_asociacion()
        nuevo = _perfil()
        with patch("fincas.services.resolver_usuario_por_correo", return_value=nuevo):
            resp = self.client.post(reverse("afiliar_productor"), {"correo": "nuevo@x.co"})
        self.assertRedirects(resp, reverse("panel_asociacion"), fetch_redirect_response=False)
        self.assertIn(nuevo.id, ids_productores_afiliados(self.asociacion))
        resp = self.client.post(reverse("retirar_productor", kwargs={"productor_id": nuevo.id}))
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn(nuevo.id, ids_productores_afiliados(self.asociacion))

    def test_get_sobre_afiliar_o_retirar_no_cambia_nada(self):
        self._entrar_como_asociacion()
        self.client.get(reverse("afiliar_productor"))
        self.client.get(reverse("retirar_productor", kwargs={"productor_id": self.prod_a}))
        self.assertIn(self.prod_a, ids_productores_afiliados(self.asociacion))

    def test_un_productor_no_puede_usar_el_panel_ni_afiliar(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.prod_a)
        self.assertEqual(self.client.get(reverse("panel_asociacion")).status_code, 302)
        antes = AfiliacionAsociacion.objects.count()
        self.client.post(reverse("afiliar_productor"), {"correo": "x@x.co"})
        self.assertEqual(AfiliacionAsociacion.objects.count(), antes)

    def test_una_asociacion_no_puede_retirar_afiliados_de_otra(self):
        _iniciar_sesion_con_rol(self.client, "ASOCIACION", usuario_id=uuid.uuid4())
        self.client.post(reverse("retirar_productor", kwargs={"productor_id": self.prod_a}))
        self.assertIn(self.prod_a, ids_productores_afiliados(self.asociacion))

    def test_sin_sesion_pide_iniciar_sesion(self):
        resp = self.client.get(reverse("panel_asociacion"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("login"), resp.url)


class InterfazSinOpcionesDeProductorTests(_EntornoAsociacion):
    def test_la_asociacion_va_a_su_panel_desde_mis_fincas_y_mis_lotes(self):
        _iniciar_sesion_con_rol(self.client, "ASOCIACION", usuario_id=self.asociacion)
        for nombre in ("mis_fincas", "mis_lotes"):
            with self.subTest(vista=nombre):
                self.assertRedirects(
                    self.client.get(reverse(nombre)), reverse("panel_asociacion"),
                    fetch_redirect_response=False,
                )

    def test_la_matriz_ya_no_da_a_la_asociacion_crear_ni_editar_fincas_ni_lotes(self):
        for permiso in ("fincas.crear", "fincas.actualizar", "lotes.crear", "cosechas.crear",
                        "trazabilidad.registrar_etapa", "trazabilidad.registrar_calidad"):
            with self.subTest(permiso=permiso):
                self.assertFalse(usuario_tiene_permiso("ASOCIACION", permiso))
        self.assertTrue(usuario_tiene_permiso("ASOCIACION", "productores.actualizar"))

    def test_el_servidor_niega_crear_finca_a_la_asociacion(self):
        _iniciar_sesion_con_rol(self.client, "ASOCIACION", usuario_id=self.asociacion)
        antes = Finca.objects.count()
        resp = self.client.get(reverse("finca_registro"))
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn("registro", resp.url)
        self.assertEqual(Finca.objects.count(), antes)

    def test_menu_de_la_asociacion_y_del_productor(self):
        _iniciar_sesion_con_rol(self.client, "ASOCIACION", usuario_id=self.asociacion)
        resp = self.client.get(reverse("panel_asociacion"))
        self.assertContains(resp, reverse("panel_asociacion"))
        self.assertContains(resp, "Mi Asociación")
        self.assertNotContains(resp, "Ver mis fincas registradas")
        productor = Client()
        _iniciar_sesion_productor(productor, usuario_id=self.prod_a)
        resp = productor.get(reverse("mis_fincas"))
        self.assertContains(resp, "Ver mis fincas registradas")
        self.assertNotContains(resp, "Mi Asociación")

    def test_el_productor_conserva_sus_botones_de_registro(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.prod_a)
        resp = self.client.get(reverse("mis_fincas"))
        for destino in ("finca_registro", "cosecha_registro", "lote_registro"):
            self.assertContains(resp, reverse(destino))

    def test_la_asociacion_no_ve_registrar_finca_ni_lote_en_inicio_municipios_ni_catalogo(self):
        _iniciar_sesion_con_rol(self.client, "ASOCIACION", usuario_id=self.asociacion)
        for nombre in ("home", "admin_municipios", "catalogo"):
            with self.subTest(pagina=nombre):
                resp = self.client.get(reverse(nombre))
                self.assertEqual(resp.status_code, 200)
                cuerpo = resp.content.decode("utf-8")
                self.assertNotIn(reverse("finca_registro"), cuerpo)
                self.assertNotIn(reverse("lote_registro"), cuerpo)
                self.assertNotIn(reverse("mis_lotes"), cuerpo)

    def test_la_ficha_no_ofrece_a_la_asociacion_ni_comprar_ni_gestionar_lotes(self):
        _iniciar_sesion_con_rol(self.client, "ASOCIACION", usuario_id=self.asociacion)
        resp = self.client.get(reverse("lote_ficha_digital_web", kwargs={"codigo": "LOTE-ASOC-A"}))
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, 'id="btn-manifestar-interes-ficha"')
        self.assertNotContains(resp, "Gestionar lote")
        self.assertNotContains(resp, "Volver a Lotes")

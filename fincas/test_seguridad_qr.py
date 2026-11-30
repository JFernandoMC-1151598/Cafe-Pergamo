"""
Pruebas de seguridad del acceso a la información de un lote por QR, ficha y API.

Cubren las brechas detectadas en la revisión de seguridad del QR:
- la API de ficha y el detalle de lote ignoraban la visibilidad PRIVADA;
- un lote dado de baja o un QR desactivado seguían consultables;
- la ficha pública exponía correo, teléfono y coordenadas exactas;
- un GET anónimo creaba registros y las respuestas 500 filtraban detalles;
- no había límite de peticiones para barrer identificadores.
"""
import uuid
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from .models import AfiliacionAsociacion, BitacoraFichaDigital, CodigoQRLote, Cosecha, Finca, Lote, Municipio
from .services import (
    actualizar_visibilidad_codigo_qr,
    evaluar_acceso_lote,
    sanitizar_ficha_por_visibilidad,
)
from .tests import (
    _iniciar_sesion_comprador,
    _iniciar_sesion_con_rol,
    _iniciar_sesion_productor,
)


class _EntornoLoteQR(TestCase):
    """Un lote de un productor con QR; subclases cambian visibilidad/estado."""

    @classmethod
    def setUpTestData(cls):
        cls.municipio = Municipio.objects.filter(departamento="Norte de Santander").first()
        cls.productor_id = uuid.uuid4()
        cls.otro_productor_id = uuid.uuid4()
        finca = Finca.objects.create(
            nombre="Finca Segura", productor_id=cls.productor_id, municipio=cls.municipio,
            vereda="La Reserva", latitud=Decimal("7.301234"), longitud=Decimal("-72.501234"), activo=True,
        )
        cosecha = Cosecha.objects.create(
            finca=finca, fecha_cosecha="2026-08-10",
            cantidad_total=Decimal("500.00"), cantidad_disponible=Decimal("300.00"), activo=True,
        )
        cls.lote = Lote.objects.create(
            codigo="LOTE-SEG-001", cosecha=cosecha, cantidad=Decimal("100.00"), activo=True,
            publicado_en_catalogo=True,
        )

    def setUp(self):
        self.client = Client()
        cache.clear()

    # --- ayudas -----------------------------------------------------------
    def _privado(self):
        actualizar_visibilidad_codigo_qr(lote_o_id=self.lote, nuevo_nivel="PRIVADA")

    def _urls_publicas(self):
        qr = Lote.objects.get(pk=self.lote.pk).identificador_qr
        return {
            "api_ficha_codigo": reverse("api_lote_ficha_digital", kwargs={"codigo": self.lote.codigo}),
            "api_ficha_pk": reverse("api_v1_lote_ficha_digital", kwargs={"codigo": str(self.lote.pk)}),
            "web_ficha_codigo": reverse("lote_ficha_digital_web", kwargs={"codigo": self.lote.codigo}),
            "web_ficha_pk": reverse("lote_ficha_digital_web", kwargs={"codigo": str(self.lote.pk)}),
            "web_publica": reverse("trazabilidad_lote_publica", kwargs={"codigo": self.lote.codigo}),
            "web_qr": reverse("trazabilidad_qr_web", kwargs={"identificador": qr}),
            "api_qr": reverse("api_consultar_ficha_desde_qr", kwargs={"identificador": qr}),
            "api_lote": reverse("api_lote_detalle", kwargs={"pk": self.lote.pk}),
            "png": reverse("lote_qr_descargar", kwargs={"pk": self.lote.pk}),
            "etiqueta": reverse("lote_qr_imprimir", kwargs={"pk": self.lote.pk}),
        }


class QRPrivadoNoSeFiltraTests(_EntornoLoteQR):
    def test_visitante_anonimo_recibe_403_por_todos_los_caminos(self):
        self._privado()
        for nombre, url in self._urls_publicas().items():
            with self.subTest(camino=nombre):
                resp = self.client.get(url)
                if nombre in ("web_publica", "web_qr"):
                    self.assertEqual(resp.status_code, 302)
                    self.assertIn(reverse("login"), resp.url)
                else:
                    self.assertEqual(resp.status_code, 403, f"{nombre} debe negar el acceso")
                cuerpo = resp.content.decode("utf-8", "ignore")
                self.assertNotIn("7.301234", cuerpo)
                self.assertNotIn("-72.501234", cuerpo)

    def test_comprador_y_otro_productor_tampoco_acceden(self):
        self._privado()
        for iniciar, kwargs in (
            (_iniciar_sesion_comprador, {"usuario_id": uuid.uuid4()}),
            (_iniciar_sesion_productor, {"usuario_id": self.otro_productor_id}),
        ):
            client = Client()
            iniciar(client, **kwargs)
            for nombre, url in self._urls_publicas().items():
                with self.subTest(sesion=iniciar.__name__, camino=nombre):
                    self.assertEqual(client.get(url).status_code, 403)

    def test_el_productor_dueno_si_accede_y_ve_coordenadas(self):
        self._privado()
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        urls = self._urls_publicas()
        resp = self.client.get(urls["api_ficha_codigo"])
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["finca"]["latitud"], "7.301234")
        self.assertEqual(self.client.get(urls["web_qr"]).status_code, 200)
        self.assertEqual(self.client.get(urls["api_qr"]).status_code, 200)

    def test_el_intento_bloqueado_queda_en_la_bitacora(self):
        self._privado()
        antes = BitacoraFichaDigital.objects.count()
        self.client.get(self._urls_publicas()["api_ficha_codigo"])
        self.assertEqual(BitacoraFichaDigital.objects.count(), antes + 1)
        ultimo = BitacoraFichaDigital.objects.latest("id")
        self.assertEqual(ultimo.detalles.get("canal"), "api_rest_bloqueo")


class LoteDadoDeBajaYQRInactivoTests(_EntornoLoteQR):
    def test_lote_dado_de_baja_no_es_consultable_por_terceros(self):
        Lote.objects.filter(pk=self.lote.pk).update(activo=False)
        urls = self._urls_publicas()
        for nombre, url in urls.items():
            if nombre in ("png", "etiqueta"):
                continue  # estas dos ya exigen lote activo con 404 propio
            with self.subTest(camino=nombre):
                esperado = 302 if nombre in ("web_publica", "web_qr") else 404
                self.assertEqual(self.client.get(url).status_code, esperado)
        _iniciar_sesion_comprador(self.client)
        for nombre in ("web_publica", "web_qr"):
            with self.subTest(autenticado=nombre):
                self.assertEqual(self.client.get(urls[nombre]).status_code, 404)

    def test_el_dueno_aun_ve_su_lote_dado_de_baja(self):
        Lote.objects.filter(pk=self.lote.pk).update(activo=False)
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        self.assertEqual(self.client.get(self._urls_publicas()["api_ficha_codigo"]).status_code, 200)

    def test_qr_desactivado_revoca_todos_los_caminos(self):
        urls = self._urls_publicas()
        CodigoQRLote.objects.filter(lote=self.lote).update(activo=False)
        for nombre in ("api_ficha_codigo", "api_ficha_pk", "web_ficha_codigo", "web_ficha_pk",
                       "web_publica", "web_qr", "api_qr", "api_lote"):
            with self.subTest(camino=nombre):
                esperado = 302 if nombre in ("web_publica", "web_qr") else 404
                self.assertEqual(self.client.get(urls[nombre]).status_code, esperado)
        _iniciar_sesion_comprador(self.client)
        for nombre in ("web_publica", "web_qr"):
            with self.subTest(autenticado=nombre):
                self.assertEqual(self.client.get(urls[nombre]).status_code, 404)


class DatosPersonalesYUbicacionTests(_EntornoLoteQR):
    def test_ficha_publica_no_incluye_coordenadas(self):
        urls = self._urls_publicas()
        resp = self.client.get(urls["api_ficha_codigo"])
        self.assertEqual(resp.status_code, 200)
        finca = resp.json()["finca"]
        self.assertIsNone(finca["latitud"])
        self.assertIsNone(finca["longitud"])
        web = self.client.get(urls["web_ficha_codigo"])
        self.assertEqual(web.status_code, 200)
        self.assertNotContains(web, "7.301234")
        self.assertNotContains(web, "google.com/maps")
        self.assertContains(web, "La Reserva")  # vereda sí es pública

    def test_el_dueno_ve_las_coordenadas_en_la_ficha_web(self):
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        resp = self.client.get(self._urls_publicas()["web_ficha_codigo"])
        self.assertContains(resp, "7.301234")

    def test_sanitizar_retira_datos_personales_a_terceros_y_los_deja_al_dueno(self):
        ficha = {
            "productor": {"nombre_completo": "Ana Pérez", "correo": "ana@x.co", "telefono": "3001112233",
                          "tipo_documento": "CC", "numero_documento": "123456789"},
            "finca": {"nombre": "F", "latitud": Decimal("7.3"), "longitud": Decimal("-72.5")},
        }
        tercero = sanitizar_ficha_por_visibilidad(ficha, None, es_propietario=False)
        for campo in ("correo", "telefono", "tipo_documento", "numero_documento"):
            self.assertIsNone(tercero["productor"][campo], campo)
        self.assertEqual(tercero["productor"]["nombre_completo"], "Ana Pérez")
        self.assertIsNone(tercero["finca"]["latitud"])
        self.assertEqual(tercero["nivel_visibilidad"], "PUBLICA")
        dueno = sanitizar_ficha_por_visibilidad(ficha, None, es_propietario=True)
        self.assertEqual(dueno["productor"]["correo"], "ana@x.co")
        self.assertEqual(dueno["finca"]["latitud"], Decimal("7.3"))

    def test_detalle_de_lote_oculta_al_responsable_del_cambio_a_terceros(self):
        from .services import transicionar_estado_comercial
        transicionar_estado_comercial(
            self.lote, Lote.EstadoComercial.RESERVADO,
            usuario_id="uid-secreto", usuario_correo="responsable@x.co", motivo="Reserva",
        )
        url = self._urls_publicas()["api_lote"]
        publico = self.client.get(url).json()["ultimo_cambio_estado"]
        self.assertEqual(publico["estado_nuevo"], "RESERVADO")
        self.assertNotIn("usuario_responsable_id", publico)
        self.assertNotIn("usuario_responsable_correo", publico)
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        dueno = self.client.get(url).json()["ultimo_cambio_estado"]
        self.assertEqual(dueno["usuario_responsable_correo"], "responsable@x.co")


class ConsultasNoEscribenNiFiltranTests(_EntornoLoteQR):
    def test_get_anonimo_no_crea_un_qr_faltante(self):
        CodigoQRLote.objects.filter(lote=self.lote).delete()
        qr_web = reverse("trazabilidad_qr_web", kwargs={"identificador": f"QR-{self.lote.codigo}"})
        for url in (
            qr_web,
            reverse("api_consultar_ficha_desde_qr", kwargs={"identificador": f"QR-{self.lote.codigo}"}),
            reverse("qr_descargar_directo", kwargs={"identificador": f"QR-{self.lote.codigo}"}),
            reverse("lote_qr_descargar", kwargs={"pk": self.lote.pk}),
            reverse("lote_qr_imprimir", kwargs={"pk": self.lote.pk}),
        ):
            with self.subTest(url=url):
                esperado = 302 if url == qr_web else 404
                self.assertEqual(self.client.get(url).status_code, esperado)
                self.assertFalse(CodigoQRLote.objects.filter(lote=self.lote).exists())

    def test_el_dueno_si_puede_generar_su_qr_faltante(self):
        CodigoQRLote.objects.filter(lote=self.lote).delete()
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        resp = self.client.get(reverse("lote_qr_descargar", kwargs={"pk": self.lote.pk}))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "image/png")
        self.assertTrue(CodigoQRLote.objects.filter(lote=self.lote).exists())

    def test_los_errores_internos_no_se_muestran_al_usuario(self):
        urls = self._urls_publicas()
        with patch("fincas.views.obtener_ficha_consolidada_lote", side_effect=RuntimeError("clave-interna-xyz")):
            for nombre in ("api_ficha_codigo", "web_ficha_codigo", "api_qr"):
                with self.subTest(camino=nombre):
                    resp = self.client.get(urls[nombre])
                    self.assertEqual(resp.status_code, 500)
                    self.assertNotIn("clave-interna-xyz", resp.content.decode("utf-8", "ignore"))
            _iniciar_sesion_comprador(self.client)
            resp_qr = self.client.get(urls["web_qr"])
            self.assertEqual(resp_qr.status_code, 500)
            self.assertNotIn("clave-interna-xyz", resp_qr.content.decode("utf-8", "ignore"))


@override_settings(CONSULTA_PUBLICA_LIMITE_POR_MINUTO=3)
class LimiteDeConsultasPublicasTests(_EntornoLoteQR):
    def test_la_cuarta_consulta_en_un_minuto_recibe_429(self):
        url = self._urls_publicas()["api_ficha_codigo"]
        for _ in range(3):
            self.assertEqual(self.client.get(url).status_code, 200)
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 429)
        self.assertIn("Retry-After", resp)
        self.assertEqual(self.client.get(self._urls_publicas()["web_ficha_codigo"]).status_code, 429)

    def test_otra_ip_no_comparte_el_contador(self):
        url = self._urls_publicas()["api_ficha_codigo"]
        for _ in range(4):
            self.client.get(url, REMOTE_ADDR="10.0.0.1")
        self.assertEqual(self.client.get(url, REMOTE_ADDR="10.0.0.1").status_code, 429)
        self.assertEqual(self.client.get(url, REMOTE_ADDR="10.0.0.2").status_code, 200)

    def test_falsear_el_primer_valor_de_x_forwarded_for_no_evade_el_limite(self):
        url = self._urls_publicas()["api_ficha_codigo"]
        for i in range(3):
            self.client.get(url, HTTP_X_FORWARDED_FOR=f"1.1.1.{i}, 203.0.113.9")
        self.assertEqual(
            self.client.get(url, HTTP_X_FORWARDED_FOR="9.9.9.9, 203.0.113.9").status_code, 429
        )

    @override_settings(CONSULTA_PUBLICA_LIMITE_POR_MINUTO=0)
    def test_con_limite_cero_no_se_restringe(self):
        url = self._urls_publicas()["api_ficha_codigo"]
        for _ in range(10):
            self.assertEqual(self.client.get(url).status_code, 200)


class EvaluarAccesoLoteTests(_EntornoLoteQR):
    def test_reglas_de_la_puerta_de_acceso(self):
        lote = Lote.objects.select_related("cosecha__finca", "codigo_qr").get(pk=self.lote.pk)
        self.assertTrue(evaluar_acceso_lote(lote, None)["permitido"])
        self._privado()
        lote = Lote.objects.select_related("cosecha__finca", "codigo_qr").get(pk=self.lote.pk)
        self.assertEqual(evaluar_acceso_lote(lote, None)["status"], 403)
        dueno = evaluar_acceso_lote(lote, str(self.productor_id))
        self.assertTrue(dueno["permitido"] and dueno["es_propietario"])

    def test_lote_sin_qr_se_trata_como_publico_sin_crear_nada(self):
        CodigoQRLote.objects.filter(lote=self.lote).delete()
        lote = Lote.objects.select_related("cosecha__finca").get(pk=self.lote.pk)
        acceso = evaluar_acceso_lote(lote, None)
        self.assertTrue(acceso["permitido"])
        self.assertIsNone(acceso["qr"])
        self.assertFalse(CodigoQRLote.objects.filter(lote=self.lote).exists())


class PoliticaDeAccesoPorRolTests(_EntornoLoteQR):
    """
    Un tercero con sesión no ve cualquier lote por QR: solo el dueño, el administrador, la asociación
    afiliada al productor, o cualquiera si el lote está publicado en el catálogo (que ya es abierto).
    """

    def _lote(self, publicado):
        Lote.objects.filter(pk=self.lote.pk).update(publicado_en_catalogo=publicado)
        return Lote.objects.select_related("cosecha__finca", "codigo_qr").get(pk=self.lote.pk)

    def test_lote_no_publicado_solo_para_dueno_admin_y_asociacion_afiliada(self):
        lote = self._lote(publicado=False)
        asociacion, ajena = uuid.uuid4(), uuid.uuid4()
        AfiliacionAsociacion.objects.create(asociacion_id=asociacion, productor_id=self.productor_id)
        casos = [
            ("dueño", str(self.productor_id), "PRODUCTOR", True),
            ("administrador", str(uuid.uuid4()), "ADMINISTRADOR", True),
            ("asociación afiliada", str(asociacion), "ASOCIACION", True),
            ("asociación ajena", str(ajena), "ASOCIACION", False),
            ("otro productor", str(self.otro_productor_id), "PRODUCTOR", False),
            ("comprador", str(uuid.uuid4()), "COMPRADOR", False),
            ("sin sesión", None, None, False),
        ]
        for nombre, usuario, rol, esperado in casos:
            with self.subTest(quien=nombre):
                acceso = evaluar_acceso_lote(lote, usuario, rol=rol)
                self.assertEqual(acceso["permitido"], esperado)
                if not esperado:
                    self.assertEqual(acceso["status"], 403)

    def test_asociacion_que_retiro_al_productor_pierde_el_acceso(self):
        lote = self._lote(publicado=False)
        asociacion = uuid.uuid4()
        AfiliacionAsociacion.objects.create(asociacion_id=asociacion, productor_id=self.productor_id, activo=False)
        self.assertFalse(evaluar_acceso_lote(lote, str(asociacion), rol="ASOCIACION")["permitido"])

    def test_lote_publicado_en_catalogo_lo_ve_cualquiera(self):
        lote = self._lote(publicado=True)
        for usuario, rol in ((str(uuid.uuid4()), "COMPRADOR"), (str(self.otro_productor_id), "PRODUCTOR"), (None, None)):
            with self.subTest(rol=rol):
                self.assertTrue(evaluar_acceso_lote(lote, usuario, rol=rol)["permitido"])

    def test_qr_privado_sigue_siendo_solo_del_dueno_aunque_este_publicado(self):
        self._privado()
        lote = self._lote(publicado=True)
        for rol in ("ADMINISTRADOR", "COMPRADOR", "PRODUCTOR"):
            with self.subTest(rol=rol):
                self.assertEqual(evaluar_acceso_lote(lote, str(uuid.uuid4()), rol=rol)["status"], 403)
        self.assertEqual(evaluar_acceso_lote(lote, str(self.productor_id), rol="PRODUCTOR")["status"], 200)

    def test_por_la_web_un_comprador_no_ve_un_lote_no_publicado(self):
        self._lote(publicado=False)
        _iniciar_sesion_comprador(self.client)
        urls = self._urls_publicas()
        for clave in ("web_ficha_codigo", "web_qr", "web_publica", "api_ficha_codigo", "api_qr", "api_lote"):
            with self.subTest(ruta=clave):
                self.assertEqual(self.client.get(urls[clave]).status_code, 403)

    def test_por_la_web_otro_productor_no_ve_un_lote_no_publicado_pero_el_dueno_si(self):
        self._lote(publicado=False)
        urls = self._urls_publicas()
        _iniciar_sesion_productor(self.client, usuario_id=self.otro_productor_id)
        self.assertEqual(self.client.get(urls["web_ficha_codigo"]).status_code, 403)
        self.client.logout()
        _iniciar_sesion_productor(self.client, usuario_id=self.productor_id)
        self.assertEqual(self.client.get(urls["web_ficha_codigo"]).status_code, 200)

    def test_el_administrador_y_la_asociacion_afiliada_ven_la_ficha_por_la_web(self):
        self._lote(publicado=False)
        asociacion = uuid.uuid4()
        AfiliacionAsociacion.objects.create(asociacion_id=asociacion, productor_id=self.productor_id)
        urls = self._urls_publicas()
        _iniciar_sesion_con_rol(self.client, "ASOCIACION", usuario_id=asociacion)
        self.assertEqual(self.client.get(urls["web_ficha_codigo"]).status_code, 200)
        self.client.logout()
        _iniciar_sesion_con_rol(self.client, "ADMINISTRADOR", usuario_id=uuid.uuid4())
        self.assertEqual(self.client.get(urls["web_ficha_codigo"]).status_code, 200)


class QRExigeSesionYRedirigeLoginTests(_EntornoLoteQR):
    """
    Al escanear una ruta QR sin sesión iniciada, incluso en lotes publicados en el catálogo,
    el visitante es redirigido al login con `?next=` y no ve la trazabilidad.
    """

    def _rutas_qr(self):
        qr = Lote.objects.get(pk=self.lote.pk).identificador_qr
        return (
            reverse("trazabilidad_lote_publica_root", kwargs={"codigo": self.lote.codigo}),
            reverse("trazabilidad_lote_publica", kwargs={"codigo": self.lote.codigo}),
            reverse("trazabilidad_qr_publica_root", kwargs={"identificador": qr}),
            reverse("trazabilidad_qr_web", kwargs={"identificador": qr}),
            reverse("escanear_qr_web_directo", kwargs={"identificador": qr}),
        )

    def test_escaneo_qr_sin_sesion_redirige_a_login_sin_exponer_trazabilidad(self):
        for url in self._rutas_qr():
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 302)
                self.assertTrue(resp.url.startswith(f"{reverse('login')}?next="))
                self.assertNotIn("Finca Segura", resp.content.decode("utf-8", "ignore"))

    def test_ficha_desde_catalogo_sigue_accesible_sin_sesion_si_esta_publicado(self):
        url_catalogo = reverse("lote_ficha_digital_web", kwargs={"codigo": self.lote.codigo})
        resp = self.client.get(url_catalogo)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, self.lote.codigo)

    def test_escaneo_qr_con_sesion_muestra_trazabilidad_o_403_segun_reglas(self):
        _iniciar_sesion_comprador(self.client)
        for url in self._rutas_qr():
            with self.subTest(publicado=True, url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 200)
                self.assertContains(resp, self.lote.codigo)

        Lote.objects.filter(pk=self.lote.pk).update(publicado_en_catalogo=False)
        for url in self._rutas_qr():
            with self.subTest(publicado=False, url=url):
                self.assertEqual(self.client.get(url).status_code, 403)

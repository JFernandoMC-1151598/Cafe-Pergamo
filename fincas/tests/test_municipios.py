"""Pruebas unitarias del catálogo y administración de Municipios."""

import json
import uuid

from decimal import Decimal
from unittest.mock import patch
from django.contrib.auth.models import User
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError
from django.db.models.deletion import ProtectedError
from django.http import (
    HttpResponse,
    JsonResponse,
)
from django.test import (
    Client,
    RequestFactory,
    SimpleTestCase,
    TestCase,
)
from django.urls import reverse
from rest_framework_simplejwt.tokens import AccessToken
from fincas.forms import (
    FincaModelForm,
    MunicipioForm,
)
from fincas.models import (
    Finca,
    Municipio,
)


class MunicipioModelTests(TestCase):
    """Pruebas del modelo Municipio (catálogo administrable de municipios)."""

    def test_creacion_basica_usa_departamento_por_defecto(self):
        municipio = Municipio.objects.create(codigo="TEST_PAMPLONA_MOD", nombre="Pamplona (prueba)")
        self.assertEqual(municipio.departamento, "Norte de Santander")
        self.assertTrue(municipio.activo)

    def test_codigo_unico_en_el_catalogo(self):
        Municipio.objects.create(codigo="TEST_CUCUTA_UNICO", nombre="Cúcuta (prueba)")
        with self.assertRaises(IntegrityError):
            Municipio.objects.create(codigo="TEST_CUCUTA_UNICO", nombre="Cúcuta (duplicado)")


class TestScrum114ModeloCatalogoMunicipios(TestCase):
    """
    Subtarea: SCRUM-114 / HU09-ST5: Diseñar el modelo de datos del catálogo de municipios.
    DoD:
    - Modelo Municipio con nombre, departamento y booleano activo=True.
    - Auditoría básica (creado_en y actualizado_en).
    - Soporte para inactivación lógica (activo=False).
    - Normalización y generación por defecto de código identificador.
    """

    def setUp(self):
        Municipio.objects.all().delete()

    def test_dod_municipio_con_nombre_departamento_y_activo_true_por_defecto(self):
        """DoD: Municipio con nombre, departamento y booleano activo=True."""
        muni = Municipio.objects.create(
            nombre="Toledo",
            departamento="Norte de Santander",
        )
        self.assertEqual(muni.nombre, "Toledo")
        self.assertEqual(muni.departamento, "Norte de Santander")
        self.assertTrue(muni.activo)
        self.assertIsNotNone(muni.creado_en)
        self.assertIsNotNone(muni.actualizado_en)

    def test_municipio_departamento_usa_valor_por_defecto(self):
        """El departamento por defecto debe ser 'Norte de Santander'."""
        muni = Municipio.objects.create(nombre="Salazar")
        self.assertEqual(muni.departamento, "Norte de Santander")
        self.assertTrue(muni.activo)

    def test_municipio_permite_inactivacion_logica(self):
        """El campo activo permite inactivación lógica sin borrar el registro."""
        muni = Municipio.objects.create(nombre="Bochalema", activo=False)
        self.assertFalse(muni.activo)
        # Sigue existiendo en la base de datos (inactivación lógica)
        self.assertTrue(Municipio.objects.filter(nombre="Bochalema").exists())

    def test_municipio_auditoria_actualizado_en_cambia_al_modificar(self):
        """El campo actualizado_en se actualiza automáticamente al modificar el modelo."""
        muni = Municipio.objects.create(nombre="Arboledas")
        fecha_creacion = muni.actualizado_en
        muni.nombre = "Arboledas Modificado"
        muni.save()
        muni.refresh_from_db()
        self.assertGreaterEqual(muni.actualizado_en, fecha_creacion)

    def test_municipio_genera_codigo_automatico_si_no_se_provee(self):
        """Si no se ingresa un código, se autogenera a partir del nombre."""
        muni = Municipio.objects.create(nombre="San Cayetano")
        self.assertEqual(muni.codigo, "SAN_CAYETANO")

    def test_municipio_str_incluye_nombre_departamento_y_estado(self):
        """El método __str__ muestra el nombre, departamento y si está Activo/Inactivo."""
        muni_activo = Municipio.objects.create(nombre="Lourdes", activo=True)
        self.assertIn("Lourdes", str(muni_activo))
        self.assertIn("Activo", str(muni_activo))

        muni_inactivo = Municipio.objects.create(nombre="Gramalote", activo=False)
        self.assertIn("Gramalote", str(muni_inactivo))
        self.assertIn("Inactivo", str(muni_inactivo))


class TestScrum117PrepararDatosInicialesMunicipios(TestCase):
    """
    Subtarea: SCRUM-117 / HU09-ST7: Preparar datos iniciales del catálogo de municipios.
    DoD: Fixture o comando de carga inicial con los municipios cafeteros de Norte de Santander.
    """

    def setUp(self):
        Municipio.objects.all().delete()

    def test_comando_cargar_municipios_inserta_40_municipios(self):
        """El comando de gestión inserta los 40 municipios de Norte de Santander."""
        Municipio.objects.all().delete()
        call_command("cargar_municipios")
        self.assertEqual(Municipio.objects.count(), 40)
        self.assertTrue(all(m.departamento == "Norte de Santander" for m in Municipio.objects.all()))
        self.assertTrue(all(m.activo for m in Municipio.objects.all()))

    def test_comando_cargar_municipios_es_idempotente(self):
        """Ejecutar el comando dos veces consecutivas no duplica municipios."""
        call_command("cargar_municipios")
        conteo_inicial = Municipio.objects.count()
        call_command("cargar_municipios")
        self.assertEqual(Municipio.objects.count(), conteo_inicial)

    def test_comando_reactivar_municipio_inactivado(self):
        """Con la bandera --reactivar, se activan los municipios previamente inactivados."""
        call_command("cargar_municipios")
        toledo = Municipio.objects.get(nombre="Toledo")
        toledo.activo = False
        toledo.save()
        self.assertFalse(Municipio.objects.get(nombre="Toledo").activo)

        call_command("cargar_municipios", reactivar=True)
        toledo.refresh_from_db()
        self.assertTrue(toledo.activo)

    def test_fixture_municipios_norte_de_santander_carga_exitosamente(self):
        """El fixture JSON de Django carga los 40 municipios canónicos."""
        Municipio.objects.all().delete()
        call_command("loaddata", "municipios_norte_de_santander")
        self.assertEqual(Municipio.objects.count(), 40)

    def test_municipios_cafeteros_clave_presentes_con_codigo_dane(self):
        """Verifica que municipios de tradición cafetera tienen sus códigos DANE correctos."""
        call_command("cargar_municipios")
        municipios_clave = {
            "Toledo": "54820",
            "Labateca": "54377",
            "Arboledas": "54051",
            "Salazar de Las Palmas": "54660",
            "Pamplona": "54518",
            "Convención": "54206",
            "Bochalema": "54099",
            "Lourdes": "54418",
            "Gramalote": "54313",
            "Cúcuta": "54001",
        }
        for nombre, codigo in municipios_clave.items():
            muni = Municipio.objects.filter(nombre=nombre).first()
            self.assertIsNotNone(muni, f"El municipio {nombre} no fue encontrado en el catálogo.")
            self.assertEqual(muni.codigo, codigo)
            self.assertTrue(muni.activo)


class TestScrum115ValidacionesCatalogoMunicipios(TestCase):
    """
    Subtarea: SCRUM-115 / HU09-ST6: Agregar validaciones y reglas de negocio del catálogo.
    DoD: Bloqueo de nombres de municipios duplicados en el mismo departamento.
    """

    def setUp(self):
        Municipio.objects.all().delete()
        self.municipio_base = Municipio.objects.create(
            codigo="54518",
            nombre="Pamplona",
            departamento="Norte de Santander",
            activo=True,
        )

    def test_dod_bloqueo_nombres_duplicados_mismo_departamento_clean(self):
        """DoD: Rechaza la creación de un municipio con el mismo nombre y departamento en clean()."""
        muni_duplicado = Municipio(
            codigo="54999",
            nombre="Pamplona",
            departamento="Norte de Santander",
        )
        with self.assertRaises(ValidationError) as ctx:
            muni_duplicado.clean()

        self.assertIn("nombre", ctx.exception.message_dict)
        self.assertIn("Ya existe un municipio con el nombre 'Pamplona'", ctx.exception.message_dict["nombre"][0])

    def test_bloqueo_nombres_duplicados_case_insensitive_y_espacios(self):
        """Bloquea nombres duplicados sin importar mayúsculas/minúsculas ni espacios iniciales/finales."""
        muni_duplicado = Municipio(
            codigo="54998",
            nombre="   pamplona   ",
            departamento="norte de santander",
        )
        with self.assertRaises(ValidationError) as ctx:
            muni_duplicado.clean()

        self.assertIn("nombre", ctx.exception.message_dict)

    def test_permite_mismo_nombre_en_distintos_departamentos(self):
        """Permite que un municipio tenga el mismo nombre si pertenece a otro departamento."""
        muni_otro_departamento = Municipio.objects.create(
            codigo="68518",
            nombre="Pamplona",
            departamento="Santander",
        )
        self.assertEqual(muni_otro_departamento.nombre, "Pamplona")
        self.assertEqual(muni_otro_departamento.departamento, "Santander")

    def test_bloqueo_duplicados_nivel_base_de_datos_integrity_error(self):
        """Verifica que el constraint de base de datos lanza IntegrityError ante duplicados."""
        with self.assertRaises(IntegrityError):
            Municipio.objects.bulk_create([
                Municipio(
                    codigo="54997",
                    nombre="Pamplona",
                    departamento="Norte de Santander",
                )
            ])

    def test_nombre_municipio_es_obligatorio_y_no_vacio(self):
        """El nombre del municipio no puede ser nulo, vacío ni consistir solo en espacios."""
        muni_vacio = Municipio(nombre="   ", departamento="Norte de Santander")
        with self.assertRaises(ValidationError) as ctx:
            muni_vacio.clean()
        self.assertIn("nombre", ctx.exception.message_dict)

    def test_departamento_es_obligatorio_y_no_vacio(self):
        """El departamento no puede ser nulo, vacío ni consistir solo en espacios."""
        muni_dep_vacio = Municipio(nombre="Toledo", departamento="   ")
        with self.assertRaises(ValidationError) as ctx:
            muni_dep_vacio.clean()
        self.assertIn("departamento", ctx.exception.message_dict)

    def test_municipio_form_rechaza_duplicados_con_mensaje_amigable(self):
        """MunicipioForm valida y rechaza duplicados en el mismo departamento con mensaje amigable."""
        form = MunicipioForm(data={
            "codigo": "54519",
            "nombre": "Pamplona",
            "departamento": "Norte de Santander",
            "activo": True,
        })
        self.assertFalse(form.is_valid())
        self.assertIn("nombre", form.errors)
        self.assertIn("Ya existe un municipio con el nombre", form.errors["nombre"][0])

    def test_municipio_form_acepta_municipio_nuevo_valido(self):
        """MunicipioForm acepta un municipio nuevo que no esté duplicado."""
        form = MunicipioForm(data={
            "codigo": "54820",
            "nombre": "Toledo",
            "departamento": "Norte de Santander",
            "activo": True,
        })
        self.assertTrue(form.is_valid(), f"Errores encontrados: {form.errors}")
        muni = form.save()
        self.assertEqual(muni.nombre, "Toledo")

    def test_municipio_en_uso_puede_inactivarse_logicamente_manteniendo_integridad(self):
        """
        Regla de negocio: si un municipio tiene fincas asociadas,
        puede inactivarse lógicamente (activo=False) sin perder la relación histórica.
        """
        finca = Finca.objects.create(
            nombre="Finca Los Alpes",
            productor_id=uuid.uuid4(),
            municipio=self.municipio_base,
        )
        self.assertTrue(self.municipio_base.tiene_fincas_asociadas)
        self.assertEqual(self.municipio_base.total_fincas_asociadas, 1)

        # Inactivación lógica del municipio
        self.municipio_base.activo = False
        self.municipio_base.save()

        self.municipio_base.refresh_from_db()
        finca.refresh_from_db()
        self.assertFalse(self.municipio_base.activo)
        self.assertEqual(finca.municipio, self.municipio_base)
        self.assertTrue(self.municipio_base.tiene_fincas_asociadas)


class TestScrum116PermisosCatalogoMunicipios(SimpleTestCase):
    """
    Subtarea: SCRUM-116 / HU09-ST8: Configurar permisos para la gestión del catálogo (RBAC).

    Criterios de Aceptación (DoD):
    1. Restricción exclusiva de gestión (crear, editar, inactivar) a roles autorizados:
       - ADMINISTRADOR
       - ASOCIACION
    2. Bloqueo de acceso (403 Forbidden o redirección al login según corresponda) a:
       - PRODUCTOR
       - COMPRADOR
       - OPERARIO_CAMPO
       - CONSULTA_PUBLICA
       - Usuarios no autenticados (anónimos)
    3. Soporte para vistas basadas en sesión web y endpoints API REST (fail-closed).
    """

    def setUp(self):
        self.rf = RequestFactory()

    def _crear_request_web(self, autenticado: bool = True, rol: str = "", path: str = "/fincas/municipios/"):
        request = self.rf.get(path)
        request.user = type(
            "UserMock",
            (),
            {"is_authenticated": autenticado, "is_superuser": False, "username": "test_user"},
        )()
        request.session = {"rol": rol} if rol else {}
        request._messages = FallbackStorage(request)
        return request

    # -------------------------------------------------------------------------
    # 1. Pruebas directas de rol_puede_administrar_catalogos
    # -------------------------------------------------------------------------

    @patch("fincas.permissions.usuario_tiene_permiso")
    def test_roles_autorizados_pueden_administrar_catalogos(self, mock_tiene_permiso):
        """Los roles ADMINISTRADOR y ASOCIACION tienen permiso concedido en la matriz."""
        from fincas.permissions import rol_puede_administrar_catalogos

        mock_tiene_permiso.side_effect = lambda rol, perms: rol in ("ADMINISTRADOR", "ASOCIACION")

        self.assertTrue(rol_puede_administrar_catalogos("ADMINISTRADOR"))
        self.assertTrue(rol_puede_administrar_catalogos("ASOCIACION"))

    @patch("fincas.permissions.usuario_tiene_permiso")
    def test_roles_no_autorizados_son_rechazados(self, mock_tiene_permiso):
        """Roles como PRODUCTOR, COMPRADOR, OPERARIO_CAMPO o CONSULTA_PUBLICA no pueden administrar catálogos."""
        from fincas.permissions import rol_puede_administrar_catalogos

        mock_tiene_permiso.side_effect = lambda rol, perms: rol in ("ADMINISTRADOR", "ASOCIACION")

        roles_denegados = ["PRODUCTOR", "COMPRADOR", "OPERARIO_CAMPO", "CONSULTA_PUBLICA", "INVITADO"]
        for rol in roles_denegados:
            with self.subTest(rol=rol):
                self.assertFalse(rol_puede_administrar_catalogos(rol))

    def test_rol_vacio_o_nulo_devuelve_false(self):
        """Si el rol es None o string vacío, la verificación es fail-closed."""
        from fincas.permissions import rol_puede_administrar_catalogos

        self.assertFalse(rol_puede_administrar_catalogos(""))
        self.assertFalse(rol_puede_administrar_catalogos(None))

    # -------------------------------------------------------------------------
    # 2. Pruebas del decorador web de sesión (permiso_administrar_catalogo_sesion)
    # -------------------------------------------------------------------------

    def test_sesion_no_autenticada_redirige_a_login(self):
        """Un usuario sin iniciar sesión es redirigido al login con el parámetro ?next=."""
        from fincas.permissions import permiso_administrar_catalogo_sesion

        @permiso_administrar_catalogo_sesion
        def dummy_vista(request):
            return HttpResponse("OK")

        req = self._crear_request_web(autenticado=False, path="/fincas/municipios/crear/")
        resp = dummy_vista(req)

        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("login"), resp.url)
        self.assertIn("next=/fincas/municipios/crear/", resp.url)

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    def test_sesion_con_rol_autorizado_accede_exitosamente(self, _mock_perm):
        """Una sesión con rol autorizado ejecuta la vista normalmente (HTTP 200)."""
        from fincas.permissions import permiso_administrar_catalogo_sesion

        @permiso_administrar_catalogo_sesion
        def dummy_vista(request):
            return HttpResponse("Vista permitida")

        for rol in ("ADMINISTRADOR", "ASOCIACION"):
            with self.subTest(rol=rol):
                req = self._crear_request_web(autenticado=True, rol=rol)
                resp = dummy_vista(req)
                self.assertEqual(resp.status_code, 200)
                self.assertEqual(resp.content.decode(), "Vista permitida")

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=False)
    def test_sesion_con_rol_no_autorizado_recibe_403_forbidden(self, _mock_perm):
        """Un rol no autorizado (ej. Productor) recibe 403 Forbidden por defecto."""
        from fincas.permissions import permiso_administrar_catalogo_sesion

        @permiso_administrar_catalogo_sesion
        def dummy_vista(request):
            return HttpResponse("No debería verse")

        for rol in ("PRODUCTOR", "COMPRADOR", "OPERARIO_CAMPO", "CONSULTA_PUBLICA"):
            with self.subTest(rol=rol):
                req = self._crear_request_web(autenticado=True, rol=rol)
                resp = dummy_vista(req)
                self.assertEqual(resp.status_code, 403)
                self.assertIn("No tiene permiso para acceder a esta sección.", resp.content.decode())

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=False)
    def test_sesion_con_forbidden_false_redirige_a_home(self, _mock_perm):
        """Si forbidden_on_denied=False, redirige a 'home' con mensaje flash de error."""
        from fincas.permissions import permiso_administrar_catalogo_sesion

        @permiso_administrar_catalogo_sesion(forbidden_on_denied=False)
        def dummy_vista(request):
            return HttpResponse("OK")

        req = self._crear_request_web(autenticado=True, rol="PRODUCTOR")
        resp = dummy_vista(req)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, reverse("home"))

    # -------------------------------------------------------------------------
    # 3. Pruebas de helper request_puede_administrar_catalogos
    # -------------------------------------------------------------------------

    @patch("fincas.permissions.rol_puede_administrar_catalogos")
    def test_request_puede_administrar_catalogos_con_superuser(self, mock_rol):
        """Superusuario de Django tiene acceso garantizado."""
        from fincas.permissions import request_puede_administrar_catalogos

        req = self._crear_request_web(autenticado=True)
        req.user.is_superuser = True
        self.assertTrue(request_puede_administrar_catalogos(req))

    @patch("fincas.permissions.rol_puede_administrar_catalogos", return_value=True)
    def test_request_puede_administrar_catalogos_con_rol_sesion(self, mock_rol):
        """Request con rol válido en sesión retorna True."""
        from fincas.permissions import request_puede_administrar_catalogos

        req = self._crear_request_web(autenticado=True, rol="ASOCIACION")
        self.assertTrue(request_puede_administrar_catalogos(req))

    def test_request_puede_administrar_catalogos_con_request_nula_o_anonima(self):
        """Request nula o sin usuario autenticado devuelve False."""
        from fincas.permissions import request_puede_administrar_catalogos

        self.assertFalse(request_puede_administrar_catalogos(None))
        req = self._crear_request_web(autenticado=False)
        self.assertFalse(request_puede_administrar_catalogos(req))

    # -------------------------------------------------------------------------
    # 4. Pruebas de DRF Permission Class (TienePermisoAdministrarCatalogo)
    # -------------------------------------------------------------------------

    @patch("fincas.permissions.rol_puede_administrar_catalogos")
    def test_tiene_permiso_drf_concede_a_token_con_rol_autorizado(self, mock_rol_check):
        """TienePermisoAdministrarCatalogo concede si el token JWT contiene un rol válido."""
        from fincas.permissions import TienePermisoAdministrarCatalogo

        mock_rol_check.return_value = True
        import json
        perm = TienePermisoAdministrarCatalogo()

        request = self.rf.get("/fincas/api/municipios/")
        request.auth = {"role_code": "ASOCIACION"}
        view = type("ViewMock", (), {})()

        self.assertTrue(perm.has_permission(request, view))
        mock_rol_check.assert_called_with("ASOCIACION")

    @patch("fincas.permissions.rol_puede_administrar_catalogos")
    def test_tiene_permiso_drf_deniega_a_token_con_rol_no_autorizado(self, mock_rol_check):
        """TienePermisoAdministrarCatalogo deniega si el token tiene rol no autorizado."""
        from fincas.permissions import TienePermisoAdministrarCatalogo

        mock_rol_check.return_value = False
        perm = TienePermisoAdministrarCatalogo()

        request = self.rf.get("/fincas/api/municipios/")
        request.auth = {"role_code": "PRODUCTOR"}
        view = type("ViewMock", (), {})()

        self.assertFalse(perm.has_permission(request, view))

    def test_tiene_permiso_drf_deniega_sin_token(self):
        """TienePermisoAdministrarCatalogo deniega peticiones sin token JWT."""
        from fincas.permissions import TienePermisoAdministrarCatalogo

        perm = TienePermisoAdministrarCatalogo()
        request = self.rf.get("/fincas/api/municipios/")
        request.auth = None
        view = type("ViewMock", (), {})()

        self.assertFalse(perm.has_permission(request, view))

    # -------------------------------------------------------------------------
    # 5. Pruebas del decorador API (permiso_administrar_catalogo_api)
    # -------------------------------------------------------------------------

    def test_decorador_api_rechaza_peticion_sin_token_con_401(self):
        """Endpoint de API rechaza peticiones sin token con HTTP 401."""
        import json
        from fincas.permissions import permiso_administrar_catalogo_api

        @permiso_administrar_catalogo_api
        def dummy_api(request):
            return JsonResponse({"status": "ok"})

        request = self.rf.post("/fincas/api/municipios/")
        response = dummy_api(request)

        self.assertEqual(response.status_code, 401)
        data = json.loads(response.content.decode("utf-8"))
        self.assertIn("error", data)


class TestScrum112CrearMunicipioServicioYApi(TestCase):
    """
    Subtarea: SCRUM-112 / HU09-ST3: Implementar servicios y API para crear municipios.

    Criterios de Aceptación (DoD):
    1. Servicio de dominio `crear_municipio` que persiste municipios validando unicidad
       por departamento, nombres no vacíos y códigos sugeridos automáticos.
    2. Endpoint REST `POST /fincas/api/municipios/` protegido con RBAC:
       - 201 Created para roles autorizados (ASOCIACION, ADMINISTRADOR).
       - 401 Unauthorized para peticiones anónimas sin token.
       - 403 Forbidden para roles no autorizados (PRODUCTOR, COMPRADOR, etc.).
       - 400 Bad Request ante duplicados en el mismo departamento o datos inválidos.
    3. Endpoint REST `GET /fincas/api/municipios/` para listar el catálogo con filtros (?q, ?departamento, ?activo).
    """

    def setUp(self):
        Municipio.objects.all().delete()
        self.client = Client()
        self.url_municipios = reverse("api_municipios_coleccion")
        self.municipio_existente = Municipio.objects.create(
            codigo="54001",
            nombre="Cúcuta",
            departamento="Norte de Santander",
            activo=True,
        )

    # -------------------------------------------------------------------------
    # 1. Pruebas de la Capa de Servicio (crear_municipio)
    # -------------------------------------------------------------------------

    def test_servicio_crear_municipio_con_datos_completos(self):
        """El servicio crea y persiste un municipio con todos los atributos válidos."""
        from fincas.services import crear_municipio

        muni = crear_municipio(
            nombre="Salazar de Las Palmas",
            departamento="Norte de Santander",
            codigo="54660",
            activo=True,
        )
        self.assertIsNotNone(muni.id)
        self.assertEqual(muni.nombre, "Salazar de Las Palmas")
        self.assertEqual(muni.codigo, "54660")
        self.assertTrue(muni.activo)
        self.assertEqual(muni.departamento, "Norte de Santander")

    def test_servicio_crear_municipio_genera_codigo_sugerido_si_se_omite(self):
        """Si no se proporciona código, el servicio genera uno sugerido no nulo y único."""
        from fincas.services import crear_municipio

        muni = crear_municipio(
            nombre="Gramalote",
            departamento="Norte de Santander",
        )
        self.assertIsNotNone(muni.codigo)
        self.assertTrue(muni.codigo.startswith("NDS-") or muni.codigo.startswith("NOR-"))
        self.assertIn("GRAMALOTE", muni.codigo)
        self.assertEqual(muni.nombre, "Gramalote")

    def test_servicio_crear_municipio_rechaza_nombre_vacio(self):
        """El servicio valida y rechaza nombres nulos o consistentes en solo espacios."""
        from fincas.services import crear_municipio

        with self.assertRaises(ValidationError) as ctx:
            crear_municipio(nombre="   ", departamento="Norte de Santander")
        self.assertIn("nombre", ctx.exception.message_dict)

    def test_servicio_crear_municipio_rechaza_departamento_vacio(self):
        """El servicio valida y rechaza departamentos vacíos."""
        from fincas.services import crear_municipio

        with self.assertRaises(ValidationError) as ctx:
            crear_municipio(nombre="Pamplonita", departamento="   ")
        self.assertIn("departamento", ctx.exception.message_dict)

    def test_servicio_crear_municipio_bloquea_duplicados_mismo_departamento(self):
        """El servicio rechaza la creación si ya existe un municipio con el mismo nombre en el departamento."""
        from fincas.services import crear_municipio

        with self.assertRaises(ValidationError) as ctx:
            crear_municipio(nombre="  cúcuta  ", departamento="Norte de Santander")
        self.assertIn("nombre", ctx.exception.message_dict)

    def test_servicio_crear_municipio_permite_mismo_nombre_otro_departamento(self):
        """El servicio permite un municipio con el mismo nombre si pertenece a otro departamento."""
        from fincas.services import crear_municipio

        muni_valle = crear_municipio(
            nombre="Cúcuta",
            departamento="Valle del Cauca",
            codigo="76001",
        )
        self.assertEqual(muni_valle.nombre, "Cúcuta")
        self.assertEqual(muni_valle.departamento, "Valle del Cauca")

    # -------------------------------------------------------------------------
    # 2. Pruebas de la API REST - Listado y Filtros (GET)
    # -------------------------------------------------------------------------

    def test_api_get_municipios_lista_catalogo_exitosamente(self):
        """GET /fincas/api/municipios/ responde 200 OK con la lista de municipios."""
        response = self.client.get(self.url_municipios)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertIsInstance(data, list)
        nombres = [m["nombre"] for m in data]
        self.assertIn("Cúcuta", nombres)

    def test_api_get_municipios_filtra_por_busqueda_q(self):
        """GET /fincas/api/municipios/?q=cuc filtra por coincidencia parcial en nombre."""
        Municipio.objects.create(codigo="54820", nombre="Toledo", departamento="Norte de Santander")

        response = self.client.get(self.url_municipios, {"q": "cúc"})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        nombres = [m["nombre"] for m in data]
        self.assertIn("Cúcuta", nombres)
        self.assertNotIn("Toledo", nombres)

    def test_api_get_municipios_filtra_por_activo(self):
        """GET /fincas/api/municipios/?activo=false filtra correctamente por estado."""
        Municipio.objects.create(
            codigo="54999",
            nombre="Municipio Inactivo",
            departamento="Norte de Santander",
            activo=False,
        )
        resp_activos = self.client.get(self.url_municipios, {"activo": "true"})
        nombres_activos = [m["nombre"] for m in resp_activos.json()]
        self.assertNotIn("Municipio Inactivo", nombres_activos)

        resp_inactivos = self.client.get(self.url_municipios, {"activo": "false"})
        nombres_inactivos = [m["nombre"] for m in resp_inactivos.json()]
        self.assertIn("Municipio Inactivo", nombres_inactivos)

    # -------------------------------------------------------------------------
    # 3. Pruebas de la API REST - Creación y Control de Acceso RBAC (POST)
    # -------------------------------------------------------------------------

    def _auth_headers(self, user, role_code="ASOCIACION"):
        """Genera encabezados de autorización Bearer JWT con el role_code indicado."""
        from rest_framework_simplejwt.tokens import AccessToken
        token = AccessToken.for_user(user)
        token["role_code"] = role_code
        return {"HTTP_AUTHORIZATION": f"Bearer {str(token)}"}

    def test_api_post_sin_autenticacion_retorna_401(self):
        """Petición POST anónima sin token JWT es rechazada con HTTP 401."""
        response = self.client.post(
            self.url_municipios,
            {"nombre": "Arboledas", "departamento": "Norte de Santander"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)
        self.assertIn("error", response.json())

    @patch("fincas.views.rol_puede_administrar_catalogos", return_value=False)
    def test_api_post_con_rol_no_autorizado_retorna_403(self, _mock_rol):
        """Petición POST con rol sin permisos (ej. PRODUCTOR) es rechazada con HTTP 403."""
        user = User.objects.create_user(username="productor_user", password="Password123!")
        headers = self._auth_headers(user, role_code="PRODUCTOR")

        response = self.client.post(
            self.url_municipios,
            {"nombre": "Arboledas", "departamento": "Norte de Santander"},
            content_type="application/json",
            **headers,
        )
        self.assertEqual(response.status_code, 403)
        self.assertIn("error", response.json())

    @patch("fincas.views.rol_puede_administrar_catalogos", return_value=True)
    def test_api_post_con_rol_autorizado_crea_municipio_exitosamente_201(self, _mock_rol):
        """Petición POST con rol autorizado (ASOCIACION / ADMIN) crea el municipio y responde 201 Created."""
        user = User.objects.create_user(username="asociacion_user", password="Password123!")
        headers = self._auth_headers(user, role_code="ASOCIACION")

        payload = {
            "codigo": "54051",
            "nombre": "Arboledas",
            "departamento": "Norte de Santander",
            "activo": True,
        }
        response = self.client.post(
            self.url_municipios,
            payload,
            content_type="application/json",
            **headers,
        )
        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data["nombre"], "Arboledas")
        self.assertEqual(data["codigo"], "54051")
        self.assertTrue(data["activo"])
        self.assertIn("id", data)

        self.assertTrue(Municipio.objects.filter(nombre="Arboledas").exists())

    @patch("fincas.views.rol_puede_administrar_catalogos", return_value=True)
    def test_api_post_con_duplicado_mismo_departamento_retorna_400(self, _mock_rol):
        """Petición POST con nombre duplicado en el mismo departamento retorna HTTP 400 Bad Request."""
        user = User.objects.create_user(username="admin_user", password="Password123!")
        headers = self._auth_headers(user, role_code="ADMINISTRADOR")

        payload = {
            "nombre": "cúcuta",
            "departamento": "Norte de Santander",
        }
        response = self.client.post(
            self.url_municipios,
            payload,
            content_type="application/json",
            **headers,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("nombre", response.json())

    @patch("fincas.views.rol_puede_administrar_catalogos", return_value=True)
    def test_api_post_con_nombre_vacio_retorna_400(self, _mock_rol):
        """Petición POST con nombre vacío retorna HTTP 400 Bad Request."""
        user = User.objects.create_user(username="asoc_user2", password="Password123!")
        headers = self._auth_headers(user, role_code="ASOCIACION")

        payload = {
            "nombre": "   ",
            "departamento": "Norte de Santander",
        }
        response = self.client.post(
            self.url_municipios,
            payload,
            content_type="application/json",
            **headers,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("nombre", response.json())


class TestScrum110EditarMunicipioServicioYApi(TestCase):
    """
    Subtarea: SCRUM-110 / HU09-ST1: Implementar servicios y API para editar municipios.

    Criterios de Aceptación (DoD):
    1. Servicio de dominio `editar_municipio`:
       - Permite actualizar nombre, departamento, código y estado activo.
       - Permite guardar cambios manteniendo el mismo nombre (sin auto-bloqueo por unicidad).
       - Bloquea duplicados si el nuevo nombre colisiona con otro municipio en el mismo departamento.
       - Valida que nombre o departamento no queden vacíos.
    2. Endpoint REST `GET /fincas/api/municipios/<pk>/`:
       - Retorna 200 OK con los datos del municipio.
       - Retorna 404 Not Found si no existe.
    3. Endpoint REST `PUT / PATCH /fincas/api/municipios/<pk>/`:
       - Retorna 200 OK y datos actualizados para roles autorizados (ASOCIACION / ADMINISTRADOR).
       - Retorna 401 Unauthorized para peticiones anónimas sin token.
       - Retorna 403 Forbidden para roles no autorizados (PRODUCTOR, COMPRADOR, etc.).
       - Retorna 400 Bad Request ante duplicados en el mismo departamento o datos inválidos.
       - Retorna 404 Not Found si el ID no existe.
    """

    def setUp(self):
        Municipio.objects.all().delete()
        self.client = Client()
        self.muni_pamplona = Municipio.objects.create(
            codigo="54518",
            nombre="Pamplona",
            departamento="Norte de Santander",
            activo=True,
        )
        self.muni_cucuta = Municipio.objects.create(
            codigo="54001",
            nombre="Cúcuta",
            departamento="Norte de Santander",
            activo=True,
        )
        self.url_detalle = reverse("api_municipio_detalle", kwargs={"pk": self.muni_pamplona.pk})

    def _auth_headers(self, user, role_code="ASOCIACION"):
        """Genera encabezados de autorización Bearer JWT con el role_code indicado."""
        from rest_framework_simplejwt.tokens import AccessToken
        token = AccessToken.for_user(user)
        token["role_code"] = role_code
        return {"HTTP_AUTHORIZATION": f"Bearer {str(token)}"}

    # -------------------------------------------------------------------------
    # 1. Pruebas de la Capa de Servicio (editar_municipio)
    # -------------------------------------------------------------------------

    def test_servicio_editar_municipio_actualiza_campos_exitosamente(self):
        """El servicio actualiza el nombre y código correctamente."""
        from fincas.services import editar_municipio

        muni_editado = editar_municipio(
            self.muni_pamplona,
            nombre="Nueva Pamplona",
            codigo="54519",
        )
        self.assertEqual(muni_editado.nombre, "Nueva Pamplona")
        self.assertEqual(muni_editado.codigo, "54519")

        self.muni_pamplona.refresh_from_db()
        self.assertEqual(self.muni_pamplona.nombre, "Nueva Pamplona")
        self.assertEqual(self.muni_pamplona.codigo, "54519")

    def test_servicio_editar_municipio_por_id_exitoso(self):
        """El servicio acepta tanto una instancia de modelo como un ID numérico."""
        from fincas.services import editar_municipio

        muni_editado = editar_municipio(
            self.muni_pamplona.pk,
            activo=False,
        )
        self.assertFalse(muni_editado.activo)
        self.muni_pamplona.refresh_from_db()
        self.assertFalse(self.muni_pamplona.activo)

    def test_servicio_editar_municipio_permite_mantener_el_mismo_nombre(self):
        """No debe bloquearse a sí mismo cuando se guardan cambios manteniendo el mismo nombre."""
        from fincas.services import editar_municipio

        muni_editado = editar_municipio(
            self.muni_pamplona,
            nombre="Pamplona",
            activo=True,
        )
        self.assertEqual(muni_editado.nombre, "Pamplona")

    def test_servicio_editar_municipio_bloquea_duplicado_con_otro_municipio(self):
        """Rechaza la edición si el nuevo nombre ya pertenece a otro municipio en el departamento."""
        from fincas.services import editar_municipio

        with self.assertRaises(ValidationError) as ctx:
            editar_municipio(self.muni_pamplona, nombre="Cúcuta")
        self.assertIn("nombre", ctx.exception.message_dict)

    def test_servicio_editar_municipio_rechaza_nombre_vacio(self):
        """El servicio rechaza la actualización con nombre vacío."""
        from fincas.services import editar_municipio

        with self.assertRaises(ValidationError) as ctx:
            editar_municipio(self.muni_pamplona, nombre="   ")
        self.assertIn("nombre", ctx.exception.message_dict)

    def test_servicio_editar_municipio_inexistente_lanza_error(self):
        """El servicio lanza ValidationError si el ID no corresponde a ningún municipio."""
        from fincas.services import editar_municipio

        with self.assertRaises(ValidationError):
            editar_municipio(99999, nombre="Inexistente")

    # -------------------------------------------------------------------------
    # 2. Pruebas de la API REST - Consulta de Detalle (GET)
    # -------------------------------------------------------------------------

    def test_api_get_detalle_municipio_existente_retorna_200(self):
        """GET /fincas/api/municipios/<pk>/ retorna 200 OK con la información completa."""
        response = self.client.get(self.url_detalle)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["id"], self.muni_pamplona.id)
        self.assertEqual(data["nombre"], "Pamplona")
        self.assertEqual(data["codigo"], "54518")

    def test_api_get_detalle_municipio_inexistente_retorna_404(self):
        """GET /fincas/api/municipios/99999/ retorna 404 Not Found."""
        url_inexistente = reverse("api_municipio_detalle", kwargs={"pk": 99999})
        response = self.client.get(url_inexistente)
        self.assertEqual(response.status_code, 404)
        self.assertIn("error", response.json())

    # -------------------------------------------------------------------------
    # 3. Pruebas de la API REST - Edición y Control RBAC (PUT / PATCH)
    # -------------------------------------------------------------------------

    def test_api_patch_sin_autenticacion_retorna_401(self):
        """Petición PATCH anónima sin token retorna HTTP 401 Unauthorized."""
        response = self.client.patch(
            self.url_detalle,
            {"nombre": "Pamplona Renombrada"},
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 401)
        self.assertIn("error", response.json())

    @patch("fincas.views.rol_puede_administrar_catalogos", return_value=False)
    def test_api_patch_con_rol_no_autorizado_retorna_403(self, _mock_rol):
        """Petición PATCH con rol no autorizado (ej. PRODUCTOR) retorna HTTP 403 Forbidden."""
        user = User.objects.create_user(username="productor_edit", password="Password123!")
        headers = self._auth_headers(user, role_code="PRODUCTOR")

        response = self.client.patch(
            self.url_detalle,
            {"nombre": "Pamplona Renombrada"},
            content_type="application/json",
            **headers,
        )
        self.assertEqual(response.status_code, 403)
        self.assertIn("error", response.json())

    @patch("fincas.views.rol_puede_administrar_catalogos", return_value=True)
    def test_api_patch_con_rol_autorizado_actualiza_exitosamente_200(self, _mock_rol):
        """Petición PATCH con rol autorizado (ASOCIACION / ADMIN) actualiza y retorna 200 OK."""
        user = User.objects.create_user(username="asoc_edit", password="Password123!")
        headers = self._auth_headers(user, role_code="ASOCIACION")

        response = self.client.patch(
            self.url_detalle,
            {"nombre": "Pamplona Alta", "codigo": "54519"},
            content_type="application/json",
            **headers,
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["nombre"], "Pamplona Alta")
        self.assertEqual(data["codigo"], "54519")

        self.muni_pamplona.refresh_from_db()
        self.assertEqual(self.muni_pamplona.nombre, "Pamplona Alta")
        self.assertEqual(self.muni_pamplona.codigo, "54519")

    @patch("fincas.views.rol_puede_administrar_catalogos", return_value=True)
    def test_api_put_con_rol_autorizado_actualiza_todos_los_campos_200(self, _mock_rol):
        """Petición PUT con rol autorizado actualiza el municipio completo."""
        user = User.objects.create_user(username="admin_edit", password="Password123!")
        headers = self._auth_headers(user, role_code="ADMINISTRADOR")

        payload = {
            "codigo": "54520",
            "nombre": "Ciudad Mitrada",
            "departamento": "Norte de Santander",
            "activo": False,
        }
        response = self.client.put(
            self.url_detalle,
            payload,
            content_type="application/json",
            **headers,
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["nombre"], "Ciudad Mitrada")
        self.assertFalse(data["activo"])

        self.muni_pamplona.refresh_from_db()
        self.assertEqual(self.muni_pamplona.nombre, "Ciudad Mitrada")
        self.assertFalse(self.muni_pamplona.activo)

    @patch("fincas.views.rol_puede_administrar_catalogos", return_value=True)
    def test_api_patch_con_duplicado_mismo_departamento_retorna_400(self, _mock_rol):
        """Petición PATCH intentando renombrar al nombre de otro municipio existente retorna HTTP 400."""
        user = User.objects.create_user(username="asoc_edit2", password="Password123!")
        headers = self._auth_headers(user, role_code="ASOCIACION")

        response = self.client.patch(
            self.url_detalle,
            {"nombre": "cúcuta"},
            content_type="application/json",
            **headers,
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("nombre", response.json())

    @patch("fincas.views.rol_puede_administrar_catalogos", return_value=True)
    def test_api_patch_inexistente_retorna_404(self, _mock_rol):
        """Petición PATCH hacia un ID inexistente retorna HTTP 404 Not Found."""
        user = User.objects.create_user(username="asoc_edit3", password="Password123!")
        headers = self._auth_headers(user, role_code="ASOCIACION")

        url_inexistente = reverse("api_municipio_detalle", kwargs={"pk": 88888})
        response = self.client.patch(
            url_inexistente,
            {"nombre": "No Existe"},
            content_type="application/json",
            **headers,
        )
        self.assertEqual(response.status_code, 404)


class TestScrum113InactivacionLogicaMunicipios(TestCase):
    """
    Subtarea: SCRUM-113 / HU09-ST4: Implementar inactivación lógica de municipios.

    Criterios de Aceptación (DoD):
    1. Inactivación exclusivamente lógica (`activo = False`) que preserva la integridad
       referencial histórica con las fincas ya asociadas.
    2. Los municipios inactivos no pueden asignarse a nuevas fincas.
    3. Servicios de dominio: `inactivar_municipio`, `reactivar_municipio`, `toggle_estado_municipio`.
    4. Endpoints REST `POST /fincas/api/municipios/<pk>/inactivar/` y `/toggle-activo/` protegidos con RBAC:
       - 200 OK para roles autorizados (ASOCIACION, ADMINISTRADOR) con mensaje informativo.
       - 401 Unauthorized para peticiones anónimas.
       - 403 Forbidden para roles sin permisos (PRODUCTOR, COMPRADOR, etc.).
       - 404 Not Found si el municipio no existe.
    """

    def setUp(self):
        Municipio.objects.all().delete()
        self.client = Client()
        self.municipio = Municipio.objects.create(
            codigo="54820",
            nombre="Toledo",
            departamento="Norte de Santander",
            activo=True,
        )
        self.url_inactivar = reverse("api_municipio_inactivar", kwargs={"pk": self.municipio.pk})
        self.url_toggle = reverse("api_municipio_toggle_activo", kwargs={"pk": self.municipio.pk})

    def _auth_headers(self, user, role_code="ASOCIACION"):
        """Genera encabezados de autorización Bearer JWT con el role_code indicado."""
        from rest_framework_simplejwt.tokens import AccessToken
        token = AccessToken.for_user(user)
        token["role_code"] = role_code
        return {"HTTP_AUTHORIZATION": f"Bearer {str(token)}"}

    # -------------------------------------------------------------------------
    # 1. Pruebas de la Capa de Servicio
    # -------------------------------------------------------------------------

    def test_servicio_inactivar_municipio_preserva_fincas_asociadas(self):
        """Inactivar lógicamente un municipio con fincas no rompe la relación y genera mensaje explicativo."""
        from fincas.services import inactivar_municipio

        finca1 = Finca.objects.create(
            nombre="Finca Samaria",
            productor_id=uuid.uuid4(),
            municipio=self.municipio,
        )
        finca2 = Finca.objects.create(
            nombre="Finca La Vega",
            productor_id=uuid.uuid4(),
            municipio=self.municipio,
        )

        muni_inactivo, mensaje = inactivar_municipio(self.municipio)
        self.assertFalse(muni_inactivo.activo)
        self.assertIn("2 finca(s) histórica(s)", mensaje)

        self.municipio.refresh_from_db()
        finca1.refresh_from_db()
        finca2.refresh_from_db()

        self.assertFalse(self.municipio.activo)
        self.assertEqual(finca1.municipio, self.municipio)
        self.assertEqual(finca2.municipio, self.municipio)
        self.assertTrue(self.municipio.tiene_fincas_asociadas)

    def test_servicio_reactivar_municipio(self):
        """Reactivar un municipio previamente inactivo cambia activo a True."""
        from fincas.services import reactivar_municipio

        self.municipio.activo = False
        self.municipio.save()

        muni_activo, mensaje = reactivar_municipio(self.municipio)
        self.assertTrue(muni_activo.activo)
        self.assertIn("reactivado exitosamente", mensaje)

    def test_servicio_toggle_estado_municipio(self):
        """Alternar estado invierte de True a False y viceversa."""
        from fincas.services import toggle_estado_municipio

        muni, msg1 = toggle_estado_municipio(self.municipio)
        self.assertFalse(muni.activo)

        muni, msg2 = toggle_estado_municipio(muni)
        self.assertTrue(muni.activo)

    # -------------------------------------------------------------------------
    # 2. Regla de Negocio: Municipios Inactivos No Admiten Nuevas Fincas
    # -------------------------------------------------------------------------

    def test_model_form_bloquea_registro_con_municipio_inactivo(self):
        """FincaModelForm rechaza la creación de una finca en un municipio inactivo."""
        self.municipio.activo = False
        self.municipio.save()

        form = FincaModelForm(data={
            "nombre": "Nueva Finca Inválida",
            "municipio": "Toledo",
        })
        self.assertFalse(form.is_valid())
        self.assertIn("municipio", form.errors)
        self.assertIn("inactivo", form.errors["municipio"][0])

    def test_serializer_bloquea_registro_con_municipio_inactivo(self):
        """FincaGeorreferenciacionSerializer rechaza asociar un municipio inactivo a una finca."""
        from fincas.serializers import FincaGeorreferenciacionSerializer

        self.municipio.activo = False
        self.municipio.save()

        serializer = FincaGeorreferenciacionSerializer(data={
            "nombre": "Finca API Bloqueada",
            "municipio": self.municipio.pk,
        })
        self.assertFalse(serializer.is_valid())
        self.assertIn("municipio", serializer.errors)
        self.assertIn("inactivo", str(serializer.errors["municipio"]))

    # -------------------------------------------------------------------------
    # 3. Pruebas de la API REST y Control RBAC
    # -------------------------------------------------------------------------

    def test_api_inactivar_sin_autenticacion_retorna_401(self):
        """Petición anónima a /inactivar/ retorna HTTP 401 Unauthorized."""
        response = self.client.post(self.url_inactivar)
        self.assertEqual(response.status_code, 401)
        self.assertIn("error", response.json())

    @patch("fincas.views.rol_puede_administrar_catalogos", return_value=False)
    def test_api_inactivar_con_rol_no_autorizado_retorna_403(self, _mock_rol):
        """Petición de usuario con rol no autorizado (ej. PRODUCTOR) retorna HTTP 403 Forbidden."""
        user = User.objects.create_user(username="prod_inac", password="Password123!")
        headers = self._auth_headers(user, role_code="PRODUCTOR")

        response = self.client.post(self.url_inactivar, **headers)
        self.assertEqual(response.status_code, 403)
        self.assertIn("error", response.json())

    @patch("fincas.views.rol_puede_administrar_catalogos", return_value=True)
    def test_api_inactivar_con_rol_autorizado_retorna_200(self, _mock_rol):
        """Petición con rol autorizado (ASOCIACION / ADMIN) inactiva lógicamente el municipio."""
        user = User.objects.create_user(username="asoc_inac", password="Password123!")
        headers = self._auth_headers(user, role_code="ASOCIACION")

        response = self.client.post(self.url_inactivar, **headers)
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["activo"])
        self.assertIn("mensaje", data)

        self.municipio.refresh_from_db()
        self.assertFalse(self.municipio.activo)

    @patch("fincas.views.rol_puede_administrar_catalogos", return_value=True)
    def test_api_toggle_activo_con_rol_autorizado_retorna_200(self, _mock_rol):
        """Petición a /toggle-activo/ invierte el estado correctamente."""
        user = User.objects.create_user(username="asoc_toggle", password="Password123!")
        headers = self._auth_headers(user, role_code="ASOCIACION")

        # Inactiva
        resp1 = self.client.post(self.url_toggle, **headers)
        self.assertEqual(resp1.status_code, 200)
        self.assertFalse(resp1.json()["activo"])

        # Reactiva
        resp2 = self.client.post(self.url_toggle, **headers)
        self.assertEqual(resp2.status_code, 200)
        self.assertTrue(resp2.json()["activo"])

    @patch("fincas.views.rol_puede_administrar_catalogos", return_value=True)
    def test_api_inactivar_inexistente_retorna_404(self, _mock_rol):
        """Petición sobre un ID inexistente retorna HTTP 404 Not Found."""
        user = User.objects.create_user(username="asoc_404", password="Password123!")
        headers = self._auth_headers(user, role_code="ASOCIACION")

        url_inexistente = reverse("api_municipio_inactivar", kwargs={"pk": 99999})
        response = self.client.post(url_inexistente, **headers)
        self.assertEqual(response.status_code, 404)
        self.assertIn("error", response.json())


@patch("usuarios.templatetags.rbac_tags.usuario_tiene_permiso", return_value=True)
class TestScrum111PantallaAdminMunicipios(TestCase):
    """
    Pruebas funcionales y de integración para la pantalla de administración del catálogo de municipios (SCRUM-111 / HU09-ST2).
    Cubre:
    - Control de acceso RBAC por sesión (anónimo redirige a login, rol sin permiso recibe 403).
    - Vistas de listado con filtros combinados (búsqueda q, departamento, estado activo/inactivo).
    - Métricas clave en interfaz (total municipios, activos, inactivos, fincas vinculadas).
    - Creación web de municipios con validaciones y feedback vía mensajes flash.
    - Edición web de municipios preservando o actualizando datos.
    - Inactivación y activación lógica web con confirmación y preservación de fincas asociadas.
    """

    def setUp(self):
        Municipio.objects.all().delete()
        self.factory = RequestFactory()
        self.url_admin = reverse("admin_municipios")
        self.url_crear = reverse("crear_municipio_web")

        self.m1 = Municipio.objects.create(
            codigo="54001",
            nombre="Cúcuta",
            departamento="Norte de Santander",
            activo=True,
        )
        self.m2 = Municipio.objects.create(
            codigo="54518",
            nombre="Pamplona",
            departamento="Norte de Santander",
            activo=True,
        )
        self.m3 = Municipio.objects.create(
            codigo="54810",
            nombre="Tibú",
            departamento="Norte de Santander",
            activo=False,
        )
        self.m4 = Municipio.objects.create(
            codigo="68001",
            nombre="Bucaramanga",
            departamento="Santander",
            activo=True,
        )

        # Asociar una finca a Cúcuta para probar métricas y avisos
        self.finca_cucuta = Finca.objects.create(
            nombre="Finca El Paraíso",
            municipio=self.m1,
            productor_id=uuid.uuid4(),
            latitud=Decimal("7.893910"),
            longitud=Decimal("-72.507820"),
        )

    def _crear_request(self, path, method="get", authenticated=True, role="ADMINISTRADOR", data=None):
        if method.lower() == "post":
            request = self.factory.post(path, data=data or {})
        else:
            request = self.factory.get(path)

        request.user = type(
            "UserMock",
            (),
            {
                "is_authenticated": authenticated,
                "username": "admin@cafepergamo.co",
                "first_name": "Administrador",
            },
        )()
        request.session = {"rol": role} if role else {}
        request._messages = FallbackStorage(request)
        return request

    # --------------------------------------------------------------------------
    # 1. Autorización y Acceso RBAC
    # --------------------------------------------------------------------------

    def test_admin_municipios_anonimo_redirige_a_login(self, _mock_tag):
        """Petición anónima es redirigida a la pantalla de login."""
        request = self._crear_request(self.url_admin, authenticated=False)
        from fincas.views import admin_municipios_view
        response = admin_municipios_view(request)
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse("login"), response.url)

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=False)
    def test_admin_municipios_sin_permiso_retorna_403(self, _mock_permiso, _mock_tag):
        """Usuario autenticado pero sin permiso recibe 403 Forbidden."""
        request = self._crear_request(self.url_admin, authenticated=True, role="COMPRADOR")
        from fincas.views import admin_municipios_view
        response = admin_municipios_view(request)
        self.assertEqual(response.status_code, 403)

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    def test_admin_municipios_con_permiso_consultar_muestra_catalogo_sin_acciones(self, _mock_perm, _mock_tag):
        """Usuario con permiso de consulta puede ver la pantalla en modo solo lectura."""
        _mock_tag.return_value = False  # Para rbac_tags en el template
        request = self._crear_request(self.url_admin, authenticated=True, role="COMPRADOR")
        from fincas.views import admin_municipios_view
        response = admin_municipios_view(request)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Catálogo Maestro de Municipios")
        self.assertContains(response, "54001")
        self.assertContains(response, "54518")
        # No ve botón de nuevo municipio ni acciones de administración
        self.assertNotContains(response, 'data-bs-target="#modalCrearMunicipio"')

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    def test_admin_municipios_con_permiso_administrar_muestra_acciones_y_metricas(self, _mock_perm, _mock_tag):
        """Usuario con permiso de administración ve métricas, botón crear y botones de acción."""
        _mock_tag.return_value = True
        request = self._crear_request(self.url_admin, authenticated=True, role="ADMINISTRADOR")
        from fincas.views import admin_municipios_view
        response = admin_municipios_view(request)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Nuevo Municipio')
        self.assertContains(response, 'Total Municipios')
        self.assertContains(response, 'Editar')
        self.assertContains(response, 'Inactivar')

    # --------------------------------------------------------------------------
    # 2. Filtros y Búsqueda
    # --------------------------------------------------------------------------

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    def test_admin_municipios_filtro_busqueda_q(self, _mock_perm, _mock_tag):
        """Búsqueda por texto filtra municipios por nombre o código."""
        request = self._crear_request(f"{self.url_admin}?q=Pamplona")
        from fincas.views import admin_municipios_view
        response = admin_municipios_view(request)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "54518")
        self.assertNotContains(response, "54001")
        self.assertNotContains(response, "Bucaramanga")

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    def test_admin_municipios_filtro_por_departamento(self, _mock_perm, _mock_tag):
        """Filtro por departamento muestra solo los pertenecientes a esa región."""
        request = self._crear_request(f"{self.url_admin}?departamento=Santander")
        from fincas.views import admin_municipios_view
        response = admin_municipios_view(request)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Bucaramanga")
        self.assertNotContains(response, "54001")

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    def test_admin_municipios_filtro_por_estado_inactivos(self, _mock_perm, _mock_tag):
        """Filtro de estado 'inactivos' muestra solo los que tienen activo=False."""
        request = self._crear_request(f"{self.url_admin}?estado=inactivos")
        from fincas.views import admin_municipios_view
        response = admin_municipios_view(request)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tibú")
        self.assertNotContains(response, "54001")

    # --------------------------------------------------------------------------
    # 3. Creación Web de Municipios
    # --------------------------------------------------------------------------

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    def test_crear_municipio_web_get_renderiza_formulario(self, _mock_perm, _mock_tag):
        """Petición GET a la vista de creación muestra el formulario."""
        request = self._crear_request(self.url_crear, method="get")
        from fincas.views import crear_municipio_web_view
        response = crear_municipio_web_view(request)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Registrar Nuevo Municipio")
        self.assertContains(response, "id_nombre")

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    def test_crear_municipio_web_post_valido_persiste_y_redirige(self, _mock_perm, _mock_tag):
        """Petición POST con datos válidos persiste y redirige al listado."""
        datos = {
            "nombre": "Chinácota",
            "departamento": "Norte de Santander",
            "codigo": "54206",
            "activo": True,
        }
        request = self._crear_request(self.url_crear, method="post", data=datos)
        from fincas.views import crear_municipio_web_view
        response = crear_municipio_web_view(request)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.url_admin)

        municipio_creado = Municipio.objects.filter(nombre="Chinácota").first()
        self.assertIsNotNone(municipio_creado)
        self.assertEqual(municipio_creado.codigo, "54206")
        self.assertTrue(municipio_creado.activo)

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    def test_crear_municipio_web_post_invalido_duplicado_muestra_error(self, _mock_perm, _mock_tag):
        """Petición POST duplicada en el mismo departamento no persiste y muestra error."""
        datos = {
            "nombre": "cúcuta",  # Duplicado
            "departamento": "Norte de Santander",
            "codigo": "",
            "activo": True,
        }
        request = self._crear_request(self.url_crear, method="post", data=datos)
        from fincas.views import crear_municipio_web_view
        response = crear_municipio_web_view(request)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ya existe un municipio")

    # --------------------------------------------------------------------------
    # 4. Edición Web de Municipios
    # --------------------------------------------------------------------------

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    def test_editar_municipio_web_get_muestra_datos(self, _mock_perm, _mock_tag):
        """GET a editar municipio carga los valores actuales del modelo."""
        url_editar = reverse("editar_municipio_web", kwargs={"pk": self.m2.pk})
        request = self._crear_request(url_editar, method="get")
        from fincas.views import editar_municipio_web_view
        response = editar_municipio_web_view(request, pk=self.m2.pk)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Pamplona")
        self.assertContains(response, "54518")

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    def test_editar_municipio_web_post_valido_actualiza_y_redirige(self, _mock_perm, _mock_tag):
        """POST válido a edición actualiza el registro y redirige."""
        url_editar = reverse("editar_municipio_web", kwargs={"pk": self.m2.pk})
        datos = {
            "nombre": "Pamplona Ciudad Mitrada",
            "departamento": "Norte de Santander",
            "codigo": "54518",
            "activo": True,
        }
        request = self._crear_request(url_editar, method="post", data=datos)
        from fincas.views import editar_municipio_web_view
        response = editar_municipio_web_view(request, pk=self.m2.pk)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.url_admin)

        self.m2.refresh_from_db()
        self.assertEqual(self.m2.nombre, "Pamplona Ciudad Mitrada")

    # --------------------------------------------------------------------------
    # 5. Inactivación y Reactivación Web (Alternar Estado)
    # --------------------------------------------------------------------------

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    def test_alternar_estado_municipio_web_inactiva_y_preserva_fincas(self, _mock_perm, _mock_tag):
        """POST a alternar estado inactiva el municipio y preserva fincas asociadas."""
        url_toggle = reverse("alternar_estado_municipio_web", kwargs={"pk": self.m1.pk})
        request = self._crear_request(url_toggle, method="post")
        from fincas.views import alternar_estado_municipio_web_view
        response = alternar_estado_municipio_web_view(request, pk=self.m1.pk)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.url_admin)

        self.m1.refresh_from_db()
        self.assertFalse(self.m1.activo)

        # La finca sigue intacta asociada a Cúcuta
        self.finca_cucuta.refresh_from_db()
        self.assertEqual(self.finca_cucuta.municipio, self.m1)

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    def test_alternar_estado_municipio_web_reactiva(self, _mock_perm, _mock_tag):
        """POST a alternar estado sobre municipio inactivo lo reactiva."""
        url_toggle = reverse("alternar_estado_municipio_web", kwargs={"pk": self.m3.pk})
        request = self._crear_request(url_toggle, method="post")
        from fincas.views import alternar_estado_municipio_web_view
        response = alternar_estado_municipio_web_view(request, pk=self.m3.pk)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, self.url_admin)

        self.m3.refresh_from_db()
        self.assertTrue(self.m3.activo)

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
    def test_alternar_estado_municipio_web_rechaza_get(self, _mock_perm, _mock_tag):
        """GET a alternar estado responde HTTP 405 Method Not Allowed."""
        url_toggle = reverse("alternar_estado_municipio_web", kwargs={"pk": self.m1.pk})
        request = self._crear_request(url_toggle, method="get")
        from fincas.views import alternar_estado_municipio_web_view
        response = alternar_estado_municipio_web_view(request, pk=self.m1.pk)
        self.assertEqual(response.status_code, 405)


@patch("usuarios.templatetags.rbac_tags.usuario_tiene_permiso", return_value=True)
class TestScrum118ParametrizacionMunicipiosIntegral(TestCase):
    """
    Suite Integral de Pruebas de Calidad (DoD) para la Historia de Usuario HU-09:
    'Parametrización del catálogo de municipios' (SCRUM-13 / SCRUM-118 / HU09-ST9).

    Valida todos los Criterios de Aceptación de la HU:
    - CA1 (Funcionalidad): Crear, editar e inactivar municipios desde la interfaz sin código.
    - CA2 (Inactivación): Inactivación lógica y preservación histórica de fincas asociadas.
    - CA3 (Precarga): Fixture y comando con los 40 municipios cafeteros de Norte de Santander (DANE).
    - CA4 (Reglas y consistencia): Control de duplicados insensible a mayúsculas y autogeneración de códigos.
    - CA5 (Seguridad RBAC): Matriz de permisos por rol para API y Web.
    """

    def setUp(self):
        Municipio.objects.all().delete()
        self.client = Client()
        self.factory = RequestFactory()

    def _auth_headers(self, user, role_code="ASOCIACION"):
        from rest_framework_simplejwt.tokens import RefreshToken
        token = RefreshToken.for_user(user)
        token["role_code"] = role_code
        return {"HTTP_AUTHORIZATION": f"Bearer {token.access_token}"}

    # --------------------------------------------------------------------------
    # CA1: Funcionalidad de parametrización de municipios (Servicios y Negocio)
    # --------------------------------------------------------------------------

    def test_ca1_ciclo_completo_parametrizacion_sin_codigo(self, _mock_tag):
        """
        CA1: Valida el ciclo de vida de un municipio nuevo: creación, edición,
        inactivación lógica y reactivación sin alterar código de la aplicación.
        """
        from fincas.services import (
            crear_municipio,
            editar_municipio,
            inactivar_municipio,
            reactivar_municipio,
        )

        # 1. Crear nuevo municipio parametrizable
        municipio = crear_municipio(
            nombre="Gramalote",
            departamento="Norte de Santander",
            codigo="54315",
            activo=True,
        )
        self.assertIsNotNone(municipio.pk)
        self.assertEqual(municipio.nombre, "Gramalote")
        self.assertEqual(municipio.codigo, "54315")
        self.assertTrue(municipio.activo)

        # 2. Editar información del municipio
        municipio_editado = editar_municipio(
            municipio,
            nombre="Nuevo Gramalote",
            codigo="54315-REV",
        )
        self.assertEqual(municipio_editado.nombre, "Nuevo Gramalote")
        self.assertEqual(municipio_editado.codigo, "54315-REV")

        # 3. Inactivación lógica
        municipio_inactivo, msg_inactivo = inactivar_municipio(municipio_editado)
        self.assertFalse(municipio_inactivo.activo)
        self.assertIn("inactivado exitosamente", msg_inactivo)

        # 4. Reactivación
        municipio_activo, msg_activo = reactivar_municipio(municipio_inactivo)
        self.assertTrue(municipio_activo.activo)
        self.assertIn("reactivado exitosamente", msg_activo)

    # --------------------------------------------------------------------------
    # CA2: Inactivación lógica y preservación histórica de fincas asociadas
    # --------------------------------------------------------------------------

    def test_ca2_inactivacion_logica_proteccion_contra_delete_fisico(self, _mock_tag):
        """
        CA2: Un municipio con fincas asociadas NO admite borrado físico (ProtectedError),
        garantizando que la única vía válida sea la inactivación lógica.
        """
        municipio = Municipio.objects.create(
            codigo="54418",
            nombre="Lourdes",
            departamento="Norte de Santander",
            activo=True,
        )

        finca = Finca.objects.create(
            nombre="Finca La Esperanza",
            municipio=municipio,
            productor_id=uuid.uuid4(),
            latitud=Decimal("7.940000"),
            longitud=Decimal("-72.830000"),
        )

        # Intento de borrado físico debe ser bloqueado por django.db.models.PROTECT
        with self.assertRaises(ProtectedError):
            municipio.delete()

        # Debe permanecer en BD
        self.assertTrue(Municipio.objects.filter(pk=municipio.pk).exists())
        self.assertEqual(municipio.total_fincas_asociadas, 1)

    def test_ca2_fincas_historicas_se_preservan_tras_inactivacion_logica(self, _mock_tag):
        """
        CA2: Al inactivar lógicamente un municipio, sus fincas históricas asociadas
        permanecen intactas y consultables en el sistema.
        """
        from fincas.services import inactivar_municipio

        municipio = Municipio.objects.create(
            codigo="54660",
            nombre="Salazar de las Palmas",
            departamento="Norte de Santander",
            activo=True,
        )

        finca1 = Finca.objects.create(
            nombre="Finca Café Real",
            municipio=municipio,
            productor_id=uuid.uuid4(),
        )
        finca2 = Finca.objects.create(
            nombre="Finca El Edén",
            municipio=municipio,
            productor_id=uuid.uuid4(),
        )

        # Inactivar municipio con fincas
        municipio_inactivo, mensaje = inactivar_municipio(municipio)
        self.assertFalse(municipio_inactivo.activo)
        self.assertIn("Se preserva la integridad referencial con 2 finca(s)", mensaje)

        # Las fincas conservan su FK sin alteraciones
        finca1.refresh_from_db()
        finca2.refresh_from_db()
        self.assertEqual(finca1.municipio_id, municipio.id)
        self.assertEqual(finca2.municipio_id, municipio.id)

    # --------------------------------------------------------------------------
    # CA3: Precarga con municipios de Norte de Santander (Fixture y DANE)
    # --------------------------------------------------------------------------

    def test_ca3_precarga_catalogo_40_municipios_dane(self, _mock_tag):
        """
        CA3: El fixture o comando de carga inicial contiene los 40 municipios
        oficiales de Norte de Santander con códigos DANE válidos (prefijo 54xxx).
        """
        call_command("cargar_municipios")

        total_nds = Municipio.objects.filter(departamento="Norte de Santander").count()
        self.assertEqual(total_nds, 40)

        # Verificar presencia de municipios cafeteros icónicos
        municipios_cafeteros_esperados = [
            ("54518", "Pamplona"),
            ("54820", "Toledo"),
            ("54660", "Salazar"),
            ("54051", "Arboledas"),
            ("54206", "Convención"),
            ("54377", "Labateca"),
            ("54385", "La Esperanza"),
            ("54099", "Bochalema"),
            ("54174", "Chitagá"),
            ("54245", "El Carmen"),
            ("54418", "Lourdes"),
        ]

        for codigo, nombre in municipios_cafeteros_esperados:
            m = Municipio.objects.filter(codigo=codigo).first()
            self.assertIsNotNone(m, f"Municipio con código DANE {codigo} ({nombre}) no fue encontrado en la precarga.")
            self.assertIn(nombre.upper(), m.nombre.upper())
            self.assertTrue(m.activo)

    def test_ca3_idempotencia_comando_carga_municipios(self, _mock_tag):
        """
        CA3: La carga inicial es totalmente idempotente; ejecutarla varias veces
        no crea duplicados ni altera la integridad de los 40 municipios.
        """
        # Primera carga
        call_command("cargar_municipios")
        conteo_1 = Municipio.objects.filter(departamento="Norte de Santander").count()
        self.assertEqual(conteo_1, 40)

        # Segunda carga
        call_command("cargar_municipios")
        conteo_2 = Municipio.objects.filter(departamento="Norte de Santander").count()
        self.assertEqual(conteo_2, 40)

        # Tercera carga
        call_command("cargar_municipios")
        conteo_3 = Municipio.objects.filter(departamento="Norte de Santander").count()
        self.assertEqual(conteo_3, 40)

    # --------------------------------------------------------------------------
    # CA4: Reglas de negocio, unicidad insensible y autogeneración de códigos
    # --------------------------------------------------------------------------

    def test_ca4_bloqueo_duplicados_case_insensitive_mismo_departamento(self, _mock_tag):
        """
        CA4: Regla de negocio que bloquea nombres duplicados en el mismo departamento
        independientemente de mayúsculas/minúsculas y espacios.
        """
        from fincas.services import crear_municipio

        crear_municipio(nombre="Mutiscua", departamento="Norte de Santander", codigo="54480")

        # Intento con mayúsculas/minúsculas diferentes
        with self.assertRaises(ValidationError):
            crear_municipio(nombre="  MUTISCUA  ", departamento="Norte de Santander")

        with self.assertRaises(ValidationError):
            crear_municipio(nombre="mutiscua", departamento="norte de santander")

    def test_ca4_permite_mismo_nombre_en_distintos_departamentos(self, _mock_tag):
        """
        CA4: Permite municipios homónimos si pertenecen a departamentos diferentes.
        """
        from fincas.services import crear_municipio

        m_nds = crear_municipio(nombre="San Cayetano", departamento="Norte de Santander", codigo="54673")
        m_cun = crear_municipio(nombre="San Cayetano", departamento="Cundinamarca", codigo="25662")

        self.assertIsNotNone(m_nds.pk)
        self.assertIsNotNone(m_cun.pk)
        self.assertNotEqual(m_nds.departamento, m_cun.departamento)

    def test_ca4_autogeneracion_codigos_sugeridos_y_resolucion_colisiones(self, _mock_tag):
        """
        CA4: Genera códigos únicos sugeridos si no se proporciona código DANE
        y resuelve colisiones añadiendo sufijo correlativo numérico.
        """
        from fincas.services import generar_codigo_municipio_sugerido, crear_municipio

        m1 = crear_municipio(nombre="Herrán", departamento="Norte de Santander")
        self.assertTrue(m1.codigo.startswith("NDS-HERR"))

        # Municipio con nombre y departamento idéntico pero forzado a código sugerido
        codigo_sugerido_colision = generar_codigo_municipio_sugerido("Herrán", "Norte de Santander")
        self.assertTrue(codigo_sugerido_colision.startswith("NDS-HERR"))
        self.assertIn("-", codigo_sugerido_colision)

    # --------------------------------------------------------------------------
    # CA5: Seguridad RBAC Integral (API y Sesión Web)
    # --------------------------------------------------------------------------

    @patch("usuarios.permissions.usuario_tiene_permiso", return_value=False)
    def test_ca5_rbac_productor_y_comprador_no_pueden_administrar_municipios(self, _mock_perm, _mock_tag):
        """
        CA5: Los roles PRODUCTOR y COMPRADOR tienen denegado el acceso a la
        creación, edición y cambio de estado del catálogo (403 Forbidden).
        """
        from fincas.views import crear_municipio_web_view, alternar_estado_municipio_web_view

        municipio = Municipio.objects.create(codigo="54720", nombre="Sardinata", activo=True)

        # Probar en web (sesión)
        req_crear = self.factory.post(reverse("crear_municipio_web"), data={"nombre": "Nuevo"})
        req_crear.user = type("U", (), {"is_authenticated": True})()
        req_crear.session = {"rol": "PRODUCTOR"}
        req_crear._messages = FallbackStorage(req_crear)

        resp_crear = crear_municipio_web_view(req_crear)
        self.assertEqual(resp_crear.status_code, 403)

        req_toggle = self.factory.post(reverse("alternar_estado_municipio_web", kwargs={"pk": municipio.pk}))
        req_toggle.user = type("U", (), {"is_authenticated": True})()
        req_toggle.session = {"rol": "COMPRADOR"}
        req_toggle._messages = FallbackStorage(req_toggle)

        resp_toggle = alternar_estado_municipio_web_view(req_toggle, pk=municipio.pk)
        self.assertEqual(resp_toggle.status_code, 403)

    @patch("fincas.views.rol_puede_administrar_catalogos", return_value=True)
    def test_ca5_rbac_asociacion_puede_administrar_municipios_por_api(self, _mock_rol, _mock_tag):
        """
        CA5: El rol ASOCIACION cuenta con autorización plena para crear y editar municipios por API REST.
        """
        user = User.objects.create_user(username="asoc_integral", password="Password123!")
        headers = self._auth_headers(user, role_code="ASOCIACION")

        # Crear por API
        data_crear = {
            "nombre": "Cachira",
            "departamento": "Norte de Santander",
            "codigo": "54128",
            "activo": True,
        }
        resp_post = self.client.post(
            reverse("api_municipios_coleccion"),
            data=data_crear,
            content_type="application/json",
            **headers,
        )
        self.assertEqual(resp_post.status_code, 201)
        municipio_id = resp_post.json()["id"]

        # Inactivar por API
        resp_inactivar = self.client.post(
            reverse("api_municipio_inactivar", kwargs={"pk": municipio_id}),
            **headers,
        )
        self.assertEqual(resp_inactivar.status_code, 200)
        self.assertFalse(resp_inactivar.json()["activo"])


@patch("usuarios.templatetags.rbac_tags.usuario_tiene_permiso", return_value=False)
@patch("usuarios.permissions.usuario_tiene_permiso", return_value=True)
class MunicipiosDelProductorTests(TestCase):
    """El productor solo ve los municipios donde tiene fincas; el administrador ve todo el catálogo."""

    def setUp(self):
        Municipio.objects.all().delete()
        self.factory = RequestFactory()
        self.url = reverse("admin_municipios")
        self.cucuta = Municipio.objects.create(codigo="54001", nombre="Cúcuta", departamento="Norte de Santander", activo=True)
        self.pamplona = Municipio.objects.create(codigo="54518", nombre="Pamplona", departamento="Norte de Santander", activo=True)
        self.tibu = Municipio.objects.create(codigo="54810", nombre="Tibú", departamento="Norte de Santander", activo=False)
        self.bucaramanga = Municipio.objects.create(codigo="68001", nombre="Bucaramanga", departamento="Santander", activo=True)
        self.productor_id = uuid.uuid4()
        self.otro_id = uuid.uuid4()
        Finca.objects.create(nombre="Mi Finca Uno", municipio=self.cucuta, productor_id=self.productor_id, activo=True)
        Finca.objects.create(nombre="Mi Finca Dos", municipio=self.cucuta, productor_id=self.productor_id, activo=True)
        Finca.objects.create(nombre="Mi Finca Tibú", municipio=self.tibu, productor_id=self.productor_id, activo=True)
        Finca.objects.create(nombre="Finca Ajena Cúcuta", municipio=self.cucuta, productor_id=self.otro_id, activo=True)
        Finca.objects.create(nombre="Finca Ajena Pamplona", municipio=self.pamplona, productor_id=self.otro_id, activo=True)
        Finca.objects.create(nombre="Mi Finca Cerrada", municipio=self.bucaramanga, productor_id=self.productor_id, activo=False)

    def _get(self, rol="PRODUCTOR", usuario_id=None, query=""):
        request = self.factory.get(self.url + query)
        request.user = type("U", (), {"is_authenticated": True, "username": "x", "first_name": "X"})()
        sesion = {"rol": rol}
        if usuario_id:
            sesion["usuario_id"] = str(usuario_id)
        request.session = sesion
        request._messages = FallbackStorage(request)
        from fincas.views import admin_municipios_view
        return admin_municipios_view(request)

    def test_productor_solo_ve_los_municipios_donde_tiene_fincas(self, _perm, _tag):
        respuesta = self._get(usuario_id=self.productor_id)
        self.assertEqual(respuesta.status_code, 200)
        contenido = respuesta.content.decode()
        self.assertIn("54001", contenido)
        self.assertIn("54810", contenido)
        self.assertNotIn("54518", contenido)
        self.assertNotIn("68001", contenido)

    def test_productor_cuenta_solo_sus_fincas(self, _perm, _tag):
        contenido = self._get(usuario_id=self.productor_id).content.decode()
        self.assertIn("2 finca(s) registrada(s)", contenido)
        self.assertNotIn("3 finca(s) registrada(s)", contenido)

    def test_metricas_del_productor_son_propias(self, _perm, _tag):
        contenido = self._get(usuario_id=self.productor_id).content.decode()
        self.assertIn("Mis municipios", contenido)
        self.assertIn("Mis fincas", contenido)
        self.assertNotIn("Total Municipios", contenido)

    def test_productor_solo_ve_sus_departamentos_en_el_filtro(self, _perm, _tag):
        contenido = self._get(usuario_id=self.productor_id).content.decode()
        self.assertIn('<option value="Norte de Santander"', contenido)
        self.assertNotIn('<option value="Santander"', contenido)

    def test_productor_sin_fincas_ve_un_estado_vacio_amable(self, _perm, _tag):
        contenido = self._get(usuario_id=uuid.uuid4()).content.decode()
        self.assertIn("Aún no tienes fincas registradas", contenido)
        self.assertNotIn("54001", contenido)

    def test_productor_sin_sesion_de_usuario_no_ve_municipios(self, _perm, _tag):
        contenido = self._get().content.decode()
        for codigo in ("54001", "54518", "54810", "68001"):
            self.assertNotIn(codigo, contenido)

    def test_filtros_del_productor_no_amplian_su_alcance(self, _perm, _tag):
        contenido = self._get(usuario_id=self.productor_id, query="?q=Pamplona").content.decode()
        self.assertNotIn("54518", contenido)
        contenido = self._get(usuario_id=self.productor_id, query="?departamento=Santander").content.decode()
        self.assertNotIn("Bucaramanga", contenido)

    def test_administrador_sigue_viendo_todo_el_catalogo(self, _perm, _tag):
        contenido = self._get(rol="ADMINISTRADOR", usuario_id=uuid.uuid4()).content.decode()
        for nombre in ("Cúcuta", "Pamplona", "Tibú", "Bucaramanga"):
            self.assertIn(nombre, contenido)
        self.assertIn("Total Municipios", contenido)

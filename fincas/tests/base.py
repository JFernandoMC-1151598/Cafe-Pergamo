"""Helpers y clases base compartidas para las pruebas del dominio `fincas`."""

import os
import uuid

from datetime import date
from decimal import Decimal
from unittest.mock import patch
from django.contrib.auth.models import User
from django.test import (
    Client,
    TestCase,
)
from rest_framework_simplejwt.tokens import AccessToken
from fincas.models import (
    AfiliacionAsociacion,
    Cosecha,
    Finca,
    Lote,
    ManifestacionInteres,
    Municipio,
)
from fincas.services import (
    registrar_avance_negociacion,
    cambiar_estado_lote,
    crear_lote,
)
from catalogos.models import (
    EstadoLote,
    ProcesoBeneficio,
    VariedadCafe,
)

class _RbacWebTestMixin:
    """Parchea permisos RBAC de sesión y template tags cuando las vistas usan rol en sesión."""

    def _parchear_rbac_web(self):
        for destino in (
            "usuarios.permissions.usuario_tiene_permiso",
            "usuarios.templatetags.rbac_tags.usuario_tiene_permiso",
        ):
            parche = patch(destino, return_value=True)
            parche.start()
            self.addCleanup(parche.stop)


def _iniciar_sesion_con_rol(client, rol, usuario_id=None):
    """
    Simula, para pruebas, el mismo estado de sesión que deja `login_view`
    al autenticar a un usuario real: tanto `request.session['usuario_id']`
    y `request.session['rol']` (ver usuarios/views.py:492) como el login
    real de Django (`django.contrib.auth.login`), del que depende
    `request.user.is_authenticated` -- lo exige `permiso_requerido_sesion`
    (HU04-ST3 / HU22) antes de mirar siquiera el rol. `usuarios.Usuario` es
    `managed=False` y no existe en la base de datos de pruebas (sqlite), así
    que aquí no se crea una fila real de ese modelo: solo la fila "espejo"
    en `auth_user` (igual que hace login_view) y las claves de sesión, que
    es justo lo que `_resolver_productor_id` necesita para identificar al
    usuario sin inventar un UUID al azar.
    """
    from django.contrib.auth.models import User

    usuario_id = usuario_id or uuid.uuid4()
    django_user, _creado = User.objects.get_or_create(username=str(usuario_id))
    client.force_login(django_user)
    session = client.session
    session["usuario_id"] = str(usuario_id)
    session["rol"] = rol
    session.save()
    return str(usuario_id)


def _afiliar_todos_los_productores(asociacion_id):
    """
    Afilia a la asociación a todos los productores que tienen fincas en la base de pruebas.
    Las pruebas de la vista panorámica (dashboard) simulan una asociación que agrupa
    a todos los productores del fixture.
    """
    for productor_id in set(Finca.objects.values_list("productor_id", flat=True)):
        AfiliacionAsociacion.objects.get_or_create(
            asociacion_id=asociacion_id, productor_id=productor_id
        )


def _asociacion_de_todos():
    """ID de una asociación nueva que agrupa a todos los productores con fincas."""
    asociacion_id = uuid.uuid4()
    _afiliar_todos_los_productores(asociacion_id)
    return asociacion_id


def _lotes_publicados(cls):
    """
    Decorador para pruebas de ficha/QR que consultan lotes como un tercero: tras el `setUp` de la clase
    publica en el catálogo todos los lotes creados. Un tercero (otro usuario, un comprador, un anónimo)
    solo accede por QR a lotes publicados; el dueño, el administrador y la asociación afiliada no lo necesitan.
    """
    setup_original = cls.setUp

    def setUp(self):
        setup_original(self)
        Lote.objects.update(publicado_en_catalogo=True)

    cls.setUp = setUp
    return cls


def _consulta_como_dueno(atributo_productor):
    """
    Decorador para pruebas que crean lotes dentro del propio test: tras el `setUp` inicia sesión como
    el productor dueño (el dueño siempre accede a la ficha de su lote, publicado o no).
    """
    def aplicar(cls):
        setup_original = cls.setUp

        def setUp(self):
            setup_original(self)
            _iniciar_sesion_productor(self.client, usuario_id=getattr(self, atributo_productor))

        cls.setUp = setUp
        return cls

    return aplicar


def _iniciar_sesion_asociacion_de(client, *productores):
    """
    Inicia sesión como una asociación nueva afiliada solo a los productores indicados.
    El dashboard es exclusivo de la asociación y el administrador: estas pruebas lo consultan
    como asociación con ese grupo de productores.
    """
    asociacion_id = uuid.uuid4()
    for productor_id in productores:
        AfiliacionAsociacion.objects.get_or_create(asociacion_id=asociacion_id, productor_id=productor_id)
    _iniciar_sesion_con_rol(client, "ASOCIACION", usuario_id=asociacion_id)
    return asociacion_id


def _iniciar_sesion_productor(client, usuario_id=None):
    """Atajo de `_iniciar_sesion_con_rol` para el rol PRODUCTOR."""
    return _iniciar_sesion_con_rol(client, "PRODUCTOR", usuario_id=usuario_id)


def _iniciar_sesion_comprador(client, usuario_id=None):
    """
    Atajo de `_iniciar_sesion_con_rol` para el rol COMPRADOR (HU22): sirve
    para probar que las vistas de gestión de fincas/lotes/cosechas
    (exclusivas del productor) le quedan vedadas, y que las suyas propias
    (manifestar interés) sí funcionan.
    """
    return _iniciar_sesion_con_rol(client, "COMPRADOR", usuario_id=usuario_id)


def _jwt_bearer_headers(correo="productor.prueba@cafepergamo.test"):
    """
    Emite un JWT real válido para las pruebas de la API de fincas, con el
    mismo claim 'email' que `CustomTokenObtainPairSerializer.get_token()`
    agrega en producción (usuarios/serializers.py). No requiere una fila
    real de `Usuario` (managed=False, inexistente en sqlite) porque
    `AccessToken.for_user()` solo necesita un `auth_user` de Django.
    """
    user = User.objects.create_user(
        username=f"jwt_test_{uuid.uuid4().hex[:12]}", password="Password123!"
    )
    token = AccessToken.for_user(user)
    token["email"] = correo
    return {"HTTP_AUTHORIZATION": f"Bearer {token}"}


def _entorno_qr(valor):
    """Fija el dominio público del QR (QR_BASE_URL) e ignora RENDER_EXTERNAL_URL durante la prueba."""
    return patch.dict(os.environ, {"QR_BASE_URL": valor, "RENDER_EXTERNAL_URL": ""})


class FixtureEstadosLoteBase(_RbacWebTestMixin, TestCase):
    """Fixture comun (productor con sesion, cosecha, proceso y estados) de las pruebas de estado/etapa/proceso."""

    @classmethod
    def _estado(cls, codigo, nombre):
        return EstadoLote.objects.get_or_create(
            codigo=codigo, defaults={"nombre": nombre, "activo": True}
        )[0]

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.productor_id = uuid.uuid4()
        municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first()
        finca = Finca.objects.create(
            nombre="Finca Estados", productor_id=cls.productor_id,
            municipio=municipio, activo=True,
        )
        variedad = VariedadCafe.objects.create(nombre="Caturra Estados", especie="Arábica", activo=True)
        cls.cosecha = Cosecha.objects.create(
            finca=finca, variedad=variedad, fecha_cosecha=date(2026, 10, 1),
            cantidad_total=Decimal("1000.00"), cantidad_disponible=Decimal("1000.00"),
            activo=True,
        )
        cls.proceso = ProcesoBeneficio.objects.create(
            codigo="LAVADO_EST", nombre="Lavado Estados", activo=True
        )
        cls.recoleccion = cls._estado("RECOLECCION", "Recolección")
        cls.beneficio = cls._estado("BENEFICIO", "En Beneficio")
        cls.secado = cls._estado("SECADO", "En Secado")
        cls.almacenado = cls._estado("ALMACENADO", "Almacenado / Pergamino")

    def setUp(self):
        self._parchear_rbac_web()
        self.client = Client()
        _iniciar_sesion_productor(self.client, self.productor_id)
        self.cosecha = Cosecha.objects.get(pk=self.__class__.cosecha.pk)

    def _lote(self, codigo, estado, **extra):
        """
        Crea un lote de prueba en el `estado` indicado. Un lote real siempre
        nace en Recolección, así que si `estado` es otro el lote se crea y se
        deja directamente en ese estado (atajo solo de pruebas, sin pasar por
        las reglas de transición). Si es 'En Beneficio' y se pasa
        `etapa_beneficio`, se registra la etapa con `cambiar_estado_lote`.
        """
        if estado is None or estado.pk == self.recoleccion.pk:
            return crear_lote(
                cosecha_id=self.cosecha.pk, cantidad=Decimal("100.00"), codigo=codigo,
                proceso_beneficio_id=self.proceso.pk,
                estado_lote_id=estado.pk if estado else None, **extra,
            )
        etapa = extra.pop("etapa_beneficio", None)
        fecha = extra.pop("fecha_etapa", None)
        lote = crear_lote(
            cosecha_id=self.cosecha.pk, cantidad=Decimal("100.00"), codigo=codigo,
            proceso_beneficio_id=self.proceso.pk, **extra,
        )
        if estado.pk == self.beneficio.pk and etapa:
            cambiar_estado_lote(
                lote_o_id=lote, estado_lote_id=estado.pk, etapa_beneficio=etapa,
                fecha_etapa=fecha, productor_id=self.productor_id,
            )
        else:
            Lote.objects.filter(pk=lote.pk).update(estado_lote=estado)
        lote.refresh_from_db()
        return lote


class _EntornoAvanceNegociacion(_RbacWebTestMixin):
    """Datos base: productor dueño, comprador interesado y su manifestación sobre un lote publicado."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        municipio, _ = Municipio.objects.get_or_create(
            codigo="MUN-HU23",
            defaults={"nombre": "Toledo HU23", "departamento": "Norte de Santander", "activo": True},
        )
        cls.productor_id = uuid.uuid4()
        cls.comprador_id = uuid.uuid4()
        finca = Finca.objects.create(
            nombre="Finca HU23", productor_id=cls.productor_id, municipio=municipio, vereda="El Diamante", activo=True
        )
        variedad = VariedadCafe.objects.create(nombre="Castillo HU23", especie=VariedadCafe.Especie.ARABICA, activo=True)
        proceso = ProcesoBeneficio.objects.create(codigo="LAVADO_HU23", nombre="Lavado HU23", activo=True)
        cosecha = Cosecha.objects.create(
            finca=finca,
            variedad=variedad,
            fecha_cosecha="2026-08-10",
            cantidad_total=Decimal("1200.00"),
            cantidad_disponible=Decimal("600.00"),
            activo=True,
        )
        cls.lote = Lote.objects.create(
            codigo="LOTE-HU23-001",
            cosecha=cosecha,
            proceso_beneficio=proceso,
            cantidad=Decimal("350.00"),
            precio_referencial=Decimal("18500.00"),
            publicado_en_catalogo=True,
            activo=True,
        )
        cls.manifestacion = ManifestacionInteres.objects.create(
            lote=cls.lote, comprador_id=cls.comprador_id, cantidad_kg=Decimal("100.00")
        )

    def preparar_entorno(self):
        self.client = Client()
        self._parchear_rbac_web()
        self.lote = Lote.objects.get(pk=self.__class__.lote.pk)
        self.manifestacion = ManifestacionInteres.objects.get(pk=self.__class__.manifestacion.pk)

    def registrar(self, **extra):
        datos = {
            "manifestacion_id": self.manifestacion.pk,
            "productor_id": self.productor_id,
            "cantidad_kg": "100.00",
            "precio_por_kg": "18000.00",
        }
        datos.update(extra)
        return registrar_avance_negociacion(**datos)


class _DashboardBackendTestBase(TestCase):
    """Base compartida para suites de servicio y API del Dashboard (Fase 1 refactor HU-26)."""

    @classmethod
    def _obtener_o_crear_municipio(cls, nombre, codigo, departamento="Norte de Santander"):
        return Municipio.objects.filter(
            nombre=nombre, departamento=departamento
        ).first() or Municipio.objects.create(
            codigo=codigo,
            nombre=nombre,
            departamento=departamento,
            activo=True,
        )

    @classmethod
    def _crear_escenario_lote(
        cls,
        *,
        productor_id,
        municipio,
        variedad,
        nombre_finca,
        codigo_lote,
        cantidad_kg,
        fecha_cosecha=date(2026, 11, 1),
        cantidad_total_cosecha=None,
        cantidad_disponible_cosecha=Decimal("0.00"),
        latitud=None,
        longitud=None,
        proceso=None,
        publicado=True,
        estado_comercial=Lote.EstadoComercial.DISPONIBLE,
    ):
        """Crea finca, cosecha y lote en un único punto reutilizable."""
        finca = Finca.objects.create(
            nombre=nombre_finca,
            productor_id=productor_id,
            municipio=municipio,
            latitud=latitud,
            longitud=longitud,
            activo=True,
        )
        cosecha = Cosecha.objects.create(
            finca=finca,
            variedad=variedad,
            fecha_cosecha=fecha_cosecha,
            cantidad_total=cantidad_total_cosecha or cantidad_kg,
            cantidad_disponible=cantidad_disponible_cosecha,
            activo=True,
        )
        lote = Lote.objects.create(
            cosecha=cosecha,
            codigo=codigo_lote,
            cantidad=cantidad_kg,
            proceso_beneficio=proceso,
            publicado_en_catalogo=publicado,
            estado_comercial=estado_comercial,
        )
        return finca, cosecha, lote

    def _autenticar_rol(self, usuario_id, rol="PRODUCTOR"):
        session = self.client.session
        session["usuario_id"] = str(usuario_id)
        session["rol"] = rol
        session["correo"] = f"{rol.lower()}@cafepergamo.com"
        session.save()

    @staticmethod
    def obtener_metricas_dashboard(*args, **kwargs):
        from fincas.services import obtener_metricas_dashboard as _fn
        return _fn(*args, **kwargs)

    @staticmethod
    def obtener_indicadores_dashboard(*args, **kwargs):
        from fincas.services import obtener_indicadores_dashboard as _fn
        return _fn(*args, **kwargs)

    @staticmethod
    def obtener_opciones_filtro_dashboard(*args, **kwargs):
        from fincas.services import obtener_opciones_filtro_dashboard as _fn
        return _fn(*args, **kwargs)

    @staticmethod
    def registrar_venta_lote(*args, **kwargs):
        from fincas.services import registrar_venta_lote as _fn
        return _fn(*args, **kwargs)

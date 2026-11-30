"""Reglas para convertir una cuenta en asociación (RF28 / gestión de roles)."""
import uuid
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import TestCase

from fincas.models import AfiliacionAsociacion, Cosecha, Finca, Lote, Municipio
from usuarios.gestion_roles import CambioRolInvalido, cambiar_rol_usuario
from usuarios.models import BitacoraCambioRol


def _usuario(rol_codigo):
    u = MagicMock()
    u.id = uuid.uuid4()
    u.correo = "cuenta@example.com"
    u.activo = True
    u.rol = MagicMock(codigo=rol_codigo)
    u.rol_id = rol_codigo
    return u


def _rol(codigo):
    r = MagicMock()
    r.id = codigo
    r.codigo = codigo
    return r


@patch("usuarios.gestion_roles.Usuario")
class ConversionAAsociacionTests(TestCase):
    def _crear_produccion(self, productor_id, con_lote=True, finca_activa=True):
        mun = Municipio.objects.filter(departamento="Norte de Santander").first()
        finca = Finca.objects.create(nombre="Finca X", productor_id=productor_id, municipio=mun, activo=finca_activa)
        cosecha = Cosecha.objects.create(
            finca=finca, fecha_cosecha="2026-08-10",
            cantidad_total=Decimal("100.00"), cantidad_disponible=Decimal("100.00"), activo=True,
        )
        if con_lote:
            Lote.objects.create(codigo=f"L-{uuid.uuid4().hex[:6]}", cosecha=cosecha, cantidad=Decimal("10.00"), activo=True)

    def test_un_productor_sin_produccion_si_se_convierte_y_queda_en_bitacora(self, _m):
        u = _usuario("PRODUCTOR")
        _, entrada = cambiar_rol_usuario(u, _rol("ASOCIACION"))
        self.assertIsNotNone(entrada)
        self.assertEqual(u.rol.codigo, "ASOCIACION")
        reg = BitacoraCambioRol.objects.get()
        self.assertEqual((reg.rol_anterior, reg.rol_nuevo), ("PRODUCTOR", "ASOCIACION"))

    def test_solo_un_productor_puede_convertirse(self, _m):
        for rol in ("COMPRADOR", "ADMINISTRADOR", "OPERARIO_CAMPO", "CONSULTA_PUBLICA"):
            with self.subTest(rol=rol):
                u = _usuario(rol)
                with self.assertRaises(CambioRolInvalido) as ctx:
                    cambiar_rol_usuario(u, _rol("ASOCIACION"))
                self.assertIn("Productor", str(ctx.exception))
                u.save.assert_not_called()
        self.assertEqual(BitacoraCambioRol.objects.count(), 0)

    def test_con_una_finca_no_se_convierte_aunque_no_tenga_cosechas_ni_lotes(self, _m):
        u = _usuario("PRODUCTOR")
        mun = Municipio.objects.filter(departamento="Norte de Santander").first()
        Finca.objects.create(nombre="Sola", productor_id=u.id, municipio=mun, activo=True)
        with self.assertRaises(CambioRolInvalido) as ctx:
            cambiar_rol_usuario(u, _rol("ASOCIACION"))
        self.assertIn("1 finca", str(ctx.exception))
        u.save.assert_not_called()

    def test_con_cosechas_y_lotes_el_mensaje_los_cuenta(self, _m):
        u = _usuario("PRODUCTOR")
        self._crear_produccion(u.id)
        self._crear_produccion(u.id, con_lote=False)
        with self.assertRaises(CambioRolInvalido) as ctx:
            cambiar_rol_usuario(u, _rol("ASOCIACION"))
        mensaje = str(ctx.exception)
        self.assertIn("2 fincas", mensaje)
        self.assertIn("2 cosechas", mensaje)
        self.assertIn("1 lote", mensaje)
        self.assertEqual(BitacoraCambioRol.objects.count(), 0)

    def test_las_fincas_inactivas_tambien_impiden_la_conversion(self, _m):
        u = _usuario("PRODUCTOR")
        self._crear_produccion(u.id, finca_activa=False)
        with self.assertRaises(CambioRolInvalido):
            cambiar_rol_usuario(u, _rol("ASOCIACION"))

    def test_la_produccion_de_otro_productor_no_cuenta(self, _m):
        self._crear_produccion(uuid.uuid4())
        u = _usuario("PRODUCTOR")
        cambiar_rol_usuario(u, _rol("ASOCIACION"))
        self.assertEqual(u.rol.codigo, "ASOCIACION")

    def test_un_productor_afiliado_a_otra_asociacion_debe_retirarse_primero(self, _m):
        u = _usuario("PRODUCTOR")
        afiliacion = AfiliacionAsociacion.objects.create(asociacion_id=uuid.uuid4(), productor_id=u.id)
        with self.assertRaises(CambioRolInvalido) as ctx:
            cambiar_rol_usuario(u, _rol("ASOCIACION"))
        self.assertIn("afiliado", str(ctx.exception))
        afiliacion.activo = False
        afiliacion.save()
        cambiar_rol_usuario(u, _rol("ASOCIACION"))
        self.assertEqual(u.rol.codigo, "ASOCIACION")

    def test_otros_cambios_de_rol_no_se_ven_afectados(self, _m):
        u = _usuario("PRODUCTOR")
        self._crear_produccion(u.id)
        cambiar_rol_usuario(u, _rol("COMPRADOR"))
        self.assertEqual(u.rol.codigo, "COMPRADOR")

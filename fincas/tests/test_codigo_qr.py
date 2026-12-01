"""Pruebas unitarias de Generación, Consulta, Descarga y Visibilidad de Código QR (HU-18)."""

import base64
import json
import uuid

from datetime import date
from decimal import Decimal
from unittest.mock import (
    MagicMock,
    patch,
)
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError
from django.test import (
    Client,
    TestCase,
)
from django.urls import reverse
from fincas.models import (
    BitacoraFichaDigital,
    CodigoQRLote,
    Cosecha,
    Finca,
    Lote,
    Municipio,
)
from fincas.services import (
    crear_lote,
    obtener_ficha_consolidada_lote,
    actualizar_visibilidad_codigo_qr,
    actualizar_lote,
    asociar_codigo_qr_a_lote,
    construir_payload_qr_lote,
    extraer_codigo_lote_desde_qr,
    generar_identificador_qr_lote,
    generar_matriz_qr_lote,
    generar_qr_base64_lote,
    obtener_codigo_qr_lote,
    obtener_bytes_descarga_qr_lote,
    obtener_estructura_qr_lote,
    resolver_lote_desde_qr,
    sanitizar_ficha_por_visibilidad,
    sincronizar_o_generar_qr_lote,
    validar_estructura_identificador_qr,
    verificar_permiso_visibilidad_qr,
    PREFIJO_IDENTIFICADOR_QR,
    VISIBILIDAD_QR_PUBLICA,
    VISIBILIDAD_QR_PRIVADA,
)
from fincas.serializers import EstructuraCodigoQRSerializer
from catalogos.models import (
    EstadoLote,
    ProcesoBeneficio,
    VariedadCafe,
)
from .base import (
    _RbacWebTestMixin,
    _lotes_publicados,
    _iniciar_sesion_productor,
    _iniciar_sesion_comprador,
    _jwt_bearer_headers,
    _entorno_qr,
)


class CodigoQREstructuraTests(TestCase):
    """
    Pruebas unitarias para HU18-ST2 (SCRUM-175):
    Definir la estructura y generación del identificador QR por lote.
    """

    def setUp(self):
        # Usar Municipio precargado respetando los estándares de Café Pérgamo
        self.municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first()
        if not self.municipio:
            self.municipio = Municipio.objects.first()

        self.productor_uuid = uuid.uuid4()
        self.finca = Finca.objects.create(
            nombre="Hacienda Santa Bárbara",
            municipio=self.municipio,
            vereda="El Suspiro",
            productor_id=self.productor_uuid,
            latitud=Decimal("7.310123"),
            longitud=Decimal("-72.483120"),
        )
        self.variedad = VariedadCafe.objects.create(
            nombre="Castillo Típico", especie="Arábica", activo=True
        )
        self.proceso = ProcesoBeneficio.objects.create(
            codigo="LAVADO", nombre="Lavado Tradicional", activo=True
        )
        self.estado_disponible = EstadoLote.objects.create(
            codigo="DISPONIBLE", nombre="Disponible", activo=True
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha=date(2026, 8, 15),
            cantidad_total=Decimal("2000.00"),
            cantidad_disponible=Decimal("1500.00"),
        )
        self.lote = Lote.objects.create(
            codigo="LOT-QR-001",
            cosecha=self.cosecha,
            proceso_beneficio=self.proceso,
            estado_lote=self.estado_disponible,
            cantidad=Decimal("500.00"),
            activo=True,
        )

    def test_generar_identificador_qr_formato_canonico(self):
        """Verifica que el identificador siga la estructura 'QR-<CODIGO>' y sea único y determinista."""
        identificador = generar_identificador_qr_lote(self.lote)
        self.assertEqual(identificador, "QR-LOT-QR-001")
        self.assertTrue(identificador.startswith(PREFIJO_IDENTIFICADOR_QR))
        self.assertTrue(validar_estructura_identificador_qr(identificador))

    def test_resolucion_polimorfica_identificador_qr(self):
        """Verifica que generar_identificador_qr_lote resuelva por instancia Lote, por ID numérico y por código string."""
        id_por_instancia = generar_identificador_qr_lote(self.lote)
        id_por_pk = generar_identificador_qr_lote(self.lote.pk)
        id_por_codigo = generar_identificador_qr_lote("LOT-QR-001")
        id_por_identificador_previo = generar_identificador_qr_lote("QR-LOT-QR-001")

        self.assertEqual(id_por_instancia, "QR-LOT-QR-001")
        self.assertEqual(id_por_pk, "QR-LOT-QR-001")
        self.assertEqual(id_por_codigo, "QR-LOT-QR-001")
        self.assertEqual(id_por_identificador_previo, "QR-LOT-QR-001")

    def test_validar_estructura_identificador_qr_y_extraccion(self):
        """Comprueba validación sintáctica de identificadores QR y extracción limpia del código."""
        self.assertTrue(validar_estructura_identificador_qr("QR-LOT-2026-001"))
        self.assertTrue(validar_estructura_identificador_qr("QR-ABC_123"))
        self.assertFalse(validar_estructura_identificador_qr("LOT-2026-001"))  # Falta prefijo
        self.assertFalse(validar_estructura_identificador_qr("QR-"))  # Vacío
        self.assertFalse(validar_estructura_identificador_qr("QR-LOT 001"))  # Espacio inválido
        self.assertFalse(validar_estructura_identificador_qr(""))  # Vacío total
        self.assertFalse(validar_estructura_identificador_qr(None))

        # Extracción
        codigo = extraer_codigo_lote_desde_qr("QR-LOT-QR-001")
        self.assertEqual(codigo, "LOT-QR-001")

        with self.assertRaises(ValidationError):
            extraer_codigo_lote_desde_qr("INVALID-FORMAT")

    def test_construir_payload_qr_relativo_y_absoluto(self):
        """Verifica que el payload codificado corresponda a la URL de consulta de la ficha digital."""
        payload_relativo = construir_payload_qr_lote(self.lote)
        self.assertEqual(payload_relativo, f"/trazabilidad/lote/{self.lote.codigo}/")

        payload_absoluto = construir_payload_qr_lote(self.lote, base_url="https://cafepergamo.com")
        self.assertEqual(payload_absoluto, f"https://cafepergamo.com/trazabilidad/lote/{self.lote.codigo}/")

    def test_generar_matriz_qr_png_valido(self):
        """Comprueba que la generación retorne bytes binarios válidos de una imagen PNG con encabezado mágico."""
        png_bytes = generar_matriz_qr_lote(self.lote)
        self.assertIsInstance(png_bytes, bytes)
        self.assertGreater(len(png_bytes), 100)
        # Encabezado mágico PNG: 0x89 'P' 'N' 'G' '\r' '\n' 0x1A '\n'
        self.assertTrue(png_bytes.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_generar_qr_base64_data_uri(self):
        """Verifica que el generador base64 retorne un Data URI válido utilizable en HTML."""
        data_uri = generar_qr_base64_lote(self.lote)
        self.assertIsInstance(data_uri, str)
        self.assertTrue(data_uri.startswith("data:image/png;base64,"))

        # Decodificar y verificar consistencia de bytes
        b64_content = data_uri.split("data:image/png;base64,")[1]
        decoded = base64.b64decode(b64_content)
        self.assertTrue(decoded.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_obtener_estructura_qr_lote_y_serializador_dto(self):
        """Verifica que la función orquestadora entregue el DTO completo y pase la validación del serializador DRF."""
        estructura = obtener_estructura_qr_lote(
            self.lote,
            base_url="https://cafepergamo.com",
            nivel_visibilidad="PUBLICA",
            incluir_imagen_base64=True,
        )

        self.assertEqual(estructura["identificador_qr"], "QR-LOT-QR-001")
        self.assertEqual(estructura["lote_codigo"], "LOT-QR-001")
        self.assertEqual(estructura["lote_id"], self.lote.id)
        self.assertEqual(estructura["payload_url"], f"/trazabilidad/lote/{self.lote.codigo}/")
        self.assertEqual(estructura["url_absoluta"], f"https://cafepergamo.com/trazabilidad/lote/{self.lote.codigo}/")
        self.assertEqual(estructura["nivel_visibilidad"], "PUBLICA")
        self.assertEqual(estructura["version_qr"], "1.0")
        self.assertEqual(estructura["formato"], "PNG")
        self.assertTrue(estructura["imagen_base64"].startswith("data:image/png;base64,"))

        # Validación formal del serializador DRF
        serializer = EstructuraCodigoQRSerializer(data=estructura)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        datos_validados = serializer.validated_data
        self.assertEqual(datos_validados["identificador_qr"], "QR-LOT-QR-001")
        self.assertEqual(datos_validados["nivel_visibilidad"], "PUBLICA")

    def test_control_visibilidad_opciones_permitidas_y_rechazo_invalidas(self):
        """Verifica el soporte para niveles PUBLICA y PRIVADA y el rechazo de valores desconocidos."""
        est_pub = obtener_estructura_qr_lote(self.lote, nivel_visibilidad="PUBLICA", incluir_imagen_base64=False)
        self.assertEqual(est_pub["nivel_visibilidad"], "PUBLICA")

        est_priv = obtener_estructura_qr_lote(self.lote, nivel_visibilidad="PRIVADA", incluir_imagen_base64=False)
        self.assertEqual(est_priv["nivel_visibilidad"], "PRIVADA")

        with self.assertRaises(ValidationError) as ctx:
            obtener_estructura_qr_lote(self.lote, nivel_visibilidad="CONFIDENCIAL")
        self.assertIn("nivel_visibilidad", ctx.exception.message_dict)

    def test_error_al_solicitar_qr_de_lote_inexistente_o_codigo_vacio(self):
        """Comprueba captura adecuada de excepciones ante lotes inexistentes o códigos vacíos."""
        with self.assertRaises(ValidationError):
            generar_identificador_qr_lote("")

        with self.assertRaises(ValidationError):
            generar_identificador_qr_lote("   ")

        with self.assertRaises(ValidationError):
            generar_identificador_qr_lote(999999)  # ID inexistente


class CodigoQRPersistenciaTests(TestCase):
    """
    Pruebas unitarias y de persistencia para HU18-ST5 (SCRUM-176):
    Persistir la asociación entre lote y código QR.

    Criterios de Aceptación HU-18:
    1. El QR debe ser único por lote.
    2. El QR debe respetar el nivel de visibilidad de la información (pública / privada).
    """

    def setUp(self):
        self.municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first()
        if not self.municipio:
            self.municipio = Municipio.objects.first()

        self.productor_uuid = uuid.uuid4()
        self.finca = Finca.objects.create(
            nombre="Hacienda El Cedral",
            municipio=self.municipio,
            vereda="La Esmeralda",
            productor_id=self.productor_uuid,
            latitud=Decimal("7.315000"),
            longitud=Decimal("-72.485000"),
        )
        self.variedad = VariedadCafe.objects.create(
            nombre="Geisha Especial", especie="Arábica", activo=True
        )
        self.proceso = ProcesoBeneficio.objects.create(
            codigo="HONEY", nombre="Honey Dorado", activo=True
        )
        self.estado_disponible = EstadoLote.objects.create(
            codigo="DISPONIBLE", nombre="Disponible", activo=True
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha=date(2026, 9, 10),
            cantidad_total=Decimal("3000.00"),
            cantidad_disponible=Decimal("2500.00"),
        )
        self.lote = Lote(
            codigo="LOT-QR-P01",
            cosecha=self.cosecha,
            proceso_beneficio=self.proceso,
            estado_lote=self.estado_disponible,
            cantidad=Decimal("800.00"),
            activo=True,
        )
        self.lote._skip_auto_qr = True
        self.lote.save()

    def test_persistencia_asociacion_exitosa_uno_a_uno(self):
        """Verifica que asociar_codigo_qr_a_lote persista correctamente en fincas_codigo_qr_lote."""
        qr = asociar_codigo_qr_a_lote(
            lote_o_id=self.lote,
            nivel_visibilidad=VISIBILIDAD_QR_PUBLICA,
        )

        self.assertIsNotNone(qr.id)
        self.assertEqual(qr.lote, self.lote)
        self.assertEqual(qr.identificador, "QR-LOT-QR-P01")
        self.assertEqual(qr.nivel_visibilidad, VISIBILIDAD_QR_PUBLICA)
        self.assertEqual(qr.payload_url, f"/trazabilidad/lote/{self.lote.codigo}/")
        self.assertTrue(qr.imagen_base64.startswith("data:image/png;base64,"))
        self.assertTrue(qr.activo)

        # Propiedades del modelo Lote
        self.assertTrue(self.lote.tiene_codigo_qr)
        self.assertEqual(self.lote.identificador_qr, "QR-LOT-QR-P01")
        self.assertEqual(self.lote.codigo_qr, qr)

    def test_unicidad_estricta_un_solo_qr_por_lote(self):
        """Criterio de Aceptación 1: Unicidad estricta 1:1 en BD. Intentar crear un segundo QR para el mismo lote es rechazado."""
        asociar_codigo_qr_a_lote(lote_o_id=self.lote)

        with self.assertRaises((IntegrityError, ValidationError)):
            CodigoQRLote.objects.create(
                lote=self.lote,
                identificador="QR-LOT-OTRO-ID",
                nivel_visibilidad=VISIBILIDAD_QR_PUBLICA,
                payload_url=f"/trazabilidad/lote/{self.lote.codigo}/",
            )

    def test_unicidad_estricta_identificador_no_repetido_en_otros_lotes(self):
        """Criterio de Aceptación 1: Dos lotes distintos no pueden tener el mismo identificador QR."""
        asociar_codigo_qr_a_lote(lote_o_id=self.lote)

        lote2 = Lote(
            codigo="LOT-QR-P02",
            cosecha=self.cosecha,
            proceso_beneficio=self.proceso,
            estado_lote=self.estado_disponible,
            cantidad=Decimal("300.00"),
            activo=True,
        )
        lote2._skip_auto_qr = True
        lote2.save()

        with self.assertRaises((IntegrityError, ValidationError)):
            CodigoQRLote.objects.create(
                lote=lote2,
                identificador="QR-LOT-QR-P01",  # Identificador ya en uso por self.lote
                nivel_visibilidad=VISIBILIDAD_QR_PUBLICA,
                payload_url=f"/trazabilidad/lote/{lote2.codigo}/",
            )

    def test_idempotencia_asociar_codigo_qr(self):
        """Verifica que invocar asociar_codigo_qr_a_lote múltiples veces no duplica filas y actualiza metadatos."""
        qr1 = asociar_codigo_qr_a_lote(lote_o_id=self.lote, nivel_visibilidad=VISIBILIDAD_QR_PUBLICA)
        self.assertEqual(CodigoQRLote.objects.filter(lote=self.lote).count(), 1)

        # Segunda llamada cambiando visibilidad
        qr2 = asociar_codigo_qr_a_lote(lote_o_id=self.lote, nivel_visibilidad=VISIBILIDAD_QR_PRIVADA)
        self.assertEqual(CodigoQRLote.objects.filter(lote=self.lote).count(), 1)
        self.assertEqual(qr1.id, qr2.id)
        self.assertEqual(qr2.nivel_visibilidad, VISIBILIDAD_QR_PRIVADA)

    def test_actualizar_visibilidad_codigo_qr(self):
        """Criterio de Aceptación 2: Control de visibilidad pública/privada persistida en BD."""
        qr = asociar_codigo_qr_a_lote(lote_o_id=self.lote, nivel_visibilidad=VISIBILIDAD_QR_PUBLICA)
        self.assertEqual(qr.nivel_visibilidad, VISIBILIDAD_QR_PUBLICA)

        # Actualizar a PRIVADA
        actualizado = actualizar_visibilidad_codigo_qr(lote_o_id=self.lote, nuevo_nivel=VISIBILIDAD_QR_PRIVADA)
        self.assertEqual(actualizado.nivel_visibilidad, VISIBILIDAD_QR_PRIVADA)

        qr.refresh_from_db()
        self.assertEqual(qr.nivel_visibilidad, VISIBILIDAD_QR_PRIVADA)

        # Rechazar nivel desconocido
        with self.assertRaises(ValidationError):
            actualizar_visibilidad_codigo_qr(lote_o_id=self.lote, nuevo_nivel="SECRETO")

    def test_obtener_codigo_qr_lote_servicio(self):
        """Verifica la recuperación segura del objeto persistido CodigoQRLote."""
        self.assertIsNone(obtener_codigo_qr_lote(self.lote))

        qr_creado = asociar_codigo_qr_a_lote(lote_o_id=self.lote)
        qr_recuperado = obtener_codigo_qr_lote(self.lote)

        self.assertIsNotNone(qr_recuperado)
        self.assertEqual(qr_recuperado.id, qr_creado.id)
        self.assertEqual(qr_recuperado.identificador, "QR-LOT-QR-P01")

    def test_eliminacion_en_cascada_al_eliminar_lote(self):
        """Verifica integridad referencial: al eliminarse el Lote, se elimina en cascada su CodigoQRLote."""
        qr = asociar_codigo_qr_a_lote(lote_o_id=self.lote)
        qr_id = qr.id
        self.assertTrue(CodigoQRLote.objects.filter(id=qr_id).exists())

        self.lote.delete()
        self.assertFalse(CodigoQRLote.objects.filter(id=qr_id).exists())


class CodigoQRGeneracionAutomaticaTests(TestCase):
    """
    Batería de pruebas automatizadas para HU18-ST1 (SCRUM-174):
    Implementar la generación automática del QR al crear o actualizar lote.

    Criterios de Aceptación y Reglas de Negocio:
    1. Generación automática e inmediata al crear un lote vía servicio de dominio `crear_lote()`.
    2. Generación automática transparente en el ciclo de guardado ORM `Lote.save()`.
    3. Sincronización automática de metadatos (identificador, payload y regeneración de imagen)
       cuando muta el código del lote.
    4. Idempotencia y optimización de cómputo: no regenerar la imagen QR si el código no cambió.
    5. Servicio de actualización `actualizar_lote()` con sincronización transaccional del QR y balance de cosecha.
    6. Servicio de sincronización `sincronizar_o_generar_qr_lote()` sobre lotes preexistentes sin QR.
    7. Extensión de `obtener_codigo_qr_lote(..., auto_generar=True)`.
    8. Consistencia de código generado automáticamente y su identificador QR asociado.
    9. Exposición del estado del QR en la respuesta de la API `POST /fincas/api/lotes/`.
    """

    def setUp(self):
        self.municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first()
        if not self.municipio:
            self.municipio = Municipio.objects.create(
                codigo="54820",
                nombre="Toledo",
                departamento="Norte de Santander",
                latitud=Decimal("7.3100"),
                longitud=Decimal("-72.4830"),
                activo=True,
            )

        self.productor_id = uuid.uuid4()
        self.finca = Finca.objects.create(
            nombre="Finca La Trazabilidad QR",
            productor_id=self.productor_id,
            municipio=self.municipio,
            latitud=Decimal("7.3150"),
            longitud=Decimal("-72.4800"),
            activo=True,
        )
        self.variedad = VariedadCafe.objects.create(
            nombre="Castillo Tambo", especie="Arábica", activo=True
        )
        self.proceso = ProcesoBeneficio.objects.create(
            codigo="LAVADO_AUTO", nombre="Lavado Controlado", activo=True
        )
        self.estado_disponible = EstadoLote.objects.create(
            codigo="DISPONIBLE", nombre="Disponible", activo=True
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha=date(2026, 9, 20),
            cantidad_total=Decimal("4000.00"),
            cantidad_disponible=Decimal("3500.00"),
            activo=True,
        )

    def test_generacion_automatica_con_servicio_crear_lote(self):
        """Verifica que crear un lote con el servicio crear_lote genere inmediatamente su código QR."""
        lote = crear_lote(
            cosecha_id=self.cosecha.pk,
            cantidad=Decimal("150.00"),
            codigo="LOTAUTO01",
            proceso_beneficio_id=self.proceso.pk,
        )

        self.assertTrue(lote.tiene_codigo_qr)
        self.assertEqual(lote.identificador_qr, "QR-LOTAUTO01")

        qr = CodigoQRLote.objects.filter(lote=lote).first()
        self.assertIsNotNone(qr)
        self.assertEqual(qr.identificador, "QR-LOTAUTO01")
        self.assertEqual(qr.payload_url, "/trazabilidad/lote/LOTAUTO01/")
        self.assertEqual(qr.nivel_visibilidad, VISIBILIDAD_QR_PUBLICA)
        self.assertTrue(qr.imagen_base64.startswith("data:image/png;base64,"))
        self.assertTrue(qr.activo)

    def test_generacion_automatica_en_guardado_orm(self):
        """Verifica que Lote.objects.create genere y persista el QR automáticamente en el ciclo de guardado."""
        lote = Lote.objects.create(
            codigo="LOTORM02",
            cosecha=self.cosecha,
            proceso_beneficio=self.proceso,
            estado_lote=self.estado_disponible,
            cantidad=Decimal("80.00"),
            activo=True,
        )

        self.assertTrue(lote.tiene_codigo_qr)
        self.assertEqual(lote.identificador_qr, "QR-LOTORM02")
        qr = CodigoQRLote.objects.filter(lote=lote).first()
        self.assertIsNotNone(qr)
        self.assertEqual(qr.payload_url, "/trazabilidad/lote/LOTORM02/")

    def test_sincronizacion_automatica_al_mutar_codigo_lote(self):
        """Verifica que al modificar el código del lote, el QR sincronice su identificador, URL y regenere la imagen."""
        lote = crear_lote(
            cosecha_id=self.cosecha.pk,
            cantidad=Decimal("90.00"),
            codigo="LOTMUTARA",
            proceso_beneficio_id=self.proceso.pk,
        )
        qr_original = lote.codigo_qr
        imagen_original = qr_original.imagen_base64

        # Mutación del código del lote
        lote.codigo = "LOTMUTARB"
        lote.save()

        lote.refresh_from_db()
        qr_actualizado = CodigoQRLote.objects.get(lote=lote)

        self.assertEqual(qr_actualizado.identificador, "QR-LOTMUTARB")
        self.assertEqual(qr_actualizado.payload_url, "/trazabilidad/lote/LOTMUTARB/")
        self.assertTrue(qr_actualizado.imagen_base64.startswith("data:image/png;base64,"))
        # La imagen se regeneró para codificar el nuevo enlace
        self.assertNotEqual(qr_actualizado.imagen_base64, imagen_original)

    def test_idempotencia_actualizacion_lote_sin_cambio_codigo(self):
        """Verifica que modificar atributos del lote sin cambiar el código mantenga la misma imagen y metadatos sin sobrecosto."""
        lote = crear_lote(
            cosecha_id=self.cosecha.pk,
            cantidad=Decimal("110.00"),
            codigo="LOTIDEMP01",
            proceso_beneficio_id=self.proceso.pk,
        )
        qr_original = lote.codigo_qr
        qr_id_original = qr_original.id
        imagen_original = qr_original.imagen_base64

        # Modificación de atributos que no afectan el código ni el QR
        lote.cantidad = Decimal("105.00")
        lote.precio_referencial = Decimal("24500.00")
        lote.save()

        qr_despues = CodigoQRLote.objects.get(lote=lote)
        self.assertEqual(qr_despues.id, qr_id_original)
        self.assertEqual(qr_despues.imagen_base64, imagen_original)
        self.assertEqual(qr_despues.identificador, "QR-LOTIDEMP01")

    def test_servicio_actualizar_lote_sincroniza_qr_y_ajusta_cosecha(self):
        """Verifica que el servicio actualizar_lote actualice datos, descuente de cosecha y sincronice el QR."""
        lote = crear_lote(
            cosecha_id=self.cosecha.pk,
            cantidad=Decimal("100.00"),
            codigo="LOTSRV01",
            proceso_beneficio_id=self.proceso.pk,
        )
        saldo_antes = Cosecha.objects.get(pk=self.cosecha.pk).cantidad_disponible

        # Aumentar 50 kg y cambiar código
        lote_actualizado = actualizar_lote(
            lote_o_id=lote,
            codigo="LOTSRV02",
            cantidad=Decimal("150.00"),
            precio_referencial=Decimal("26000.00"),
        )

        self.assertEqual(lote_actualizado.codigo, "LOTSRV02")
        self.assertEqual(lote_actualizado.cantidad, Decimal("150.00"))
        self.assertEqual(lote_actualizado.precio_referencial, Decimal("26000.00"))

        # Descuento en cosecha
        self.cosecha.refresh_from_db()
        self.assertEqual(self.cosecha.cantidad_disponible, saldo_antes - Decimal("50.00"))

        # QR sincronizado
        qr = CodigoQRLote.objects.get(lote=lote_actualizado)
        self.assertEqual(qr.identificador, "QR-LOTSRV02")
        self.assertEqual(qr.payload_url, "/trazabilidad/lote/LOTSRV02/")

    def test_actualizar_lote_validaciones_de_negocio(self):
        """Verifica que actualizar_lote rechace códigos inválidos, duplicados o cantidades no válidas."""
        lote1 = crear_lote(
            cosecha_id=self.cosecha.pk,
            cantidad=Decimal("50.00"),
            codigo="LOTEVAL01",
        )
        crear_lote(
            cosecha_id=self.cosecha.pk,
            cantidad=Decimal("50.00"),
            codigo="LOTEVAL02",
        )

        # Código duplicado
        with self.assertRaises(ValidationError):
            actualizar_lote(lote_o_id=lote1, codigo="LOTEVAL02")

        # Código no alfanumérico
        with self.assertRaises(ValidationError):
            actualizar_lote(lote_o_id=lote1, codigo="COD@INVALIDO")

        # Cantidad negativa
        with self.assertRaises(ValidationError):
            actualizar_lote(lote_o_id=lote1, cantidad=Decimal("-10.00"))

        # Incremento que supera saldo disponible de la cosecha
        with self.assertRaises(ValidationError):
            actualizar_lote(lote_o_id=lote1, cantidad=Decimal("99999.00"))

    def test_sincronizar_o_generar_qr_en_lote_preexistente_sin_qr(self):
        """Verifica que sincronizar_o_generar_qr_lote genere el QR para lotes existentes que carezcan de él."""
        lote = Lote(
            codigo="LOTLEGACY01",
            cosecha=self.cosecha,
            proceso_beneficio=self.proceso,
            estado_lote=self.estado_disponible,
            cantidad=Decimal("120.00"),
            activo=True,
        )
        lote._skip_auto_qr = True
        lote.save()

        self.assertFalse(lote.tiene_codigo_qr)
        self.assertIsNone(lote.identificador_qr)

        qr_generado = sincronizar_o_generar_qr_lote(lote)
        self.assertIsNotNone(qr_generado)
        self.assertEqual(qr_generado.identificador, "QR-LOTLEGACY01")
        self.assertTrue(lote.tiene_codigo_qr)

    def test_obtener_codigo_qr_lote_con_auto_generar_true(self):
        """Verifica que obtener_codigo_qr_lote(..., auto_generar=True) cree el QR bajo demanda si falta."""
        lote = Lote(
            codigo="LOTONDEMAND01",
            cosecha=self.cosecha,
            proceso_beneficio=self.proceso,
            estado_lote=self.estado_disponible,
            cantidad=Decimal("130.00"),
            activo=True,
        )
        lote._skip_auto_qr = True
        lote.save()

        self.assertIsNone(obtener_codigo_qr_lote(lote, auto_generar=False))

        qr_creado = obtener_codigo_qr_lote(lote, auto_generar=True)
        self.assertIsNotNone(qr_creado)
        self.assertEqual(qr_creado.identificador, "QR-LOTONDEMAND01")

    def test_crear_lote_sin_codigo_genera_qr_consistente_con_codigo_automatico(self):
        """Verifica que cuando crear_lote autogenera el código del lote, el QR se cree consistente con él."""
        lote = crear_lote(
            cosecha_id=self.cosecha.pk,
            cantidad=Decimal("45.00"),
            proceso_beneficio_id=self.proceso.pk,
        )

        self.assertTrue(lote.codigo.startswith("L"))
        self.assertTrue(lote.tiene_codigo_qr)
        self.assertEqual(lote.identificador_qr, f"QR-{lote.codigo}")
        self.assertEqual(lote.codigo_qr.payload_url, f"/trazabilidad/lote/{lote.codigo}/")

    @patch("fincas.views.Usuario")
    def test_api_crear_lote_refleja_codigo_qr_generado(self, mock_usuario_model):
        """Verifica que el endpoint REST POST /fincas/api/lotes/ devuelva tiene_codigo_qr e identificador_qr."""
        client = Client()
        productor_id = uuid.uuid4()
        mock_usuario_model.objects.filter.return_value.first.return_value = MagicMock(id=productor_id)

        finca = Finca.objects.create(
            nombre="Finca API QR Test",
            productor_id=productor_id,
            municipio=self.municipio,
        )
        cosecha = Cosecha.objects.create(
            finca=finca,
            fecha_cosecha="2026-06-01",
            cantidad_total=Decimal("200.00"),
        )

        url_api = reverse("api_lote_crear")
        response = client.post(
            url_api,
            {"cosecha": cosecha.pk, "cantidad": "60.00", "codigo": "LOTAPIQR01"},
            content_type="application/json",
            **_jwt_bearer_headers(),
        )

        self.assertEqual(response.status_code, 201)
        data = response.json()
        self.assertEqual(data["codigo"], "LOTAPIQR01")
        self.assertTrue(data.get("tiene_codigo_qr"))
        self.assertEqual(data.get("identificador_qr"), "QR-LOTAPIQR01")

        lote = Lote.objects.get(codigo="LOTAPIQR01")
        self.assertTrue(lote.tiene_codigo_qr)
        self.assertEqual(lote.identificador_qr, "QR-LOTAPIQR01")


@_lotes_publicados
class CodigoQRConsultaFichaTests(TestCase):
    """
    Batería de pruebas automatizadas para HU18-ST3 (SCRUM-177):
    Crear la vista o endpoint de consulta de ficha digital desde el QR.

    Criterios de Aceptación y Escenarios:
    1. Resolución de lote por identificador formal 'QR-<CODIGO>'.
    2. Resolución polimórfica por código de lote directo.
    3. Rechazo y manejo de errores ante QR inexistente o inactivo.
    4. Rechazo ante lote inactivo.
    5. Soporte en el servicio de dominio `obtener_ficha_consolidada_lote()` por identificador QR.
    6. Vista Web de Escaneo `GET /trazabilidad/qr/<identificador>/`:
       - Respuesta 200 OK con plantilla `fincas/ficha_digital.html`.
       - Indicadores visuales de escaneo QR y renderizado de la imagen Base64.
       - Registro de auditoría con tipo CONSULTA_WEB y canal 'escaneo_qr'.
       - Respuesta 404 con plantilla de error ante QR no encontrado.
    7. Endpoint REST `GET /fincas/api/qr/<identificador>/`:
       - Respuesta 200 OK con DTO consolidado y nodo `codigo_qr`.
       - Registro de auditoría con tipo CONSULTA_API y canal 'api_qr'.
       - Respuesta 404 NOT FOUND ante QR inexistente o inactivo.
    """

    def setUp(self):
        self.client = Client()
        self.municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first()
        if not self.municipio:
            self.municipio = Municipio.objects.create(
                codigo="54820",
                nombre="Toledo",
                departamento="Norte de Santander",
                latitud=Decimal("7.3100"),
                longitud=Decimal("-72.4830"),
                activo=True,
            )

        self.productor_id = uuid.uuid4()
        self.finca = Finca.objects.create(
            nombre="Hacienda San Isidro QR",
            productor_id=self.productor_id,
            municipio=self.municipio,
            latitud=Decimal("7.3120"),
            longitud=Decimal("-72.4810"),
            activo=True,
        )
        self.variedad = VariedadCafe.objects.create(
            nombre="Geisha", especie="Arábica", activo=True
        )
        self.proceso = ProcesoBeneficio.objects.create(
            codigo="HONEY_QR", nombre="Honey Amarillo", activo=True
        )
        self.estado_disponible = EstadoLote.objects.create(
            codigo="DISPONIBLE", nombre="Disponible", activo=True
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha=date(2026, 9, 25),
            cantidad_total=Decimal("5000.00"),
            cantidad_disponible=Decimal("4800.00"),
            activo=True,
        )
        self.lote = crear_lote(
            cosecha_id=self.cosecha.pk,
            cantidad=Decimal("200.00"),
            codigo="LOTCONSULTA01",
            proceso_beneficio_id=self.proceso.pk,
        )
        self.qr = self.lote.codigo_qr

    def test_resolver_lote_desde_qr_por_identificador_formal(self):
        """Verifica que resolver_lote_desde_qr resuelva correctamente por 'QR-<CODIGO>'."""
        qr_obj, lote_obj = resolver_lote_desde_qr("QR-LOTCONSULTA01")
        self.assertEqual(qr_obj.pk, self.qr.pk)
        self.assertEqual(lote_obj.pk, self.lote.pk)
        self.assertEqual(lote_obj.codigo, "LOTCONSULTA01")

    def test_resolver_lote_desde_qr_por_codigo_directo(self):
        """Verifica resolución polimórfica si se suministra el código de lote directamente."""
        qr_obj, lote_obj = resolver_lote_desde_qr("LOTCONSULTA01")
        self.assertEqual(qr_obj.pk, self.qr.pk)
        self.assertEqual(lote_obj.pk, self.lote.pk)

    def test_resolver_lote_desde_qr_inexistente_lanza_validation_error(self):
        """Verifica que resolver_lote_desde_qr lance ValidationError ante QR desconocido."""
        with self.assertRaises(ValidationError):
            resolver_lote_desde_qr("QR-INEXISTENTE999")

    def test_resolver_lote_desde_qr_inactivo_lanza_validation_error(self):
        """Verifica que un código QR inactivo sea rechazado para consulta."""
        self.qr.activo = False
        self.qr.save()

        with self.assertRaises(ValidationError):
            resolver_lote_desde_qr("QR-LOTCONSULTA01")

    def test_resolver_lote_desde_qr_con_lote_inactivo_lanza_validation_error(self):
        """Verifica que un lote inactivo sea rechazado para consulta desde QR."""
        self.lote.activo = False
        self.lote.save()

        with self.assertRaises(ValidationError):
            resolver_lote_desde_qr("QR-LOTCONSULTA01")

    def test_obtener_ficha_consolidada_lote_por_identificador_qr(self):
        """Verifica que obtener_ficha_consolidada_lote acepte el identificador QR y retorne la ficha completa."""
        ficha = obtener_ficha_consolidada_lote("QR-LOTCONSULTA01")
        self.assertEqual(ficha["codigo"], "LOTCONSULTA01")
        self.assertEqual(ficha["identificador_qr"], "QR-LOTCONSULTA01")
        self.assertTrue(ficha["tiene_codigo_qr"])
        self.assertEqual(ficha["finca"]["nombre"], "Hacienda San Isidro QR")

    def test_vista_web_escanear_qr_exitoso_200_ok_y_template(self):
        """Verifica que GET /trazabilidad/qr/<identificador>/ redirija a login si es anónimo y responda 200 OK con sesión."""
        url = reverse("trazabilidad_qr_web", kwargs={"identificador": "QR-LOTCONSULTA01"})
        anon = self.client.get(url)
        self.assertEqual(anon.status_code, 302)
        self.assertIn(reverse("login"), anon.url)

        _iniciar_sesion_comprador(self.client)
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "fincas/ficha_digital.html")
        self.assertTrue(response.context.get("es_escaneo_qr"))
        self.assertEqual(response.context.get("codigo_qr").identificador, "QR-LOTCONSULTA01")
        self.assertContains(response, "LOTCONSULTA01")
        self.assertContains(response, "Hacienda San Isidro QR")
        self.assertContains(response, "Consulta vía Escaneo QR")
        self.assertContains(response, "QR Certificado Activo")

    def test_vista_web_escanear_qr_registra_auditoria_en_bitacora(self):
        """Verifica que el escaneo web con sesión registre auditoría en BitacoraFichaDigital con canal escaneo_qr."""
        _iniciar_sesion_comprador(self.client)
        url = reverse("trazabilidad_qr_web", kwargs={"identificador": "QR-LOTCONSULTA01"})
        self.client.get(url)

        registro = BitacoraFichaDigital.objects.filter(
            lote=self.lote, tipo_evento=BitacoraFichaDigital.TIPO_CONSULTA_WEB
        ).order_by("-creado_en").first()

        self.assertIsNotNone(registro)
        self.assertEqual(registro.usuario_identificador, "Público / Escaneo QR")
        self.assertEqual(registro.detalles.get("canal"), "escaneo_qr")
        self.assertEqual(registro.detalles.get("identificador_qr"), "QR-LOTCONSULTA01")

    def test_vista_web_escanear_qr_no_encontrado_responde_404_con_template_error(self):
        """Verifica que consultar un QR inexistente con sesión responda 404 y use ficha_digital_error.html."""
        _iniciar_sesion_comprador(self.client)
        url = reverse("trazabilidad_qr_web", kwargs={"identificador": "QR-DESCONOCIDO"})
        response = self.client.get(url)

        self.assertEqual(response.status_code, 404)
        self.assertTemplateUsed(response, "fincas/ficha_digital_error.html")
        self.assertContains(response, "Ficha Digital No Disponible", status_code=404)

    def test_api_consultar_ficha_desde_qr_200_ok_con_datos_completos(self):
        """Verifica que GET /fincas/api/qr/<identificador>/ responda 200 OK con la ficha y metadatos de QR."""
        url = reverse("api_consultar_ficha_desde_qr", kwargs={"identificador": "QR-LOTCONSULTA01"})
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["codigo"], "LOTCONSULTA01")
        self.assertEqual(data["cantidad_kg"], "200.00")
        self.assertEqual(data["finca"]["nombre"], "Hacienda San Isidro QR")
        self.assertEqual(data["variedad"]["nombre"], "Geisha")
        self.assertEqual(data["proceso_beneficio"]["nombre"], "Honey Amarillo")

        # Metadatos del QR adjuntos en la respuesta API
        self.assertIn("codigo_qr", data)
        qr_info = data["codigo_qr"]
        self.assertEqual(qr_info["identificador"], "QR-LOTCONSULTA01")
        self.assertEqual(qr_info["payload_url"], "/trazabilidad/lote/LOTCONSULTA01/")
        self.assertEqual(qr_info["nivel_visibilidad"], VISIBILIDAD_QR_PUBLICA)
        self.assertTrue(qr_info["activo"])
        self.assertTrue(qr_info["imagen_base64"].startswith("data:image/png;base64,"))

    def test_api_consultar_ficha_desde_qr_registra_auditoria(self):
        """Verifica que la consulta API vía QR registre auditoría con tipo CONSULTA_API y canal api_qr."""
        url = reverse("api_consultar_ficha_desde_qr", kwargs={"identificador": "QR-LOTCONSULTA01"})
        self.client.get(url)

        registro = BitacoraFichaDigital.objects.filter(
            lote=self.lote, tipo_evento=BitacoraFichaDigital.TIPO_CONSULTA_API
        ).order_by("-creado_en").first()

        self.assertIsNotNone(registro)
        self.assertEqual(registro.detalles.get("canal"), "api_qr")
        self.assertEqual(registro.detalles.get("identificador_qr"), "QR-LOTCONSULTA01")

    def test_api_consultar_ficha_desde_qr_inactivo_o_inexistente_responde_404(self):
        """Verifica que consultar un QR inexistente o inactivo por API responda 404 NOT FOUND."""
        url_inexistente = reverse(
            "api_consultar_ficha_desde_qr", kwargs={"identificador": "QR-NO-EXISTE-404"}
        )
        resp_inexistente = self.client.get(url_inexistente)
        self.assertEqual(resp_inexistente.status_code, 404)
        self.assertIn("error", resp_inexistente.json())

        # Inactivar QR y verificar 404
        self.qr.activo = False
        self.qr.save()
        url_inactivo = reverse(
            "api_consultar_ficha_desde_qr", kwargs={"identificador": "QR-LOTCONSULTA01"}
        )
        resp_inactivo = self.client.get(url_inactivo)
        self.assertEqual(resp_inactivo.status_code, 404)
        self.assertIn("error", resp_inactivo.json())


@_lotes_publicados
class CodigoQRControlVisibilidadTests(_RbacWebTestMixin, TestCase):
    """
    Batería de pruebas automatizadas para HU18-ST4 (SCRUM-178):
    Aplicar control de visibilidad en la ficha digital accesible desde el QR.

    Criterios de Aceptación y Escenarios:
    1. Reglas de negocio del servicio `verificar_permiso_visibilidad_qr`:
       - Visibilidad PUBLICA: Acceso permitido para cualquier usuario anónimo o externo.
       - Visibilidad PRIVADA: Acceso restringido para anónimos o terceros; irrestricto para el productor dueño.
    2. Enmascaramiento y sanitización mediante `sanitizar_ficha_por_visibilidad`:
       - Usuarios no propietarios no visualizan datos sensibles del productor (número y tipo de documento).
       - El productor propietario conserva los datos completos.
    3. Vista Web de Escaneo `GET /trazabilidad/qr/<identificador>/`:
       - Si es PRIVADA y el usuario es anónimo: responde HTTP 403 Forbidden y renderiza `fincas/ficha_digital_privada.html`.
       - Si es PUBLICA y el usuario es anónimo: responde HTTP 200 OK con `fincas/ficha_digital.html`.
       - Si es PRIVADA y el usuario es el dueño: responde HTTP 200 OK con `fincas/ficha_digital.html`.
    4. Endpoint REST `GET /fincas/api/qr/<identificador>/`:
       - Si es PRIVADA y el usuario es anónimo: responde HTTP 403 Forbidden.
       - Si es PRIVADA y el usuario es el dueño: responde HTTP 200 OK con datos completos.
       - Si es PUBLICA: responde HTTP 200 OK con datos enmascarados para anónimos.
    5. Actualización de Visibilidad REST `POST /fincas/api/lotes/<pk>/qr/visibilidad/`:
       - Productor dueño actualiza exitosamente a 'PRIVADA' o 'PUBLICA' (200 OK).
       - Usuario no propietario es rechazado con 403 Forbidden.
       - Solicitud anónima es rechazada con 401 Unauthorized.
       - Valor de visibilidad inválido responde 400 Bad Request.
    6. Conmutación Web `POST /fincas/lotes/<pk>/qr/visibilidad/`:
       - Productor dueño conmuta visibilidad y es redirigido con mensaje de éxito (302 Redirect).
       - Tercero o anónimo es rechazado apropiadamente.
    """

    def setUp(self):
        self._parchear_rbac_web()
        self.client = Client()
        self.municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first()
        if not self.municipio:
            self.municipio = Municipio.objects.create(
                codigo="54820",
                nombre="Toledo",
                departamento="Norte de Santander",
                latitud=Decimal("7.3100"),
                longitud=Decimal("-72.4830"),
                activo=True,
            )

        self.productor_id = uuid.uuid4()
        self.otro_productor_id = uuid.uuid4()

        self.finca = Finca.objects.create(
            nombre="Hacienda El Secreto QR",
            productor_id=self.productor_id,
            municipio=self.municipio,
            latitud=Decimal("7.3150"),
            longitud=Decimal("-72.4850"),
            activo=True,
        )
        self.variedad = VariedadCafe.objects.create(
            nombre="Bourbon Rosado", especie="Arábica", activo=True
        )
        self.proceso = ProcesoBeneficio.objects.create(
            codigo="LAVADO_VIS", nombre="Lavado Clásico", activo=True
        )
        self.estado_disponible = EstadoLote.objects.create(
            codigo="DISPONIBLE", nombre="Disponible", activo=True
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha=date(2026, 10, 1),
            cantidad_total=Decimal("3000.00"),
            cantidad_disponible=Decimal("2500.00"),
            activo=True,
        )
        self.lote = crear_lote(
            cosecha_id=self.cosecha.pk,
            cantidad=Decimal("500.00"),
            codigo="LOTVISIBILIDAD01",
            proceso_beneficio_id=self.proceso.pk,
        )
        self.qr = self.lote.codigo_qr

    def test_servicio_verificar_permiso_visibilidad_publica(self):
        """Verifica que un QR con visibilidad PUBLICA permita el acceso tanto anónimo como de cualquier usuario."""
        self.qr.nivel_visibilidad = CodigoQRLote.VISIBILIDAD_PUBLICA
        self.qr.save()

        # Usuario anónimo (None)
        puede_acceder, es_propietario, motivo = verificar_permiso_visibilidad_qr(self.qr, None)
        self.assertTrue(puede_acceder)
        self.assertFalse(es_propietario)

        # Tercero
        puede_acceder, es_propietario, motivo = verificar_permiso_visibilidad_qr(self.qr, self.otro_productor_id)
        self.assertTrue(puede_acceder)
        self.assertFalse(es_propietario)

        # Productor propietario
        puede_acceder, es_propietario, motivo = verificar_permiso_visibilidad_qr(self.qr, self.productor_id)
        self.assertTrue(puede_acceder)
        self.assertTrue(es_propietario)

    def test_servicio_verificar_permiso_visibilidad_privada(self):
        """Verifica que un QR con visibilidad PRIVADA niegue el acceso a anónimos y terceros, pero lo permita al dueño."""
        self.qr.nivel_visibilidad = CodigoQRLote.VISIBILIDAD_PRIVADA
        self.qr.save()

        # Anónimo
        puede_acceder, es_propietario, motivo = verificar_permiso_visibilidad_qr(self.qr, None)
        self.assertFalse(puede_acceder)
        self.assertFalse(es_propietario)
        self.assertIn("Acceso restringido", motivo)

        # Tercero
        puede_acceder, es_propietario, motivo = verificar_permiso_visibilidad_qr(self.qr, self.otro_productor_id)
        self.assertFalse(puede_acceder)
        self.assertFalse(es_propietario)

        # Dueño
        puede_acceder, es_propietario, motivo = verificar_permiso_visibilidad_qr(self.qr, self.productor_id)
        self.assertTrue(puede_acceder)
        self.assertTrue(es_propietario)

    def test_servicio_sanitizar_ficha_por_visibilidad(self):
        """Verifica que la sanitización oculte datos sensibles de identidad a no propietarios."""
        ficha_mock = {
            "id": self.lote.pk,
            "codigo": self.lote.codigo,
            "productor": {
                "nombre": "Juan Pérez",
                "numero_documento": "1098765432",
                "tipo_documento": "CC",
            },
        }
        # Caso no propietario: oculta documento
        sanitizada_publica = sanitizar_ficha_por_visibilidad(ficha_mock, self.qr, es_propietario=False)
        self.assertIsNone(sanitizada_publica["productor"]["numero_documento"])
        self.assertIsNone(sanitizada_publica["productor"]["tipo_documento"])
        self.assertEqual(sanitizada_publica["productor"]["nombre"], "Juan Pérez")
        self.assertFalse(sanitizada_publica["es_propietario"])

        # Caso propietario: conserva documento
        sanitizada_propietario = sanitizar_ficha_por_visibilidad(ficha_mock, self.qr, es_propietario=True)
        self.assertEqual(sanitizada_propietario["productor"]["numero_documento"], "1098765432")
        self.assertEqual(sanitizada_propietario["productor"]["tipo_documento"], "CC")
        self.assertTrue(sanitizada_propietario["es_propietario"])

    def test_web_escanear_qr_publica_acceso_anonimo_exitoso(self):
        """GET /trazabilidad/qr/<identificador>/ con QR PUBLICA redirige al login si es anónimo y responde 200 OK con sesión."""
        self.qr.nivel_visibilidad = CodigoQRLote.VISIBILIDAD_PUBLICA
        self.qr.save()

        url = reverse("trazabilidad_qr_web", kwargs={"identificador": self.qr.identificador})
        anon = self.client.get(url)
        self.assertEqual(anon.status_code, 302)
        self.assertIn(reverse("login"), anon.url)

        _iniciar_sesion_comprador(self.client)
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "fincas/ficha_digital.html")
        self.assertContains(response, self.lote.codigo)

    def test_web_escanear_qr_privada_anonimo_retorna_403_pantalla_privada(self):
        """GET /trazabilidad/qr/<identificador>/ con QR PRIVADA redirige a anónimo al login y retorna 403 a terceros con sesión."""
        self.qr.nivel_visibilidad = CodigoQRLote.VISIBILIDAD_PRIVADA
        self.qr.save()

        url = reverse("trazabilidad_qr_web", kwargs={"identificador": self.qr.identificador})
        anon = self.client.get(url)
        self.assertEqual(anon.status_code, 302)
        self.assertIn(reverse("login"), anon.url)

        _iniciar_sesion_comprador(self.client)
        response = self.client.get(url)

        self.assertEqual(response.status_code, 403)
        self.assertTemplateUsed(response, "fincas/ficha_digital_privada.html")
        self.assertContains(response, "Ficha Digital Privada", status_code=403)
        self.assertContains(response, "visibilidad privada", status_code=403)
        self.assertContains(response, self.lote.codigo, status_code=403)

    def test_web_escanear_qr_privada_productor_propietario_acceso_exitoso(self):
        """GET /trazabilidad/qr/<identificador>/ con QR PRIVADA y dueño autenticado responde 200 OK."""
        self.qr.nivel_visibilidad = CodigoQRLote.VISIBILIDAD_PRIVADA
        self.qr.save()

        _iniciar_sesion_productor(self.client, self.productor_id)
        url = reverse("trazabilidad_qr_web", kwargs={"identificador": self.qr.identificador})
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "fincas/ficha_digital.html")

    def test_api_consultar_qr_publica_anonimo_exitoso_y_enmascarado(self):
        """GET /fincas/api/qr/<identificador>/ con QR PUBLICA responde 200 OK y oculta documento del productor."""
        self.qr.nivel_visibilidad = CodigoQRLote.VISIBILIDAD_PUBLICA
        self.qr.save()

        url = reverse("api_consultar_ficha_desde_qr", kwargs={"identificador": self.qr.identificador})
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["codigo_qr"]["nivel_visibilidad"], "PUBLICA")
        self.assertFalse(data["es_propietario"])

    def test_api_consultar_qr_privada_anonimo_retorna_403(self):
        """GET /fincas/api/qr/<identificador>/ con QR PRIVADA responde 403 FORBIDDEN para usuarios no autorizados."""
        self.qr.nivel_visibilidad = CodigoQRLote.VISIBILIDAD_PRIVADA
        self.qr.save()

        url = reverse("api_consultar_ficha_desde_qr", kwargs={"identificador": self.qr.identificador})
        response = self.client.get(url)

        self.assertEqual(response.status_code, 403)
        self.assertIn("error", response.json())

    def test_api_consultar_qr_privada_propietario_retorna_200(self):
        """GET /fincas/api/qr/<identificador>/ con QR PRIVADA responde 200 OK para el productor propietario."""
        self.qr.nivel_visibilidad = CodigoQRLote.VISIBILIDAD_PRIVADA
        self.qr.save()

        _iniciar_sesion_productor(self.client, self.productor_id)
        url = reverse("api_consultar_ficha_desde_qr", kwargs={"identificador": self.qr.identificador})
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["es_propietario"])
        self.assertEqual(data["codigo_qr"]["nivel_visibilidad"], "PRIVADA")

    @patch("fincas.views.Usuario")
    def test_api_actualizar_visibilidad_propietario_exitoso(self, mock_usuario_model):
        """POST /fincas/api/lotes/<pk>/qr/visibilidad/ permite al dueño actualizar visibilidad a PRIVADA."""
        mock_usuario_model.objects.filter.return_value.first.return_value = MagicMock(id=self.productor_id)
        url = reverse("api_lote_qr_visibilidad", kwargs={"pk": self.lote.pk})
        response = self.client.post(
            url,
            data=json.dumps({"nivel_visibilidad": "PRIVADA"}),
            content_type="application/json",
            **_jwt_bearer_headers(),
        )

        self.assertEqual(response.status_code, 200)
        self.qr.refresh_from_db()
        self.assertEqual(self.qr.nivel_visibilidad, CodigoQRLote.VISIBILIDAD_PRIVADA)

    @patch("fincas.views.Usuario")
    def test_api_actualizar_visibilidad_no_propietario_retorna_403(self, mock_usuario_model):
        """POST /fincas/api/lotes/<pk>/qr/visibilidad/ rechaza a productores que no sean dueños con 403 FORBIDDEN."""
        mock_usuario_model.objects.filter.return_value.first.return_value = MagicMock(id=self.otro_productor_id)
        url = reverse("api_lote_qr_visibilidad", kwargs={"pk": self.lote.pk})
        response = self.client.post(
            url,
            data=json.dumps({"nivel_visibilidad": "PRIVADA"}),
            content_type="application/json",
            **_jwt_bearer_headers(),
        )

        self.assertEqual(response.status_code, 403)
        self.assertIn("error", response.json())

    def test_api_actualizar_visibilidad_sin_autenticacion_retorna_401(self):
        """POST /fincas/api/lotes/<pk>/qr/visibilidad/ rechaza peticiones anónimas con 401 UNAUTHORIZED."""
        url = reverse("api_lote_qr_visibilidad", kwargs={"pk": self.lote.pk})
        response = self.client.post(
            url,
            data=json.dumps({"nivel_visibilidad": "PRIVADA"}),
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 401)

    @patch("fincas.views.Usuario")
    def test_api_actualizar_visibilidad_valor_invalido_retorna_400(self, mock_usuario_model):
        """POST /fincas/api/lotes/<pk>/qr/visibilidad/ con nivel inválido retorna 400 BAD REQUEST."""
        mock_usuario_model.objects.filter.return_value.first.return_value = MagicMock(id=self.productor_id)
        url = reverse("api_lote_qr_visibilidad", kwargs={"pk": self.lote.pk})
        response = self.client.post(
            url,
            data=json.dumps({"nivel_visibilidad": "CONFIDENCIAL"}),
            content_type="application/json",
            **_jwt_bearer_headers(),
        )

        self.assertEqual(response.status_code, 400)

    def test_web_cambiar_visibilidad_conmuta_exitosamente(self):
        """POST /fincas/lotes/<pk>/qr/visibilidad/ conmuta la visibilidad de PUBLICA a PRIVADA para el dueño."""
        _iniciar_sesion_productor(self.client, self.productor_id)
        url = reverse("lote_qr_visibilidad_web", kwargs={"pk": self.lote.pk})
        response = self.client.post(url, follow=False)

        self.assertEqual(response.status_code, 302)
        self.qr.refresh_from_db()
        self.assertEqual(self.qr.nivel_visibilidad, CodigoQRLote.VISIBILIDAD_PRIVADA)


class CodigoQRVisualizacionGestionTests(_RbacWebTestMixin, TestCase):
    """
    Batería de pruebas automatizadas para HU18-ST6 (SCRUM-179):
    Incluir la visualización del QR en la interfaz de gestión del lote.

    Criterios de Aceptación y Escenarios:
    1. Vista 'Mis Lotes' (mis_lotes_view):
       - El contexto 'lotes_info' provee el objeto 'codigo_qr' sincronizado.
       - La tabla de lotes renderiza el badge de visibilidad del QR (Público / Privado).
       - Se incluye el botón interactivo de apertura de modal QR en la columna de acciones.
       - El modal del QR renderiza la imagen matricial Base64, el identificador formal y el conmutador de visibilidad.
    2. Vista de Detalle de Lote (detalle_lote_view):
       - Se incluye la sección 'seccion-codigo-qr' con la visualización gráfica del código QR.
       - Se visualiza el identificador formal, el badge de nivel de visibilidad y el enlace directo de escaneo.
       - Permite conmutar la visibilidad entre Pública y Privada directamente desde la pantalla de detalle.
    3. Auto-sincronización resiliente:
       - Si un lote preexistente carece de registro QR en base de datos, las vistas de gestión lo auto-generan
         al consultarlo para garantizar que el caficultor siempre disponga de su código QR.
    """

    def setUp(self):
        self._parchear_rbac_web()
        self.client = Client()
        self.municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first()
        if not self.municipio:
            self.municipio = Municipio.objects.create(
                codigo="54820",
                nombre="Toledo",
                departamento="Norte de Santander",
                latitud=Decimal("7.3100"),
                longitud=Decimal("-72.4830"),
                activo=True,
            )

        self.productor_id = uuid.uuid4()
        _iniciar_sesion_productor(self.client, self.productor_id)

        self.finca = Finca.objects.create(
            nombre="Finca La Esperanza QR",
            productor_id=self.productor_id,
            municipio=self.municipio,
            latitud=Decimal("7.3110"),
            longitud=Decimal("-72.4810"),
            activo=True,
        )
        self.variedad = VariedadCafe.objects.create(
            nombre="Castillo", especie="Arábica", activo=True
        )
        self.proceso = ProcesoBeneficio.objects.create(
            codigo="NATURAL_GEST", nombre="Natural Clásico", activo=True
        )
        self.estado_disponible = EstadoLote.objects.create(
            codigo="DISPONIBLE", nombre="Disponible", activo=True
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha=date(2026, 10, 10),
            cantidad_total=Decimal("4000.00"),
            cantidad_disponible=Decimal("3500.00"),
            activo=True,
        )
        self.lote = crear_lote(
            cosecha_id=self.cosecha.pk,
            cantidad=Decimal("500.00"),
            codigo="LOTGESTIONQR01",
            proceso_beneficio_id=self.proceso.pk,
        )
        self.qr = self.lote.codigo_qr

    def test_mis_lotes_incluye_codigo_qr_en_lotes_info_y_modal(self):
        """mis_lotes_view incluye el QR en el contexto y renderiza el modal interactivo con imagen y datos."""
        response = self.client.get(reverse("mis_lotes"))
        self.assertEqual(response.status_code, 200)

        # Contexto
        lotes_info = response.context["lotes_info"]
        self.assertEqual(len(lotes_info), 1)
        self.assertIsNotNone(lotes_info[0]["codigo_qr"])
        self.assertEqual(lotes_info[0]["codigo_qr"].identificador, "QR-LOTGESTIONQR01")

        # Renderizado en tabla y modal
        self.assertContains(response, "LOTGESTIONQR01")
        self.assertContains(response, f"modalQRLote{self.lote.id}")
        self.assertContains(response, "QR-LOTGESTIONQR01")
        self.assertContains(response, "Público")
        self.assertContains(response, self.qr.imagen_base64)

    def test_mis_lotes_refleja_badge_privado_cuando_qr_es_privado(self):
        """mis_lotes_view refleja visualmente la visibilidad privada configurada."""
        self.qr.nivel_visibilidad = CodigoQRLote.VISIBILIDAD_PRIVADA
        self.qr.save()

        response = self.client.get(reverse("mis_lotes"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Privado")
        self.assertContains(response, "Hacer Público")

    def test_detalle_lote_incluye_seccion_codigo_qr(self):
        """detalle_lote_view renderiza la sección 'seccion-codigo-qr' con la imagen y controles del QR."""
        url = reverse("lote_detalle", kwargs={"pk": self.lote.pk})
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "id=\"seccion-codigo-qr\"")
        self.assertContains(response, "Código QR de Trazabilidad")
        self.assertContains(response, "QR-LOTGESTIONQR01")
        self.assertContains(response, "Visibilidad Pública")
        self.assertContains(response, self.qr.imagen_base64)
        self.assertContains(response, "Ver Ficha Digital (Escaneo)")

    def test_detalle_lote_auto_sincroniza_qr_si_no_existia(self):
        """detalle_lote_view genera y asocia el QR automáticamente si no existía previamente."""
        self.qr.delete()
        self.lote.refresh_from_db()
        self.assertFalse(self.lote.tiene_codigo_qr)

        url = reverse("lote_detalle", kwargs={"pk": self.lote.pk})
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.lote.refresh_from_db()
        self.assertTrue(self.lote.tiene_codigo_qr)
        self.assertEqual(self.lote.codigo_qr.identificador, "QR-LOTGESTIONQR01")
        self.assertContains(response, "QR-LOTGESTIONQR01")


@_lotes_publicados
class CodigoQRDescargaImpresionTests(_RbacWebTestMixin, TestCase):
    """
    Batería de pruebas automatizadas para HU18-ST7 (SCRUM-180):
    Permitir descargar o imprimir el QR del lote.

    Criterios de Aceptación y Escenarios:
    1. Servicio 'obtener_bytes_descarga_qr_lote':
       - Genera bytes de imagen PNG válidos (firma de archivo \x89PNG\r\n\x1a\n).
       - Retorna nombre de archivo canónico '{identificador}.png'.
       - Soporta resolución tanto por instancia/ID de Lote como por identificador formal 'QR-<CODIGO>'.
    2. Endpoint/Vista de Descarga 'descargar_qr_lote_view':
       - GET /fincas/lotes/<pk>/qr/descargar/ retorna HTTP 200 con Content-Type: image/png y Content-Disposition: attachment.
       - GET /fincas/qr/<identificador>/descargar/ retorna imagen descargable para acceso público.
       - Si el QR está configurado como PRIVADA y quien solicita no es el propietario, retorna HTTP 403 Forbidden.
       - Si quien solicita el QR privado es el productor dueño autenticado, retorna HTTP 200 con la imagen adjunta.
       - QR inexistente retorna HTTP 404 Not Found.
    3. Vista de Etiqueta Imprimible 'imprimir_etiqueta_qr_view':
       - GET /fincas/lotes/<pk>/qr/imprimir/ renderiza plantilla 'fincas/etiqueta_qr_lote.html'.
       - Incluye los datos esenciales: código de lote, finca, municipio, variedad, proceso, cantidad, QR Base64.
       - Si el QR es PRIVADO y el usuario es anónimo o externo, retorna HTTP 403 Forbidden.
       - Si el QR es PRIVADO y el usuario es el dueño autenticado, retorna HTTP 200 con la plantilla de etiqueta.
    4. Integración en Interfaces:
       - Modal de 'Mis Lotes' y tarjeta de 'Detalle de Lote' contienen los hipervínculos hacia descargar e imprimir.
    """

    def setUp(self):
        self._parchear_rbac_web()
        self.client = Client()
        self.municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first()
        if not self.municipio:
            self.municipio = Municipio.objects.create(
                codigo="54820",
                nombre="Toledo",
                departamento="Norte de Santander",
                latitud=Decimal("7.3100"),
                longitud=Decimal("-72.4830"),
                activo=True,
            )

        self.productor_id = uuid.uuid4()
        self.otro_productor_id = uuid.uuid4()

        self.finca = Finca.objects.create(
            nombre="Hacienda El Paraíso QR",
            productor_id=self.productor_id,
            municipio=self.municipio,
            latitud=Decimal("7.3125"),
            longitud=Decimal("-72.4820"),
            activo=True,
        )
        self.variedad = VariedadCafe.objects.create(
            nombre="Caturra", especie="Arábica", activo=True
        )
        self.proceso = ProcesoBeneficio.objects.create(
            codigo="WASHED_ST7", nombre="Lavado Gourmet", activo=True
        )
        self.estado_disponible = EstadoLote.objects.create(
            codigo="DISPONIBLE", nombre="Disponible", activo=True
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha=date(2026, 10, 15),
            cantidad_total=Decimal("6000.00"),
            cantidad_disponible=Decimal("5500.00"),
            activo=True,
        )
        self.lote = crear_lote(
            cosecha_id=self.cosecha.pk,
            cantidad=Decimal("500.00"),
            codigo="LOTDESCARGA01",
            proceso_beneficio_id=self.proceso.pk,
        )
        self.qr = self.lote.codigo_qr

    def test_servicio_obtener_bytes_descarga_qr_lote_valido(self):
        """El servicio genera bytes PNG con el encabezado estándar y el nombre '{identificador}.png'."""
        png_bytes, nombre_archivo, qr_obj, lote_obj = obtener_bytes_descarga_qr_lote(self.lote)

        self.assertTrue(png_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(nombre_archivo, f"{self.qr.identificador}.png")
        self.assertEqual(qr_obj.pk, self.qr.pk)
        self.assertEqual(lote_obj.pk, self.lote.pk)

    def test_servicio_obtener_bytes_descarga_por_identificador_formal(self):
        """El servicio resuelve por el identificador formal 'QR-<CODIGO>' y genera la imagen correspondiente."""
        png_bytes, nombre_archivo, qr_obj, lote_obj = obtener_bytes_descarga_qr_lote(self.qr.identificador)

        self.assertTrue(png_bytes.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(nombre_archivo, "QR-LOTDESCARGA01.png")
        self.assertEqual(lote_obj.codigo, "LOTDESCARGA01")

    def test_vista_descargar_qr_por_pk_exitoso(self):
        """GET /fincas/lotes/<pk>/qr/descargar/ retorna la imagen PNG con Content-Disposition: attachment."""
        _iniciar_sesion_productor(self.client, self.productor_id)
        url = reverse("lote_qr_descargar", kwargs={"pk": self.lote.pk})
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertIn('attachment; filename="QR-LOTDESCARGA01.png"', response["Content-Disposition"])
        self.assertTrue(response.content.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_vista_descargar_qr_por_identificador_publico_anonimo(self):
        """GET /fincas/qr/<identificador>/descargar/ permite a usuarios anónimos descargar si es PUBLICA."""
        self.qr.nivel_visibilidad = CodigoQRLote.VISIBILIDAD_PUBLICA
        self.qr.save()

        url = reverse("qr_descargar_directo", kwargs={"identificador": self.qr.identificador})
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertIn("attachment;", response["Content-Disposition"])

    def test_vista_descargar_qr_privado_anonimo_retorna_403(self):
        """GET descarga sobre un lote PRIVADO niega el acceso a anónimos con HTTP 403 Forbidden."""
        self.qr.nivel_visibilidad = CodigoQRLote.VISIBILIDAD_PRIVADA
        self.qr.save()

        url = reverse("lote_qr_descargar", kwargs={"pk": self.lote.pk})
        response = self.client.get(url)

        self.assertEqual(response.status_code, 403)

    def test_vista_descargar_qr_privado_propietario_retorna_200(self):
        """GET descarga sobre un lote PRIVADO permite la descarga al productor dueño autenticado."""
        self.qr.nivel_visibilidad = CodigoQRLote.VISIBILIDAD_PRIVADA
        self.qr.save()

        _iniciar_sesion_productor(self.client, self.productor_id)
        url = reverse("lote_qr_descargar", kwargs={"pk": self.lote.pk})
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")

    def test_vista_descargar_qr_inexistente_retorna_404(self):
        """Solicitud de descarga con identificador inexistente retorna HTTP 404 Not Found."""
        url = reverse("qr_descargar_directo", kwargs={"identificador": "QR-INEXISTENTE-999"})
        response = self.client.get(url)

        self.assertEqual(response.status_code, 404)

    def test_vista_imprimir_etiqueta_publica_renderiza_plantilla(self):
        """GET /fincas/lotes/<pk>/qr/imprimir/ renderiza la plantilla 'fincas/etiqueta_qr_lote.html'."""
        _iniciar_sesion_productor(self.client, self.productor_id)
        url = reverse("lote_qr_imprimir", kwargs={"pk": self.lote.pk})
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "fincas/etiqueta_qr_lote.html")
        self.assertContains(response, self.lote.codigo)
        self.assertContains(response, self.finca.nombre)
        self.assertContains(response, self.qr.identificador)
        self.assertContains(response, "Imprimir Etiqueta")
        self.assertContains(response, "window.print()")

    def test_vista_imprimir_etiqueta_privada_anonimo_retorna_403(self):
        """Petición anónima a etiqueta de lote PRIVADO retorna 403 y plantilla privada."""
        self.qr.nivel_visibilidad = CodigoQRLote.VISIBILIDAD_PRIVADA
        self.qr.save()

        url = reverse("lote_qr_imprimir", kwargs={"pk": self.lote.pk})
        response = self.client.get(url)

        self.assertEqual(response.status_code, 403)
        self.assertTemplateUsed(response, "fincas/ficha_digital_privada.html")

    def test_vista_imprimir_etiqueta_privada_propietario_retorna_200(self):
        """Productor dueño autenticado puede imprimir la etiqueta de su lote privado (200 OK)."""
        self.qr.nivel_visibilidad = CodigoQRLote.VISIBILIDAD_PRIVADA
        self.qr.save()

        _iniciar_sesion_productor(self.client, self.productor_id)
        url = reverse("lote_qr_imprimir", kwargs={"pk": self.lote.pk})
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, "fincas/etiqueta_qr_lote.html")

    def test_interfaces_incluyen_enlaces_descarga_e_impresion(self):
        """Tanto 'Mis Lotes' como 'Detalle de Lote' contienen los enlaces a descargar e imprimir."""
        _iniciar_sesion_productor(self.client, self.productor_id)

        # Mis lotes
        resp_mis_lotes = self.client.get(reverse("mis_lotes"))
        self.assertEqual(resp_mis_lotes.status_code, 200)
        self.assertContains(resp_mis_lotes, reverse("lote_qr_descargar", kwargs={"pk": self.lote.pk}))
        self.assertContains(resp_mis_lotes, reverse("lote_qr_imprimir", kwargs={"pk": self.lote.pk}))

        # Detalle de lote
        resp_detalle = self.client.get(reverse("lote_detalle", kwargs={"pk": self.lote.pk}))
        self.assertEqual(resp_detalle.status_code, 200)
        self.assertContains(resp_detalle, reverse("lote_qr_descargar", kwargs={"pk": self.lote.pk}))
        self.assertContains(resp_detalle, reverse("lote_qr_imprimir", kwargs={"pk": self.lote.pk}))


@_lotes_publicados
class CodigoQRCertificacionUnicidadE2ETests(_RbacWebTestMixin, TestCase):
    """
    Batería de pruebas automatizadas para HU18-ST8 (SCRUM-181):
    Validar unicidad y correcto funcionamiento del QR por lote.

    Criterios de Aceptación y Certificación:
    1. Unicidad Estricta (1:1):
       - Cada lote tiene exactamente un código QR único (restricción OneToOneField).
       - Intentar crear un segundo registro de CodigoQRLote para el mismo lote lanza IntegrityError.
       - La unicidad del identificador formal ('QR-<CODIGO>') es absoluta entre distintos lotes.
       - La función de asociación 'asociar_codigo_qr_a_lote' es estrictamente idempotente.
    2. Consistencia en Actualización de Lote:
       - Modificar el código de un lote mantiene la unicidad y actualiza el identificador del QR.
    3. Ciclo de Vida Completo E2E (Trazabilidad y Funcionamiento):
       - Fase 1 (Creación): Registro automático del QR al crear el lote.
       - Fase 2 (Escaneo Web): Consulta pública de la ficha digital y registro en bitácora (CONSULTA_WEB).
       - Fase 3 (Consulta API REST): Consumo por escáner de aplicación móvil (CONSULTA_API).
       - Fase 4 (Seguridad y Visibilidad): Conmutación a PRIVADA con bloqueo inmediato a anónimos (403)
         y acceso irrestricto al productor dueño.
       - Fase 5 (Descarga Física): Emisión del archivo PNG en alta definición con Content-Disposition.
       - Fase 6 (Rotulado e Impresión): Renderizado de la etiqueta física con datos de origen y QR.
       - Fase 7 (Trazabilidad Inmutable): Auditoría íntegra y ordenada en la BitacoraFichaDigital.
    4. Aislamiento Multi-Productor:
       - Productores no propietarios no pueden descargar ni consultar lotes privados ajenos.
    """

    def setUp(self):
        self._parchear_rbac_web()
        self.client = Client()
        self.municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first()
        if not self.municipio:
            self.municipio = Municipio.objects.create(
                codigo="54820",
                nombre="Toledo",
                departamento="Norte de Santander",
                latitud=Decimal("7.3100"),
                longitud=Decimal("-72.4830"),
                activo=True,
            )

        self.productor_id = uuid.uuid4()
        self.productor_ajeno_id = uuid.uuid4()

        self.finca = Finca.objects.create(
            nombre="Hacienda San José Certificación",
            productor_id=self.productor_id,
            municipio=self.municipio,
            latitud=Decimal("7.3130"),
            longitud=Decimal("-72.4815"),
            activo=True,
        )
        self.variedad = VariedadCafe.objects.create(
            nombre="Typica", especie="Arábica", activo=True
        )
        self.proceso = ProcesoBeneficio.objects.create(
            codigo="HONEY_CERT", nombre="Honey Rojo", activo=True
        )
        self.estado_disponible = EstadoLote.objects.create(
            codigo="DISPONIBLE", nombre="Disponible", activo=True
        )
        self.cosecha = Cosecha.objects.create(
            finca=self.finca,
            variedad=self.variedad,
            fecha_cosecha=date(2026, 10, 20),
            cantidad_total=Decimal("8000.00"),
            cantidad_disponible=Decimal("7500.00"),
            activo=True,
        )
        self.lote = crear_lote(
            cosecha_id=self.cosecha.pk,
            cantidad=Decimal("500.00"),
            codigo="LOTCERT01",
            proceso_beneficio_id=self.proceso.pk,
        )
        self.qr = self.lote.codigo_qr

    def test_unicidad_estricta_un_solo_qr_por_lote(self):
        """Verifica que no sea posible crear un segundo CodigoQRLote para el mismo lote (ValidationError o IntegrityError)."""
        with self.assertRaises((ValidationError, IntegrityError)):
            CodigoQRLote.objects.create(
                lote=self.lote,
                identificador="QR-DUPLICADO-ERR",
                payload_url="/trazabilidad/lote/DUPLICADO/",
                nivel_visibilidad=CodigoQRLote.VISIBILIDAD_PUBLICA,
            )

    def test_unicidad_identificador_no_duplicable_entre_lotes(self):
        """Verifica que dos lotes distintos no puedan compartir el mismo identificador de QR (ValidationError o IntegrityError)."""
        lote2 = crear_lote(
            cosecha_id=self.cosecha.pk,
            cantidad=Decimal("200.00"),
            codigo="LOTCERT02",
            proceso_beneficio_id=self.proceso.pk,
        )

        with self.assertRaises((ValidationError, IntegrityError)):
            lote2.codigo_qr.identificador = self.qr.identificador
            lote2.codigo_qr.save()

    def test_asociar_codigo_qr_a_lote_idempotente_garantiza_unicidad(self):
        """Invocaciones sucesivas de 'asociar_codigo_qr_a_lote' retornan el mismo registro sin duplicar."""
        qr1 = asociar_codigo_qr_a_lote(lote_o_id=self.lote)
        qr2 = asociar_codigo_qr_a_lote(lote_o_id=self.lote)

        self.assertEqual(qr1.pk, qr2.pk)
        self.assertEqual(qr1.identificador, "QR-LOTCERT01")
        self.assertEqual(CodigoQRLote.objects.filter(lote=self.lote).count(), 1)

    def test_actualizar_codigo_lote_mantiene_consistencia_y_unicidad_qr(self):
        """Modificar el código del lote actualiza sincronizadamente el identificador del QR conservando unicidad."""
        lote_actualizado = actualizar_lote(lote_o_id=self.lote, codigo="LOTCERTRENOMBRADO")
        self.assertEqual(lote_actualizado.codigo, "LOTCERTRENOMBRADO")

        self.qr.refresh_from_db()
        self.assertEqual(self.qr.identificador, "QR-LOTCERTRENOMBRADO")
        self.assertEqual(self.qr.payload_url, "/trazabilidad/lote/LOTCERTRENOMBRADO/")

    def test_ciclo_completo_e2e_trazabilidad_qr(self):
        """
        Ejecuta el ciclo de vida completo E2E de un código QR:
        Creación -> Escaneo Web -> Consulta API -> Cambio de Visibilidad -> Descarga PNG -> Impresión -> Auditoría.
        """
        # Fase 1: Creación automática verificada
        self.assertTrue(self.lote.tiene_codigo_qr)
        self.assertEqual(self.qr.identificador, "QR-LOTCERT01")
        self.assertEqual(self.qr.nivel_visibilidad, CodigoQRLote.VISIBILIDAD_PUBLICA)

        # Fase 2: Escaneo Web (anónimo va a login; con sesión ve ficha)
        url_scan_web = reverse("trazabilidad_qr_web", kwargs={"identificador": self.qr.identificador})
        resp_anon = self.client.get(url_scan_web)
        self.assertEqual(resp_anon.status_code, 302)
        self.assertIn(reverse("login"), resp_anon.url)

        cliente_comprador = Client()
        _iniciar_sesion_comprador(cliente_comprador)
        resp_web = cliente_comprador.get(url_scan_web)
        self.assertEqual(resp_web.status_code, 200)
        self.assertTemplateUsed(resp_web, "fincas/ficha_digital.html")

        # Fase 3: Consulta API REST Consolidada
        url_scan_api = reverse("api_consultar_ficha_desde_qr", kwargs={"identificador": self.qr.identificador})
        resp_api = self.client.get(url_scan_api)
        self.assertEqual(resp_api.status_code, 200)
        data_api = resp_api.json()
        self.assertEqual(data_api["codigo"], "LOTCERT01")
        self.assertEqual(data_api["codigo_qr"]["identificador"], "QR-LOTCERT01")
        self.assertFalse(data_api["es_propietario"])

        # Fase 4: Modificación de Visibilidad a PRIVADA
        _iniciar_sesion_productor(self.client, self.productor_id)
        url_vis = reverse("lote_qr_visibilidad_web", kwargs={"pk": self.lote.pk})
        resp_toggle = self.client.post(url_vis, {"nivel_visibilidad": "PRIVADA"}, follow=False)
        self.assertEqual(resp_toggle.status_code, 302)
        self.qr.refresh_from_db()
        self.assertEqual(self.qr.nivel_visibilidad, CodigoQRLote.VISIBILIDAD_PRIVADA)

        # Validación de bloqueo a anónimos (redirige al login) y a terceros con sesión (403)
        cliente_anonimo = Client()
        resp_anon_web = cliente_anonimo.get(url_scan_web)
        self.assertEqual(resp_anon_web.status_code, 302)
        self.assertIn(reverse("login"), resp_anon_web.url)

        resp_tercero_web = cliente_comprador.get(url_scan_web)
        self.assertEqual(resp_tercero_web.status_code, 403)
        self.assertTemplateUsed(resp_tercero_web, "fincas/ficha_digital_privada.html")

        resp_anon_api = cliente_anonimo.get(url_scan_api)
        self.assertEqual(resp_anon_api.status_code, 403)

        # Validación de acceso al productor dueño
        resp_owner_web = self.client.get(url_scan_web)
        self.assertEqual(resp_owner_web.status_code, 200)

        # Fase 5: Descarga de imagen física PNG
        url_descarga = reverse("lote_qr_descargar", kwargs={"pk": self.lote.pk})
        resp_descarga = self.client.get(url_descarga)
        self.assertEqual(resp_descarga.status_code, 200)
        self.assertEqual(resp_descarga["Content-Type"], "image/png")
        self.assertTrue(resp_descarga.content.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertIn('filename="QR-LOTCERT01.png"', resp_descarga["Content-Disposition"])

        # Fase 6: Rotulado e Impresión de Etiqueta
        url_imprimir = reverse("lote_qr_imprimir", kwargs={"pk": self.lote.pk})
        resp_imprimir = self.client.get(url_imprimir)
        self.assertEqual(resp_imprimir.status_code, 200)
        self.assertTemplateUsed(resp_imprimir, "fincas/etiqueta_qr_lote.html")
        self.assertContains(resp_imprimir, "QR-LOTCERT01")
        self.assertContains(resp_imprimir, "window.print()")

        # Fase 7: Auditoría Inmutable en Bitácora
        auditorias = BitacoraFichaDigital.objects.filter(lote=self.lote).order_by("creado_en", "id")
        self.assertTrue(auditorias.filter(tipo_evento=BitacoraFichaDigital.TIPO_CONSULTA_WEB).exists())
        self.assertTrue(auditorias.filter(tipo_evento=BitacoraFichaDigital.TIPO_CONSULTA_API).exists())

    def test_aislamiento_entre_productores_y_seguridad_qr(self):
        """Un productor ajeno no puede descargar el QR privado ni conmutar la visibilidad de otro lote."""
        self.qr.nivel_visibilidad = CodigoQRLote.VISIBILIDAD_PRIVADA
        self.qr.save()

        # Iniciar sesión como otro productor
        _iniciar_sesion_productor(self.client, self.productor_ajeno_id)

        # Intento de descarga de QR privado ajeno -> 403
        url_descarga = reverse("lote_qr_descargar", kwargs={"pk": self.lote.pk})
        resp_descarga = self.client.get(url_descarga)
        self.assertEqual(resp_descarga.status_code, 403)

        # Intento de cambio de visibilidad de lote ajeno -> Redirigido o error
        url_vis = reverse("lote_qr_visibilidad_web", kwargs={"pk": self.lote.pk})
        resp_vis = self.client.post(url_vis, {"nivel_visibilidad": "PUBLICA"})
        self.assertEqual(resp_vis.status_code, 302)

        self.qr.refresh_from_db()
        self.assertEqual(self.qr.nivel_visibilidad, CodigoQRLote.VISIBILIDAD_PRIVADA)


class UrlPublicaCodigoQRTests(TestCase):
    """
    HU18 (SCRUM-22) - El QR debe ser escaneable desde un celular.

    Un QR que solo codifica la ruta relativa ('/trazabilidad/lote/<CODIGO>/') no
    abre nada al escanearse. El contenido del QR debe ser la URL absoluta del
    dominio público (variable de entorno QR_BASE_URL), y los QR ya guardados con ruta
    relativa deben poder regenerarse (comando `sincronizar_qr_lotes`).
    """

    DOMINIO = "https://cafe-pergamo.onrender.com"

    def setUp(self):
        municipio = Municipio.objects.filter(
            nombre="Toledo", departamento="Norte de Santander"
        ).first()
        finca = Finca.objects.create(
            nombre="Finca URL QR",
            productor_id=uuid.uuid4(),
            municipio=municipio,
            activo=True,
        )
        variedad = VariedadCafe.objects.create(nombre="Castillo URL", especie="Arábica", activo=True)
        cosecha = Cosecha.objects.create(
            finca=finca,
            variedad=variedad,
            fecha_cosecha=date(2026, 10, 20),
            cantidad_total=Decimal("1000.00"),
            cantidad_disponible=Decimal("1000.00"),
            activo=True,
        )
        with _entorno_qr(""):
            self.lote = crear_lote(
                cosecha_id=cosecha.pk, cantidad=Decimal("100.00"), codigo="LOTEURL01"
            )

    @_entorno_qr("")
    def test_sin_dominio_configurado_el_payload_es_ruta_relativa(self):
        self.assertEqual(
            construir_payload_qr_lote(self.lote), "/trazabilidad/lote/LOTEURL01/"
        )

    @_entorno_qr(DOMINIO)
    def test_con_dominio_configurado_el_payload_es_url_absoluta(self):
        self.assertEqual(
            construir_payload_qr_lote(self.lote),
            f"{self.DOMINIO}/trazabilidad/lote/LOTEURL01/",
        )

    @_entorno_qr(DOMINIO + "/")
    def test_barra_final_del_dominio_no_duplica_separador(self):
        self.assertEqual(
            construir_payload_qr_lote(self.lote),
            f"{self.DOMINIO}/trazabilidad/lote/LOTEURL01/",
        )

    @_entorno_qr(DOMINIO)
    def test_base_url_explicita_tiene_prioridad_sobre_la_configuracion(self):
        self.assertEqual(
            construir_payload_qr_lote(self.lote, base_url="http://192.168.1.15:8000"),
            "http://192.168.1.15:8000/trazabilidad/lote/LOTEURL01/",
        )

    def test_qr_existente_con_ruta_relativa_se_regenera_al_configurar_dominio(self):
        qr_antes = CodigoQRLote.objects.get(lote=self.lote)
        self.assertEqual(qr_antes.payload_url, "/trazabilidad/lote/LOTEURL01/")
        imagen_antes = qr_antes.imagen_base64

        with _entorno_qr(self.DOMINIO):
            sincronizar_o_generar_qr_lote(self.lote)

        qr_despues = CodigoQRLote.objects.get(lote=self.lote)
        self.assertEqual(
            qr_despues.payload_url, f"{self.DOMINIO}/trazabilidad/lote/LOTEURL01/"
        )
        self.assertNotEqual(qr_despues.imagen_base64, imagen_antes)
        self.assertEqual(CodigoQRLote.objects.filter(lote=self.lote).count(), 1)

    def test_comando_sincronizar_qr_lotes_actualiza_y_es_idempotente(self):
        from io import StringIO

        with _entorno_qr(self.DOMINIO):
            salida = StringIO()
            call_command("sincronizar_qr_lotes", stdout=salida)
            self.assertIn("1 actualizados de 1 lotes", salida.getvalue())
            self.assertEqual(
                CodigoQRLote.objects.get(lote=self.lote).payload_url,
                f"{self.DOMINIO}/trazabilidad/lote/LOTEURL01/",
            )

            segunda = StringIO()
            call_command("sincronizar_qr_lotes", stdout=segunda)
            self.assertIn("0 actualizados de 1 lotes", segunda.getvalue())

    @_entorno_qr(DOMINIO)
    def test_la_imagen_descargable_codifica_la_url_publica(self):
        with patch("fincas.services.qrcode.QRCode") as qr_mock:
            qr_mock.return_value.make_image.return_value.save = lambda buf, **kw: buf.write(b"PNG")
            obtener_bytes_descarga_qr_lote(self.lote)
        qr_mock.return_value.add_data.assert_called_with(
            f"{self.DOMINIO}/trazabilidad/lote/LOTEURL01/"
        )

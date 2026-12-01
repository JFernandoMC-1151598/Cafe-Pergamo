"""
Rutas URL del módulo de Fincas - CAFÉ PÉRGAMO
Subtarea: SCRUM-95 / HU07-ST1: Diseñar el campo opcional de coordenadas para georreferenciación.
Subtarea: SCRUM-96: Guardar georreferenciación en backend.
Subtarea: SCRUM-92 / HU06-ST6: Listar fincas registradas por productor.
Subtarea: SCRUM-142 / HU13-ST2: Implementar servicio/API para registrar lotes.
Subtarea: SCRUM-144 / HU13: Crear formulario o pantalla de registro de lotes
(incluye también la ruta de registro de cosechas, complemento necesario).
Subtarea: SCRUM-155 / HU15-ST1: Implementar persistencia de características
físicas y de calidad del lote.
Subtarea: SCRUM-148 / HU14-ST1 y SCRUM-149 / HU14-ST2: registro e historial
de etapas de beneficio del lote.
"""

from django.urls import path
from . import views

urlpatterns = [
    # Interfaz Web de Fincas (HU-06 / HU-07)
    path('registro/', views.registrar_finca_view, name='finca_registro'),
    path('mis-fincas/', views.mis_fincas_view, name='mis_fincas'),

    # Interfaz Web de Cosechas y Lotes (HU-13 / HU-14 / HU-17 / HU-19)
    path('cosechas/registro/', views.registrar_cosecha_view, name='cosecha_registro'),
    path('lotes/registro/', views.registrar_lote_view, name='lote_registro'),
    path('mis-lotes/', views.mis_lotes_view, name='mis_lotes'),
    path('lotes/<int:pk>/', views.detalle_lote_view, name='lote_detalle'),
    path('lotes/<int:pk>/calidad/', views.registrar_calidad_lote_view, name='lote_calidad'),
    path('lotes/<int:pk>/etapas/nueva/', views.registrar_etapa_beneficio_view, name='lote_etapa_registro'),
    path('lotes/<int:pk>/estado/', views.cambiar_estado_lote_view, name='lote_cambiar_estado'),
    path('lotes/<int:pk>/manifestar-interes/', views.manifestar_interes_lote_web_view, name='lote_manifestar_interes_web'),
    path('lotes/<int:pk>/publicar/', views.publicar_lote_web_view, name='lote_publicar'),
    path('lotes/<int:pk>/despublicar/', views.despublicar_lote_web_view, name='lote_despublicar'),
    path('mis-lotes/interes/', views.manifestaciones_interes_productor_view, name='mis_manifestaciones_interes'),
    path('asociacion/productores/', views.panel_asociacion_view, name='panel_asociacion'),
    path('asociacion/productores/invitar/', views.invitar_productor_view, name='invitar_productor'),
    path('asociacion/invitaciones/<int:invitacion_id>/cancelar/', views.cancelar_invitacion_view, name='cancelar_invitacion'),
    path('invitaciones/', views.mis_invitaciones_view, name='mis_invitaciones'),
    path('invitaciones/<int:invitacion_id>/responder/', views.responder_invitacion_view, name='responder_invitacion'),
    path('invitaciones/asociacion/<uuid:asociacion_id>/salir/', views.salir_de_asociacion_view, name='salir_de_asociacion'),
    path('invitaciones/enlace/<str:token>/', views.invitacion_enlace_view, name='invitacion_enlace'),
    path('asociacion/productores/<uuid:productor_id>/retirar/', views.retirar_productor_view, name='retirar_productor'),
    path('mis-intereses/', views.mis_intereses_comprador_view, name='mis_intereses'),
    path('mis-lotes/interes/<int:pk>/negociacion/', views.negociacion_manifestacion_view, name='manifestacion_interes_negociacion'),
    path(
        'mis-lotes/interes/<int:pk>/marcar-vista/',
        views.marcar_manifestacion_interes_vista_web_view,
        name='manifestacion_interes_marcar_vista',
    ),
    path('lotes/<str:codigo>/ficha/', views.ficha_digital_web_view, name='lote_ficha_digital_web'),
    path('trazabilidad/lote/<str:codigo>/', views.ficha_digital_web_view, name='trazabilidad_lote_publica', kwargs={'requiere_sesion_qr': True}),
    path('trazabilidad/qr/<str:identificador>/', views.escanear_qr_web_view, name='trazabilidad_qr_web', kwargs={'requiere_sesion_qr': True}),
    path('qr/<str:identificador>/', views.escanear_qr_web_view, name='escanear_qr_web_directo', kwargs={'requiere_sesion_qr': True}),
    path('lotes/<int:pk>/qr/visibilidad/', views.cambiar_visibilidad_qr_web_view, name='lote_qr_visibilidad_web'),
    path('lotes/<int:pk>/qr/descargar/', views.descargar_qr_lote_view, name='lote_qr_descargar'),
    path('qr/<str:identificador>/descargar/', views.descargar_qr_lote_view, name='qr_descargar_directo'),
    path('lotes/<int:pk>/qr/imprimir/', views.imprimir_etiqueta_qr_view, name='lote_qr_imprimir'),

    # Interfaz Web de Catálogo de Municipios (HU-09 / SCRUM-111)
    path('municipios/', views.admin_municipios_view, name='admin_municipios'),
    path('municipios/crear/', views.crear_municipio_web_view, name='crear_municipio_web'),
    path('municipios/<int:pk>/editar/', views.editar_municipio_web_view, name='editar_municipio_web'),
    path('municipios/<int:pk>/alternar-estado/', views.alternar_estado_municipio_web_view, name='alternar_estado_municipio_web'),

    # API REST de Fincas y Georreferenciación (SCRUM-96)
    path('api/', views.api_crear_finca_view, name='api_finca_crear'),
    path('api/<int:pk>/', views.api_detalle_finca_view, name='api_finca_detalle'),

    # API REST de Municipios / Catálogos (SCRUM-112, SCRUM-110, SCRUM-113)
    path('api/municipios/', views.api_municipios_coleccion_view, name='api_municipios_coleccion'),
    path('api/municipios/<int:pk>/', views.api_municipio_detalle_view, name='api_municipio_detalle'),
    path('api/municipios/<int:pk>/inactivar/', views.api_municipio_toggle_activo_view, name='api_municipio_inactivar'),
    path('api/municipios/<int:pk>/toggle-activo/', views.api_municipio_toggle_activo_view, name='api_municipio_toggle_activo'),

    # API REST de Cosechas (HU-12 / SCRUM-137)
    path('api/cosechas/', views.api_crear_cosecha_view, name='api_cosecha_crear'),

    # API REST de Lotes (HU-13 / SCRUM-142, HU-15 / SCRUM-155, HU-19 / SCRUM-239)
    path('api/lotes/', views.api_crear_lote_view, name='api_lote_crear'),
    path('api/lotes/<int:pk>/', views.api_consultar_lote_view, name='api_lote_detalle'),
    path(
        'api/lotes/<int:pk>/historial-comercial/',
        views.api_historial_comercial_lote_view,
        name='api_lote_historial_comercial',
    ),
    path(
        'api/v1/lotes/<int:pk>/historial-comercial/',
        views.api_historial_comercial_lote_view,
        name='api_v1_lote_historial_comercial',
    ),
    path(
        'api/lotes/<int:lote_id>/calidad/',
        views.api_caracteristicas_calidad_view,
        name='api_lote_calidad',
    ),
    path(
        'api/lotes/<int:pk>/publicar/',
        views.api_publicar_lote_view,
        name='api_lote_publicar',
    ),
    path(
        'api/lotes/<int:pk>/despublicar/',
        views.api_despublicar_lote_view,
        name='api_lote_despublicar',
    ),
    path(
        'api/lotes/<int:pk>/validar-publicacion/',
        views.api_validar_publicacion_lote_view,
        name='api_lote_validar_publicacion',
    ),

    # API REST de Ficha Digital Consolidada por Lote (HU-17 / SCRUM-167)
    path('api/lotes/<str:codigo>/ficha/', views.api_consultar_ficha_digital_view, name='api_lote_ficha_digital'),
    path('api/v1/lotes/<str:codigo>/ficha/', views.api_consultar_ficha_digital_view, name='api_v1_lote_ficha_digital'),

    # API REST de Consulta de Ficha Digital vía Código QR (HU-18 / SCRUM-177)
    path('api/qr/<str:identificador>/', views.api_consultar_ficha_desde_qr_view, name='api_consultar_ficha_desde_qr'),
    path('api/v1/qr/<str:identificador>/', views.api_consultar_ficha_desde_qr_view, name='api_v1_consultar_ficha_desde_qr'),
    path('api/qr/<str:identificador>/ficha/', views.api_consultar_ficha_desde_qr_view, name='api_consultar_ficha_desde_qr_alias'),

    # API REST de Control de Visibilidad del Código QR (HU-18 / SCRUM-178)
    path('api/lotes/<int:pk>/qr/visibilidad/', views.api_actualizar_visibilidad_qr_view, name='api_lote_qr_visibilidad'),

    # API REST pública del catálogo con filtros combinados (HU-20 / SCRUM-250)
    path('api/catalogo/', views.api_catalogo_view, name='api_catalogo'),

    # API REST de Manifestación de Interés en un Lote (HU-22 / SCRUM-264)
    path('api/lotes/<int:pk>/interes/', views.api_manifestar_interes_lote_view, name='api_lote_manifestar_interes'),
    # Búsqueda Global Unificada (HU-29 / SCRUM-291, SCRUM-293)
    path('buscar/', views.busqueda_global_view, name='busqueda_global_fincas'),
    path('api/buscar/', views.api_busqueda_global_view, name='api_busqueda_global'),
    path('api/v1/buscar/', views.api_busqueda_global_view, name='api_v1_busqueda_global'),

    # Avances de Negociación (HU-23 / SCRUM-272)
    path('api/manifestaciones-interes/<int:pk>/avances/', views.api_registrar_avance_negociacion_view, name='api_registrar_avance_negociacion'),

    # API REST de Registro y Consulta de Ventas (HU-24 / SCRUM-276)
    path('api/ventas/', views.api_registrar_venta_view, name='api_venta_crear'),
    path('api/v1/ventas/', views.api_registrar_venta_view, name='api_v1_venta_crear'),
    path('api/ventas/<str:codigo_comprobante>/', views.api_detalle_venta_view, name='api_venta_detalle'),
    path('api/v1/ventas/<str:codigo_comprobante>/', views.api_detalle_venta_view, name='api_v1_venta_detalle'),

    # API REST de Dashboard de Indicadores y Opciones de Filtro (HU-26 / SCRUM-287)
    path('api/indicadores/dashboard/', views.api_dashboard_indicadores_view, name='api_dashboard_indicadores'),
    path('api/v1/indicadores/dashboard/', views.api_dashboard_indicadores_view, name='api_v1_dashboard_indicadores'),
    path('api/indicadores/opciones-filtro/', views.api_opciones_filtro_dashboard_view, name='api_opciones_filtro_dashboard'),
    path('api/v1/indicadores/opciones-filtro/', views.api_opciones_filtro_dashboard_view, name='api_v1_opciones_filtro_dashboard'),

    # Interfaz Web de Dashboard de Indicadores (HU-26 / SCRUM-285)
    path('dashboard/', views.dashboard_indicadores_web_view, name='dashboard_indicadores'),

    # Exportación de Reportes en Excel y PDF (HU-27 / SCRUM-304, SCRUM-305)
    path('reportes/lotes/excel/', views.exportar_lotes_excel_view, name='exportar_lotes_excel'),
    path('reportes/lotes/pdf/', views.exportar_lotes_pdf_view, name='exportar_lotes_pdf'),
    path('reportes/catalogo/excel/', views.exportar_catalogo_excel_view, name='exportar_catalogo_excel'),
    path('reportes/catalogo/pdf/', views.exportar_catalogo_pdf_view, name='exportar_catalogo_pdf'),
]

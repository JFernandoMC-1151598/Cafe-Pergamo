-- Crea el permiso negociaciones.registrar_avance y se lo concede al rol PRODUCTOR (HU-23).
-- Ejecutar en el SQL Editor de Supabase. Es idempotente (se puede correr dos veces).
INSERT INTO permisos (codigo, nombre, descripcion, modulo)
VALUES ('negociaciones.registrar_avance', 'Registrar avance de negociación',
        'Permite al productor registrar avances en la negociación de un lote (HU-23).', 'negociaciones')
ON CONFLICT (codigo) DO NOTHING;

INSERT INTO rol_permisos (rol_id, permiso_id)
SELECT r.id, p.id
FROM roles r, permisos p
WHERE r.codigo = 'PRODUCTOR' AND p.codigo = 'negociaciones.registrar_avance'
ON CONFLICT DO NOTHING;

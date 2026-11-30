-- Crea el permiso manifestaciones_interes.consultar_propias y se lo concede al rol COMPRADOR
-- (panel "Mis intereses" del comprador). Ejecutar en el SQL Editor de Supabase. Es idempotente.
INSERT INTO permisos (codigo, nombre, descripcion, modulo)
VALUES ('manifestaciones_interes.consultar_propias', 'Consultar mis intereses',
        'Permite al comprador ver las manifestaciones de interés que envió y el avance de sus negociaciones.', 'manifestaciones_interes')
ON CONFLICT (codigo) DO NOTHING;

INSERT INTO rol_permisos (rol_id, permiso_id)
SELECT r.id, p.id
FROM roles r, permisos p
WHERE r.codigo = 'COMPRADOR' AND p.codigo = 'manifestaciones_interes.consultar_propias'
ON CONFLICT DO NOTHING;

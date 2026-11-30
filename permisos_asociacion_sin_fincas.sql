-- La asociación no tiene fincas propias: su espacio son los productores afiliados.
-- Le retira crear y editar fincas (esas acciones son del productor). Conserva consultar fincas
-- y la gestión de productores. Ejecutar en el SQL Editor de Supabase. Es idempotente.
DELETE FROM rol_permisos rp
USING roles r, permisos p
WHERE rp.rol_id = r.id
  AND rp.permiso_id = p.id
  AND r.codigo = 'ASOCIACION'
  AND p.codigo IN ('fincas.crear', 'fincas.actualizar');

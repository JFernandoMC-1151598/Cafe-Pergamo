-- El dashboard de indicadores es solo para ASOCIACION y ADMINISTRADOR.
-- Quita el permiso 'indicadores.ver_dashboard' al rol PRODUCTOR (y a cualquier otro que no sea
-- ASOCIACION o ADMINISTRADOR). El código ya bloquea el acceso por rol aunque este script no se
-- haya corrido; el script deja la tabla de permisos coherente con eso.
DELETE FROM rol_permisos
WHERE permiso_id = (SELECT id FROM permisos WHERE codigo = 'indicadores.ver_dashboard')
  AND rol_id IN (SELECT id FROM roles WHERE codigo NOT IN ('ASOCIACION', 'ADMINISTRADOR'));

-- Verificación: debe quedar solo ADMINISTRADOR y ASOCIACION.
SELECT r.codigo AS rol
FROM rol_permisos rp
JOIN roles r ON r.id = rp.rol_id
JOIN permisos p ON p.id = rp.permiso_id
WHERE p.codigo = 'indicadores.ver_dashboard'
ORDER BY r.codigo;

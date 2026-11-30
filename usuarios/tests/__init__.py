"""Paquete de pruebas del dominio `usuarios` organizado por módulos funcionales."""

from .base import (
    _fake_auth_user,
    _fake_perfil,
    _fake_usuario_registrado,
    MATRIZ_RBAC_VIGENTE,
    ROLES_RESTRINGIDOS,
    TODOS_LOS_PERMISOS,
    _mockear_matriz_real,
)

__all__ = [
    "_fake_auth_user",
    "_fake_perfil",
    "_fake_usuario_registrado",
    "MATRIZ_RBAC_VIGENTE",
    "ROLES_RESTRINGIDOS",
    "TODOS_LOS_PERMISOS",
    "_mockear_matriz_real",
]

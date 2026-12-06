"""
Tests del módulo de logging centralizado.

Verifica que:
- get_logger devuelve un Logger válido
- logs/api.log se crea al loguear
- el nivel respeta DEBUG_MODE
"""

import logging
import os
import tempfile
from pathlib import Path
from unittest import mock


def test_get_logger_devuelve_logger():
    """get_logger devuelve una instancia de logging.Logger."""
    # Importar aquí para que el mock de entorno sea efectivo
    import importlib
    import logger as logger_mod
    importlib.reload(logger_mod)

    log = logger_mod.get_logger("test.modulo")
    assert isinstance(log, logging.Logger)
    assert log.name == "test.modulo"


def test_log_file_se_crea(tmp_path):
    """Loguear un mensaje crea el fichero api.log."""
    import importlib

    with mock.patch.dict(os.environ, {"DEBUG_MODE": "0"}):
        import logger as logger_mod
        # Forzar que apunte a tmp_path
        logger_mod.API_LOG_FILE = tmp_path / "api.log"
        logger_mod._configurado = False

        log = logger_mod.get_logger("test.fichero")
        log.info("mensaje de prueba")

        # Flush de los handlers
        for h in logging.getLogger().handlers:
            h.flush()

        assert (tmp_path / "api.log").exists()
        contenido = (tmp_path / "api.log").read_text()
        assert "mensaje de prueba" in contenido


def test_nivel_debug_con_debug_mode(tmp_path):
    """Con DEBUG_MODE=1 el logger acepta mensajes DEBUG."""
    import importlib

    with mock.patch.dict(os.environ, {"DEBUG_MODE": "1"}):
        import logger as logger_mod
        logger_mod.API_LOG_FILE = tmp_path / "api.log"
        logger_mod._configurado = False
        logger_mod.DEBUG_MODE = True
        logger_mod.LOG_LEVEL = logging.DEBUG

        log = logger_mod.get_logger("test.debug")
        log.debug("mensaje debug")

        for h in logging.getLogger().handlers:
            h.flush()

        assert (tmp_path / "api.log").exists()
        contenido = (tmp_path / "api.log").read_text()
        assert "mensaje debug" in contenido


def test_nivel_info_sin_debug_mode(tmp_path):
    """Sin DEBUG_MODE los mensajes DEBUG no aparecen en el fichero."""
    import importlib

    # Limpiar handlers del root logger para aislar el test
    root = logging.getLogger()
    for h in root.handlers[:]:
        root.removeHandler(h)

    with mock.patch.dict(os.environ, {"DEBUG_MODE": "0"}):
        import logger as logger_mod
        logger_mod.API_LOG_FILE = tmp_path / "api.log"
        logger_mod._configurado = False
        logger_mod.DEBUG_MODE = False
        logger_mod.LOG_LEVEL = logging.INFO

        log = logger_mod.get_logger("test.info")
        log.debug("no deberia aparecer")
        log.info("si deberia aparecer")

        for h in logging.getLogger().handlers:
            h.flush()

        contenido = (tmp_path / "api.log").read_text()
        assert "si deberia aparecer" in contenido
        assert "no deberia aparecer" not in contenido

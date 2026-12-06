"""
Sistema de logging centralizado para la API.

Uso:
    from logger import get_logger
    log = get_logger(__name__)
    log.info("mensaje")
    log.debug("detalle solo en DEBUG_MODE")

Variable de entorno:
    DEBUG_MODE=1   activa nivel DEBUG y handler de consola
    DEBUG_MODE=0   (o sin definir) nivel INFO, solo fichero
"""

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

# ── Rutas ─────────────────────────────────────────────────────────────────────
LOGS_DIR = Path(__file__).parent.parent / "logs"
LOGS_DIR.mkdir(exist_ok=True)

API_LOG_FILE = LOGS_DIR / "api.log"

# ── Configuración ─────────────────────────────────────────────────────────────
DEBUG_MODE = os.getenv("DEBUG_MODE", "0") == "1"
LOG_LEVEL = logging.DEBUG if DEBUG_MODE else logging.INFO

# ── Formato ───────────────────────────────────────────────────────────────────
FORMATO = "%(asctime)s [%(levelname)s] %(name)s — %(message)s"
FORMATO_FECHA = "%Y-%m-%d %H:%M:%S"

_configurado = False


def _configurar() -> None:
    """Configura los handlers globales una sola vez."""
    global _configurado
    if _configurado:
        return

    root = logging.getLogger()
    root.setLevel(LOG_LEVEL)

    formatter = logging.Formatter(FORMATO, datefmt=FORMATO_FECHA)

    # Handler de fichero: siempre activo, rota a 5 MB, mantiene 3 backups
    file_handler = RotatingFileHandler(
        API_LOG_FILE,
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setLevel(LOG_LEVEL)
    file_handler.setFormatter(formatter)
    root.addHandler(file_handler)

    # Handler de consola: solo en DEBUG_MODE
    if DEBUG_MODE:
        console_handler = logging.StreamHandler()
        console_handler.setLevel(logging.DEBUG)
        console_handler.setFormatter(formatter)
        root.addHandler(console_handler)

    _configurado = True


def get_logger(name: str) -> logging.Logger:
    """Devuelve un logger configurado para el módulo indicado."""
    _configurar()
    return logging.getLogger(name)

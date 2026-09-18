"""Punto de entrada para servir la aplicación con un servidor de producción
(waitress) en vez del servidor de desarrollo integrado de Flask.

Uso:
    python wsgi.py

Variables de entorno opcionales:
    HOST  - interfaz de red donde escuchar (default: 0.0.0.0, toda la red local)
    PORT  - puerto donde escuchar (default: 5000)
"""

import os

from dotenv import load_dotenv
from waitress import serve

from app import app

load_dotenv()

if __name__ == "__main__":
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "5000"))
    serve(app, host=host, port=port)

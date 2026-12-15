import os
import sys
import tempfile

import pytest

# Las pruebas usan una carpeta temporal para la base de datos, la clave secreta
# y las credenciales iniciales, así que no tocan los datos reales.
# Esto debe ejecutarse ANTES de importar la app.
os.environ["INVENTARIO_DATA_DIR"] = tempfile.mkdtemp(prefix="inventario-pruebas-")
os.environ["INVENTARIO_SECRET_KEY"] = "clave-solo-para-pruebas"
os.environ["TIMEZONE"] = "America/Mexico_City"

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import app as app_module  # noqa: E402
from models import InventoryMovement, Product, Sale, SaleItem, db  # noqa: E402


@pytest.fixture(autouse=True)
def sin_imagenes_de_codigo_de_barras(monkeypatch):
    """No generamos imágenes reales en static/labels durante las pruebas."""
    monkeypatch.setattr(app_module, "generate_barcode_image", lambda sku: "")


@pytest.fixture
def app():
    app_module.app.config["TESTING"] = True
    with app_module.app.app_context():
        yield app_module.app
        db.session.rollback()
        for model in (SaleItem, Sale, InventoryMovement, Product):
            model.query.delete()
        db.session.commit()


@pytest.fixture
def admin(app):
    """Cliente con sesión de administrador iniciada y token CSRF listo."""
    client = app.test_client()
    with client.session_transaction() as session:
        session["is_admin"] = True
        session["admin_username"] = "admin"
        session["csrf_token"] = "token-de-prueba"
    # La cuenta creada al inicio exige cambiar la contraseña; en pruebas no.
    from models import AdminUser

    user = AdminUser.query.filter_by(username="admin").first()
    user.must_change_password = False
    db.session.commit()
    return client

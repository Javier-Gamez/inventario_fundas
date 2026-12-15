from contextlib import contextmanager
from datetime import datetime, timezone

from flask import template_rendered

from models import Product, Sale, SaleItem, db


@contextmanager
def plantillas_renderizadas(app):
    """Guarda el contexto con el que se renderiza cada plantilla."""
    registro = []

    def guardar(sender, template, context, **extra):
        registro.append((template.name, context))

    template_rendered.connect(guardar, app)
    try:
        yield registro
    finally:
        template_rendered.disconnect(guardar, app)


def contexto_de(registro, plantilla):
    return next(ctx for nombre, ctx in registro if nombre == plantilla)


def crear_producto(admin, **campos):
    datos = {
        "csrf_token": "token-de-prueba",
        "category": "Funda",
        "name": "Funda transparente",
        "phone_model": "iPhone 15",
        "variant": "Negro",
        "cost": "50",
        "price": "120",
        "stock": "3",
    }
    datos.update(campos)
    return admin.post("/productos/nuevo", data=datos)


def crear_venta_en_utc(momento_utc, total=100.0):
    producto = Product(sku=f"TST-{momento_utc:%H%M}", name="Cable", price=total, stock=5)
    db.session.add(producto)
    db.session.flush()
    venta = Sale(total=total, cash_received=total, created_at=momento_utc)
    db.session.add(venta)
    db.session.flush()
    db.session.add(
        SaleItem(sale_id=venta.id, product_id=producto.id, quantity=1, unit_price=total)
    )
    db.session.commit()
    return venta


# ---------- Duplicados ----------


def test_funda_y_protector_del_mismo_modelo_no_son_duplicados(app, admin):
    crear_producto(admin, category="Funda")
    crear_producto(admin, category="Protector de pantalla", name="Protector")

    assert Product.query.count() == 2


def test_el_mismo_producto_dos_veces_si_es_duplicado(app, admin):
    crear_producto(admin)
    crear_producto(admin)

    assert Product.query.count() == 1


def test_accesorios_sin_modelo_se_distinguen_por_categoria_y_nombre(app, admin):
    sin_modelo = {"phone_model": "", "variant": "", "name": "USB-C 1m"}
    crear_producto(admin, category="Cable", **sin_modelo)
    crear_producto(admin, category="Cargador", **sin_modelo)
    crear_producto(admin, category="Cable", **sin_modelo)

    assert Product.query.count() == 2


def test_precio_invalido_no_rompe_la_pagina(app, admin):
    respuesta = crear_producto(admin, price="abc")

    assert respuesta.status_code == 200
    assert Product.query.count() == 0


# ---------- Zona horaria ----------


def test_cierre_de_caja_incluye_las_ventas_de_la_noche(app, admin):
    # 20:30 del 14 de diciembre en CDMX = 02:30 UTC del 15
    crear_venta_en_utc(datetime(2026, 12, 15, 2, 30), total=100.0)
    # 10:00 del 14 de diciembre en CDMX = 16:00 UTC del mismo día
    crear_venta_en_utc(datetime(2026, 12, 14, 16, 0), total=50.0)

    with plantillas_renderizadas(app) as registro:
        admin.get("/cierre-caja?date=2026-12-14")

    contexto = contexto_de(registro, "cash_closing.html")
    assert contexto["sales_count"] == 2
    assert contexto["expected_cash"] == 150.0


def test_cierre_de_caja_no_mezcla_dias(app, admin):
    # 20:30 del 14 en CDMX no debe aparecer en el cierre del 15
    crear_venta_en_utc(datetime(2026, 12, 15, 2, 30))

    with plantillas_renderizadas(app) as registro:
        admin.get("/cierre-caja?date=2026-12-15")

    assert contexto_de(registro, "cash_closing.html")["sales_count"] == 0


def test_reporte_cuenta_las_ventas_de_la_noche(app, admin):
    crear_venta_en_utc(datetime(2026, 12, 15, 2, 30), total=100.0)

    with plantillas_renderizadas(app) as registro:
        admin.get("/reportes?start=2026-12-14&end=2026-12-14")

    contexto = contexto_de(registro, "reports.html")
    assert contexto["sales_count"] == 1
    assert contexto["revenue"] == 100.0


def test_el_ticket_muestra_la_hora_local(app, admin):
    venta = crear_venta_en_utc(datetime(2026, 12, 15, 2, 30))

    respuesta = admin.get(f"/ticket/{venta.id}")

    assert "14/12/2026 20:30" in respuesta.get_data(as_text=True)


# ---------- Devoluciones y anulaciones ----------


def cliente_mostrador(app):
    """Cliente sin login, como la pantalla /cajero (solo tiene token CSRF)."""
    client = app.test_client()
    with client.session_transaction() as session:
        session["csrf_token"] = "token-de-prueba"
    return client


def devolver(client, venta, cantidad=1):
    item = venta.items[0]
    return client.post(
        f"/api/devolver/{venta.id}/{item.id}",
        json={"quantity": cantidad},
        headers={"X-CSRF-Token": "token-de-prueba"},
    )


def deshacer(client, venta):
    return client.post(
        f"/api/deshacer/{venta.id}",
        json={"reason": "Error de captura"},
        headers={"X-CSRF-Token": "token-de-prueba"},
    )


def ahora_utc_sin_zona():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def test_el_mostrador_no_puede_registrar_devoluciones(app):
    venta = crear_venta_en_utc(ahora_utc_sin_zona())
    stock_antes = Product.query.first().stock

    respuesta = devolver(cliente_mostrador(app), venta)

    assert respuesta.status_code == 403
    assert Product.query.first().stock == stock_antes
    assert SaleItem.query.first().returned_quantity == 0


def test_un_administrador_si_puede_registrar_devoluciones(app, admin):
    venta = crear_venta_en_utc(datetime(2026, 1, 5, 12, 0))
    stock_antes = Product.query.first().stock

    respuesta = devolver(admin, venta)

    assert respuesta.status_code == 200
    assert Product.query.first().stock == stock_antes + 1
    assert SaleItem.query.first().returned_quantity == 1


def test_el_mostrador_puede_deshacer_una_venta_reciente(app):
    venta = crear_venta_en_utc(ahora_utc_sin_zona())
    stock_antes = Product.query.first().stock

    respuesta = deshacer(cliente_mostrador(app), venta)

    assert respuesta.status_code == 200
    assert Sale.query.first().voided is True
    assert Product.query.first().stock == stock_antes + 1


def test_el_mostrador_no_puede_deshacer_una_venta_vieja(app):
    venta = crear_venta_en_utc(datetime(2026, 1, 5, 12, 0))

    respuesta = deshacer(cliente_mostrador(app), venta)

    assert respuesta.status_code == 403
    assert Sale.query.first().voided is False

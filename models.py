from datetime import datetime, timezone
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import generate_password_hash, check_password_hash

db = SQLAlchemy()


class AdminUser(db.Model):
    """Cuenta de administrador: única capaz de agregar/eliminar productos."""

    __tablename__ = "admin_users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    must_change_password = db.Column(db.Boolean, default=True, nullable=False)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)


class Product(db.Model):
    """Un artículo vendible: una funda, o cualquier otro accesorio.

    ``phone_model`` solo aplica a categorías ligadas a un modelo de celular
    (fundas, protectores); para accesorios genéricos (cables, audífonos...)
    queda en cadena vacía.
    """

    __tablename__ = "products"

    id = db.Column(db.Integer, primary_key=True)
    sku = db.Column(db.String(40), unique=True, nullable=False, index=True)
    name = db.Column(db.String(200), nullable=False)
    category = db.Column(db.String(60), nullable=False, default="Funda")
    phone_model = db.Column(db.String(100), nullable=False, default="")
    variant = db.Column(db.String(100))  # color / material / tipo
    cost = db.Column(db.Float, default=0)
    price = db.Column(db.Float, nullable=False)
    stock = db.Column(db.Integer, default=0)
    low_stock_threshold = db.Column(db.Integer, default=5)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    active = db.Column(db.Boolean, default=True)

    def to_dict(self):
        return {
            "id": self.id,
            "sku": self.sku,
            "name": self.name,
            "category": self.category,
            "phone_model": self.phone_model,
            "variant": self.variant,
            "cost": self.cost,
            "price": self.price,
            "stock": self.stock,
            "low_stock_threshold": self.low_stock_threshold,
            "status": self.status(),
        }

    def status(self):
        if self.stock <= 0:
            return "agotado"
        if self.stock <= self.low_stock_threshold:
            return "bajo"
        return "ok"


class InventoryMovement(db.Model):
    """Historial de entradas, salidas y ajustes de stock."""

    __tablename__ = "inventory_movements"

    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False)
    movement_type = db.Column(
        db.String(20), nullable=False
    )  # entrada | salida | ajuste
    quantity = db.Column(db.Integer, nullable=False)
    note = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    product = db.relationship("Product", backref="movements")


class Sale(db.Model):
    """Una venta hecha desde la pantalla de cobro."""

    __tablename__ = "sales"

    id = db.Column(db.Integer, primary_key=True)
    total = db.Column(db.Float, nullable=False)
    payment_method = db.Column(db.String(20), default="efectivo")
    cash_received = db.Column(db.Float, default=0)
    change_amount = db.Column(db.Float, default=0)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    voided = db.Column(db.Boolean, default=False)
    voided_at = db.Column(db.DateTime)
    void_reason = db.Column(db.String(200))
    void_source = db.Column(db.String(20))

    items = db.relationship("SaleItem", backref="sale", cascade="all, delete-orphan")


class SaleItem(db.Model):
    __tablename__ = "sale_items"

    id = db.Column(db.Integer, primary_key=True)
    sale_id = db.Column(db.Integer, db.ForeignKey("sales.id"), nullable=False)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id"), nullable=False)
    quantity = db.Column(db.Integer, nullable=False)
    unit_price = db.Column(db.Float, nullable=False)
    returned_quantity = db.Column(db.Integer, default=0, nullable=False)

    product = db.relationship("Product")

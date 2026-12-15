import os
import secrets
import csv
import io
import shutil
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv
from flask import (
    Flask,
    render_template,
    request,
    jsonify,
    redirect,
    url_for,
    session,
    flash,
    send_file,
)
from sqlalchemy import text
from models import db, Product, InventoryMovement, Sale, SaleItem, AdminUser
from barcode_gen import (
    PRODUCT_CATEGORIES,
    DEFAULT_CATEGORY,
    generate_sku,
    generate_barcode_image,
    normalize_category,
)
from auth import login_required
from timeutils import day_bounds_utc, to_local, today_local

load_dotenv()

BASE_DIR = os.path.dirname(__file__)
# Carpeta donde viven la base de datos, la clave secreta, las credenciales
# iniciales y los respaldos. Por defecto es la carpeta del proyecto.
DATA_DIR = os.environ.get("INVENTARIO_DATA_DIR", BASE_DIR)
DB_PATH = os.path.join(DATA_DIR, "inventario.db")
DEFAULT_ADMIN_USER = "admin"
CAJERO_VOID_WINDOW_MINUTES = 30
MAX_LOGIN_ATTEMPTS = 5
LOGIN_LOCKOUT_MINUTES = 5


def get_secret_key():
    """Usa INVENTARIO_SECRET_KEY si existe; si no, genera una y la persiste
    en un archivo local para que las sesiones no se invaliden al reiniciar."""
    env_key = os.environ.get("INVENTARIO_SECRET_KEY")
    if env_key:
        return env_key
    key_path = os.path.join(DATA_DIR, ".secret_key")
    if os.path.exists(key_path):
        with open(key_path, "r", encoding="utf-8") as handle:
            stored = handle.read().strip()
            if stored:
                return stored
    key = secrets.token_hex(32)
    with open(key_path, "w", encoding="utf-8") as handle:
        handle.write(key)
    return key


app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = (
    f"sqlite:///{DB_PATH}"
)
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = os.environ.get("SESSION_COOKIE_SECURE", "0") == "1"
app.config["DEBUG"] = os.environ.get("FLASK_DEBUG", "0") == "1"
app.secret_key = get_secret_key()

db.init_app(app)

# Intentos de login fallidos por clave "ip:usuario", en memoria (suficiente
# para una sola instancia como esta; se reinicia si se reinicia el proceso).
_login_attempts = {}


def _login_key():
    username = request.form.get("username", "").strip().lower()
    return f"{request.remote_addr}:{username}"


def _login_locked(key):
    entry = _login_attempts.get(key)
    if not entry or not entry.get("locked_until"):
        return False
    return datetime.now(timezone.utc) < entry["locked_until"]


def _register_failed_login(key):
    entry = _login_attempts.setdefault(key, {"count": 0, "locked_until": None})
    entry["count"] += 1
    if entry["count"] >= MAX_LOGIN_ATTEMPTS:
        entry["locked_until"] = datetime.now(timezone.utc) + timedelta(
            minutes=LOGIN_LOCKOUT_MINUTES
        )
        entry["count"] = 0


def _clear_login_attempts(key):
    _login_attempts.pop(key, None)


def ensure_schema():
    """Adds fields introduced after the first SQLite database was created."""
    columns = {
        "sales": {
            "cash_received": "FLOAT DEFAULT 0",
            "change_amount": "FLOAT DEFAULT 0",
            "voided_at": "DATETIME",
            "void_reason": "VARCHAR(200)",
            "void_source": "VARCHAR(20)",
        },
        "sale_items": {"returned_quantity": "INTEGER NOT NULL DEFAULT 0"},
        "admin_users": {
            "must_change_password": "BOOLEAN NOT NULL DEFAULT 1",
        },
        "products": {
            "category": "VARCHAR(60) NOT NULL DEFAULT 'Funda'",
        },
    }
    with db.engine.begin() as connection:
        for table, fields in columns.items():
            existing = {
                row[1]
                for row in connection.execute(text(f"PRAGMA table_info({table})"))
            }
            for field, definition in fields.items():
                if field not in existing:
                    connection.execute(
                        text(f"ALTER TABLE {table} ADD COLUMN {field} {definition}")
                    )


def find_duplicate(category, phone_model, variant, name, exclude_id=None):
    """Busca un producto activo que sea el mismo artículo.

    Con modelo de celular, el artículo se identifica por categoría + modelo +
    variante (así una funda y un protector del mismo modelo y color no se
    confunden). Sin modelo, por categoría + nombre + variante.
    """
    query = Product.query.filter(
        Product.active.is_(True),
        Product.category == category,
        Product.variant == variant,
    )
    if phone_model:
        query = query.filter(Product.phone_model == phone_model)
    else:
        query = query.filter(Product.phone_model == "", Product.name == name)
    if exclude_id is not None:
        query = query.filter(Product.id != exclude_id)
    return query.first()


def csrf_token():
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def validate_csrf():
    supplied = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token")
    if not supplied or not secrets.compare_digest(
        supplied, session.get("csrf_token", "")
    ):
        return jsonify({"error": "Solicitud no autorizada"}), 403
    return None


@app.template_filter("localtime")
def localtime_filter(value, fmt="%d/%m/%Y %H:%M"):
    """Muestra una fecha guardada en UTC con la hora local del negocio."""
    return to_local(value).strftime(fmt) if value else ""


@app.context_processor
def inject_csrf_token():
    return {"csrf_token": csrf_token, "PRODUCT_CATEGORIES": PRODUCT_CATEGORIES}


with app.app_context():
    db.create_all()
    ensure_schema()
    if not AdminUser.query.first():
        initial_password = secrets.token_urlsafe(9)
        admin = AdminUser(username=DEFAULT_ADMIN_USER)
        admin.set_password(initial_password)
        admin.must_change_password = True
        db.session.add(admin)
        db.session.commit()

        banner = (
            "\n"
            "==================================================\n"
            " Cuenta de administrador creada por primera vez\n"
            f"   Usuario:     {DEFAULT_ADMIN_USER}\n"
            f"   Contraseña:  {initial_password}\n"
            " Se te pedirá cambiarla al iniciar sesión.\n"
            "==================================================\n"
        )
        print(banner)
        credentials_path = os.path.join(DATA_DIR, "credenciales_iniciales.txt")
        with open(credentials_path, "w", encoding="utf-8") as handle:
            handle.write(banner)
            handle.write(
                "\nBorra este archivo despues de leerlo y cambiar la contraseña.\n"
            )


@app.before_request
def enforce_password_change():
    if not session.get("is_admin"):
        return None
    if request.endpoint in {"change_password", "logout", "static"}:
        return None
    user = AdminUser.query.filter_by(username=session.get("admin_username")).first()
    if user and user.must_change_password:
        flash("Debes cambiar la contraseña por defecto antes de continuar.", "error")
        return redirect(url_for("change_password"))
    return None


# ---------- Autenticación ----------


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        if request.form.get("csrf_token") != session.get("csrf_token"):
            flash("Solicitud no autorizada.", "error")
            return render_template("login.html")
        attempt_key = _login_key()
        if _login_locked(attempt_key):
            flash(
                f"Demasiados intentos fallidos. Espera {LOGIN_LOCKOUT_MINUTES} "
                "minutos antes de volver a intentar."
            )
            return render_template("login.html")
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = AdminUser.query.filter_by(username=username).first()
        if user and user.check_password(password):
            _clear_login_attempts(attempt_key)
            session["is_admin"] = True
            session["admin_username"] = user.username
            next_url = request.args.get("next", "")
            if not next_url.startswith("/") or next_url.startswith("//"):
                next_url = url_for("dashboard")
            return redirect(next_url)
        _register_failed_login(attempt_key)
        flash("Usuario o contraseña incorrectos.")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/admin/contrasena", methods=["GET", "POST"])
@login_required
def change_password():
    if request.method == "POST":
        if request.form.get("csrf_token") != session.get("csrf_token"):
            flash("Solicitud no autorizada.", "error")
            return render_template("change_password.html")
        current = request.form.get("current_password", "")
        new_password = request.form.get("new_password", "")
        confirmation = request.form.get("confirmation", "")
        user = AdminUser.query.filter_by(username=session["admin_username"]).first()
        if not user or not user.check_password(current):
            flash("La contraseña actual no es correcta.", "error")
        elif len(new_password) < 8:
            flash("La nueva contraseña debe tener al menos 8 caracteres.", "error")
        elif new_password != confirmation:
            flash("Las contraseñas nuevas no coinciden.", "error")
        else:
            user.set_password(new_password)
            user.must_change_password = False
            db.session.commit()
            flash("Contraseña actualizada correctamente.", "success")
            return redirect(url_for("dashboard"))
    return render_template("change_password.html")


# ---------- Panel de administración (requiere login) ----------


@app.route("/")
@login_required
def dashboard():
    query = request.args.get("q", "").strip()
    status_filter = request.args.get("status", "todos")
    category_filter = request.args.get("category", "todas")
    page = max(request.args.get("page", 1, type=int), 1)
    products_q = Product.query.filter_by(active=True)
    if query:
        like = f"%{query}%"
        products_q = products_q.filter(
            db.or_(
                Product.name.ilike(like),
                Product.phone_model.ilike(like),
                Product.sku.ilike(like),
            )
        )
    if category_filter != "todas":
        products_q = products_q.filter(Product.category == category_filter)
    if status_filter == "agotado":
        products_q = products_q.filter(Product.stock <= 0)
    elif status_filter == "bajo":
        products_q = products_q.filter(
            Product.stock > 0, Product.stock <= Product.low_stock_threshold
        )
    products = products_q.order_by(Product.name).paginate(
        page=page, per_page=20, error_out=False
    )
    all_active = Product.query.filter_by(active=True).all()
    total_value = round(sum(p.stock * p.cost for p in all_active), 2)
    low_stock_count = sum(1 for p in all_active if p.status() in ("bajo", "agotado"))
    day_start, day_end = day_bounds_utc(today_local())
    sales_today = Sale.query.filter(
        Sale.voided.is_(False),
        Sale.created_at >= day_start,
        Sale.created_at < day_end,
    ).all()
    sales_today_total = round(sum(s.total for s in sales_today), 2)
    profit_today = round(
        sum(
            (item.unit_price - (item.product.cost if item.product else 0))
            * item.quantity
            for sale in sales_today
            for item in sale.items
        ),
        2,
    )
    return render_template(
        "dashboard.html",
        products=products,
        total_value=total_value,
        low_stock_count=low_stock_count,
        total_products=len(all_active),
        sales_today_count=len(sales_today),
        sales_today_total=sales_today_total,
        profit_today=profit_today,
        query=query,
        status_filter=status_filter,
        category_filter=category_filter,
    )


@app.route("/productos/nuevo", methods=["GET", "POST"])
@login_required
def new_product():
    if request.method == "POST":
        if request.form.get("csrf_token") != session.get("csrf_token"):
            flash("Solicitud no autorizada.", "error")
            return redirect(url_for("new_product"))
        category = request.form.get("category", "")
        category = category if category in PRODUCT_CATEGORIES else DEFAULT_CATEGORY
        phone_model = request.form.get("phone_model", "").strip()
        variant = request.form.get("variant", "").strip()
        name = request.form.get("name", "").strip()
        try:
            cost = float(request.form.get("cost") or 0)
            price = float(request.form.get("price") or 0)
            stock = int(request.form.get("stock") or 0)
            threshold = int(request.form.get("low_stock_threshold") or 5)
        except ValueError:
            flash("Costo, precio y existencias deben ser números.", "error")
            return render_template("new_product.html")

        if not name or cost < 0 or price <= 0 or stock < 0 or threshold < 0:
            flash("Nombre, costo, precio y existencias deben tener valores válidos.", "error")
            return render_template("new_product.html")
        if find_duplicate(category, phone_model, variant, name):
            flash("Ya existe un producto activo con esos mismos datos.", "error")
            return render_template("new_product.html")

        running_number = Product.query.count() + 1
        sku = generate_sku(category, phone_model, variant, running_number)
        while Product.query.filter_by(sku=sku).first():
            running_number += 1
            sku = generate_sku(category, phone_model, variant, running_number)

        product = Product(
            sku=sku,
            name=name,
            category=category,
            phone_model=phone_model,
            variant=variant,
            cost=cost,
            price=price,
            stock=stock,
            low_stock_threshold=threshold,
        )
        db.session.add(product)
        db.session.commit()

        generate_barcode_image(sku)

        if stock > 0:
            db.session.add(
                InventoryMovement(
                    product_id=product.id,
                    movement_type="entrada",
                    quantity=stock,
                    note="Alta inicial de producto",
                )
            )
            db.session.commit()

        return redirect(url_for("dashboard"))

    return render_template("new_product.html")


@app.route("/productos/importar", methods=["GET", "POST"])
@login_required
def import_products():
    if request.method == "POST":
        if request.form.get("csrf_token") != session.get("csrf_token"):
            flash("Solicitud no autorizada.", "error")
            return redirect(url_for("import_products"))
        file = request.files.get("file")
        if not file or not file.filename:
            flash("Selecciona un archivo CSV.", "error")
            return redirect(url_for("import_products"))
        try:
            content = file.stream.read().decode("utf-8-sig")
        except UnicodeDecodeError:
            flash("El archivo debe estar guardado con codificación UTF-8.", "error")
            return redirect(url_for("import_products"))

        reader = csv.DictReader(io.StringIO(content))
        fieldnames = {f.strip().lower() for f in (reader.fieldnames or [])}
        if "nombre" not in fieldnames:
            flash(
                "El CSV debe incluir al menos la columna 'nombre'.",
                "error",
            )
            return redirect(url_for("import_products"))

        created, skipped = 0, 0
        running_number = Product.query.count() + 1
        for row in reader:
            row = {k.strip().lower(): (v or "").strip() for k, v in row.items()}
            name = row.get("nombre", "")
            category = normalize_category(row.get("categoria", ""))
            phone_model = row.get("modelo", "")
            variant = row.get("variante", "")
            if not name:
                skipped += 1
                continue
            try:
                cost = float(row.get("costo") or 0)
                price = float(row.get("precio") or 0)
                stock = int(row.get("stock") or 0)
                threshold = int(row.get("stock_minimo") or 5)
            except ValueError:
                skipped += 1
                continue
            if cost < 0 or price <= 0 or stock < 0 or threshold < 0:
                skipped += 1
                continue
            if find_duplicate(category, phone_model, variant, name):
                skipped += 1
                continue

            sku = generate_sku(category, phone_model, variant, running_number)
            while Product.query.filter_by(sku=sku).first():
                running_number += 1
                sku = generate_sku(category, phone_model, variant, running_number)

            product = Product(
                sku=sku,
                name=name,
                category=category,
                phone_model=phone_model,
                variant=variant,
                cost=cost,
                price=price,
                stock=stock,
                low_stock_threshold=threshold,
            )
            db.session.add(product)
            db.session.flush()
            generate_barcode_image(sku)
            if stock > 0:
                db.session.add(
                    InventoryMovement(
                        product_id=product.id,
                        movement_type="entrada",
                        quantity=stock,
                        note="Alta por importación CSV",
                    )
                )
            created += 1
            running_number += 1

        db.session.commit()
        flash(
            f"Importación completa: {created} productos creados, {skipped} filas omitidas.",
            "success" if created else "error",
        )
        return redirect(url_for("dashboard"))

    return render_template("import_products.html")


@app.route("/productos/<int:product_id>/editar", methods=["GET", "POST"])
@login_required
def edit_product(product_id):
    product = Product.query.get_or_404(product_id)
    if request.method == "POST":
        if request.form.get("csrf_token") != session.get("csrf_token"):
            flash("Solicitud no autorizada.", "error")
            return redirect(url_for("edit_product", product_id=product.id))
        category = request.form.get("category", "")
        category = category if category in PRODUCT_CATEGORIES else product.category
        phone_model = request.form.get("phone_model", "").strip()
        variant = request.form.get("variant", "").strip()
        name = request.form.get("name", "").strip()
        duplicate = find_duplicate(
            category, phone_model, variant, name, exclude_id=product.id
        )
        try:
            cost = float(request.form.get("cost") or 0)
            price = float(request.form["price"])
            threshold = int(request.form.get("low_stock_threshold") or 5)
        except (TypeError, ValueError):
            duplicate = True
            cost, price, threshold = (
                product.cost,
                product.price,
                product.low_stock_threshold,
            )
        if duplicate or not name or cost < 0 or price <= 0 or threshold < 0:
            flash("Datos inválidos o producto duplicado.", "error")
        else:
            product.name = name
            product.category = category
            product.phone_model = phone_model
            product.variant = variant
            product.cost = cost
            product.price = price
            product.low_stock_threshold = threshold
            db.session.commit()
            flash("Producto actualizado.", "success")
            return redirect(url_for("dashboard"))
    return render_template("edit_product.html", product=product)


@app.route("/productos/<int:product_id>/eliminar", methods=["POST"])
@login_required
def delete_product(product_id):
    csrf_error = validate_csrf()
    if csrf_error:
        return csrf_error
    product = Product.query.get_or_404(product_id)
    product.active = False
    db.session.commit()
    return redirect(url_for("dashboard"))


@app.route("/productos/<int:product_id>/movimiento", methods=["POST"])
@login_required
def add_movement(product_id):
    csrf_error = validate_csrf()
    if csrf_error:
        return csrf_error
    product = Product.query.get_or_404(product_id)
    movement_type = request.form["movement_type"]
    try:
        quantity = int(request.form["quantity"])
    except (TypeError, ValueError):
        flash("La cantidad debe ser un número entero.", "error")
        return redirect(url_for("dashboard"))
    note = request.form.get("note", "")

    if quantity < 0 or movement_type not in ("entrada", "salida", "ajuste"):
        flash("Movimiento inválido.", "error")
        return redirect(url_for("dashboard"))
    if movement_type == "ajuste" and not note.strip():
        flash("Indica el motivo del ajuste.", "error")
        return redirect(url_for("dashboard"))

    if movement_type == "entrada":
        product.stock += quantity
    elif movement_type == "salida":
        product.stock = max(0, product.stock - quantity)
    elif movement_type == "ajuste":
        product.stock = quantity

    db.session.add(
        InventoryMovement(
            product_id=product.id,
            movement_type=movement_type,
            quantity=quantity,
            note=note,
        )
    )
    db.session.commit()
    return redirect(url_for("dashboard"))


@app.route("/etiquetas")
@login_required
def labels():
    products = Product.query.filter_by(active=True).order_by(Product.name).all()
    return render_template("labels.html", products=products)


@app.route("/movimientos")
@login_required
def movements():
    page = max(request.args.get("page", 1, type=int), 1)
    records = InventoryMovement.query.order_by(
        InventoryMovement.created_at.desc()
    ).paginate(page=page, per_page=30, error_out=False)
    return render_template("movements.html", records=records)


@app.route("/ventas")
@login_required
def sales_history():
    page = max(request.args.get("page", 1, type=int), 1)
    sales = Sale.query.order_by(Sale.created_at.desc()).paginate(
        page=page, per_page=30, error_out=False
    )
    return render_template("sales.html", sales=sales)


@app.route("/ventas/<int:sale_id>/anular", methods=["POST"])
@login_required
def void_sale_admin(sale_id):
    if request.form.get("csrf_token") != session.get("csrf_token"):
        flash("Solicitud no autorizada.", "error")
        return redirect(url_for("sales_history"))
    sale = Sale.query.get_or_404(sale_id)
    if sale.voided:
        flash("Esta venta ya estaba anulada.", "error")
        return redirect(url_for("sales_history"))
    reason = (
        request.form.get("reason", "").strip()
        or "Anulada desde el panel de administración"
    )
    for item in sale.items:
        product = Product.query.get(item.product_id)
        quantity_to_return = item.quantity - item.returned_quantity
        if quantity_to_return <= 0:
            continue
        if product:
            product.stock += quantity_to_return
            db.session.add(
                InventoryMovement(
                    product_id=product.id,
                    movement_type="entrada",
                    quantity=quantity_to_return,
                    note=f"Cancelación de venta #{sale.id} (admin)",
                )
            )
        item.returned_quantity = item.quantity

    sale.voided = True
    sale.voided_at = datetime.now(timezone.utc)
    sale.void_reason = reason[:200]
    sale.void_source = "admin"
    db.session.commit()
    flash(f"Venta #{sale.id} anulada.", "success")
    return redirect(url_for("sales_history"))


@app.route("/reportes")
@login_required
def reports():
    today = today_local()
    end = request.args.get("end") or today.isoformat()
    start = request.args.get("start") or (today - timedelta(days=6)).isoformat()
    try:
        start_day = datetime.strptime(start, "%Y-%m-%d").date()
        end_day = datetime.strptime(end, "%Y-%m-%d").date()
    except ValueError:
        start_day = end_day = today
        start = end = today.isoformat()
    range_start, range_end = day_bounds_utc(start_day, end_day)
    all_sales = Sale.query.filter(
        Sale.created_at >= range_start,
        Sale.created_at < range_end,
    ).all()
    sales = [sale for sale in all_sales if not sale.voided]
    product_totals = {}
    for sale in sales:
        for item in sale.items:
            key = item.product.name if item.product else "Producto eliminado"
            record = product_totals.setdefault(key, {"quantity": 0, "total": 0})
            quantity = item.quantity - item.returned_quantity
            record["quantity"] += quantity
            record["total"] += item.unit_price * quantity
    for record in product_totals.values():
        record["total"] = round(record["total"], 2)
    top_products = sorted(
        product_totals.items(), key=lambda entry: entry[1]["quantity"], reverse=True
    )[:10]
    revenue = round(sum(sale.total for sale in sales), 2)
    profit = round(
        sum(
            (item.unit_price - (item.product.cost if item.product else 0))
            * (item.quantity - item.returned_quantity)
            for sale in sales
            for item in sale.items
        ),
        2,
    )
    return render_template(
        "reports.html",
        start=start,
        end=end,
        sales_count=len(sales),
        revenue=revenue,
        profit=profit,
        top_products=top_products,
        voided_count=sum(1 for sale in all_sales if sale.voided),
        returned_count=sum(
            item.returned_quantity for sale in all_sales for item in sale.items
        ),
    )


@app.route("/cierre-caja")
@login_required
def cash_closing():
    selected = request.args.get("date") or today_local().isoformat()
    try:
        day = datetime.strptime(selected, "%Y-%m-%d").date()
    except ValueError:
        day = today_local()
        selected = day.isoformat()
    day_start, day_end = day_bounds_utc(day)
    sales = Sale.query.filter(
        Sale.created_at >= day_start, Sale.created_at < day_end
    ).all()
    active_sales = [sale for sale in sales if not sale.voided]
    expected_cash = round(
        sum(
            sale.total
            - sum(item.unit_price * item.returned_quantity for item in sale.items)
            for sale in active_sales
        ),
        2,
    )
    return render_template(
        "cash_closing.html",
        selected=selected,
        sales_count=len(active_sales),
        voided_count=sum(1 for sale in sales if sale.voided),
        expected_cash=expected_cash,
    )


@app.route("/exportar/inventario.csv")
@login_required
def export_inventory():
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "SKU",
            "Nombre",
            "Categoría",
            "Modelo",
            "Variante",
            "Costo",
            "Precio",
            "Stock",
            "Estado",
        ]
    )
    for product in Product.query.filter_by(active=True).order_by(Product.name):
        writer.writerow(
            [
                product.sku,
                product.name,
                product.category,
                product.phone_model,
                product.variant or "",
                product.cost,
                product.price,
                product.stock,
                product.status(),
            ]
        )
    return send_file(
        io.BytesIO(output.getvalue().encode("utf-8-sig")),
        mimetype="text/csv",
        as_attachment=True,
        download_name="inventario.csv",
    )


@app.route("/exportar/ventas.csv")
@login_required
def export_sales():
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        ["Ticket", "Fecha", "Total", "Efectivo recibido", "Cambio", "Estado"]
    )
    for sale in Sale.query.order_by(Sale.created_at.desc()):
        writer.writerow(
            [
                sale.id,
                to_local(sale.created_at).strftime("%Y-%m-%d %H:%M"),
                sale.total,
                sale.cash_received,
                sale.change_amount,
                "Anulada" if sale.voided else "Activa",
            ]
        )
    return send_file(
        io.BytesIO(output.getvalue().encode("utf-8-sig")),
        mimetype="text/csv",
        as_attachment=True,
        download_name="ventas.csv",
    )


@app.route("/respaldo")
@login_required
def backup_database():
    backup_dir = os.path.join(DATA_DIR, "backups")
    os.makedirs(backup_dir, exist_ok=True)
    stamp = to_local(datetime.now(timezone.utc)).strftime("%Y%m%d-%H%M%S")
    filename = f"inventario-{stamp}.db"
    destination = os.path.join(backup_dir, filename)
    db.session.remove()
    shutil.copy2(DB_PATH, destination)
    flash(f"Respaldo creado: {filename}", "success")
    return redirect(url_for("dashboard"))


# ---------- Pantalla de cobro (separada, sin login — la usa el cajero) ----------


@app.route("/cobro")
@app.route("/cajero")
def checkout():
    return render_template("checkout.html")


@app.route("/api/buscar/<sku>")
def api_find_product(sku):
    product = Product.query.filter_by(sku=sku, active=True).first()
    if not product:
        return jsonify({"error": "Producto no encontrado"}), 404
    return jsonify(product.to_dict())


@app.route("/api/buscar-nombre")
def api_search_by_name():
    query = request.args.get("q", "").strip()
    if not query:
        return jsonify([])
    like = f"%{query}%"
    products = (
        Product.query.filter_by(active=True)
        .filter(db.or_(Product.name.ilike(like), Product.phone_model.ilike(like)))
        .order_by(Product.name)
        .limit(8)
        .all()
    )
    return jsonify([p.to_dict() for p in products])


@app.route("/api/inventario")
def api_inventory_readonly():
    """Vista de solo lectura del inventario para el cajero: sin costo ni datos sensibles."""
    products = Product.query.filter_by(active=True).order_by(Product.name).all()
    return jsonify(
        [
            {
                "id": p.id,
                "name": p.name,
                "sku": p.sku,
                "category": p.category,
                "stock": p.stock,
                "price": p.price,
                "status": p.status(),
            }
            for p in products
        ]
    )


@app.route("/api/vender", methods=["POST"])
def api_sell():
    csrf_error = validate_csrf()
    if csrf_error:
        return csrf_error
    data = request.get_json(silent=True) or {}
    items = data.get("items", [])
    payment_method = "efectivo"

    if not items:
        return jsonify({"error": "No hay artículos en la venta"}), 400

    total = 0
    sale_items = []
    for item in items:
        product = db.session.get(Product, item.get("product_id"))
        quantity = item.get("quantity", 0)
        if (
            not product
            or not isinstance(quantity, int)
            or quantity <= 0
            or product.stock < quantity
        ):
            return (
                jsonify({"error": f"Stock insuficiente para {item.get('name', '')}"}),
                400,
            )
        total += product.price * quantity
        sale_items.append((product, quantity))

    cash_received = data.get("cash_received", 0)
    if not isinstance(cash_received, (int, float)) or cash_received < total:
        return jsonify({"error": "El efectivo recibido no cubre el total"}), 400
    sale = Sale(
        total=total,
        payment_method=payment_method,
        cash_received=cash_received,
        change_amount=cash_received - total,
    )
    db.session.add(sale)
    db.session.flush()

    for product, quantity in sale_items:
        db.session.add(
            SaleItem(
                sale_id=sale.id,
                product_id=product.id,
                quantity=quantity,
                unit_price=product.price,
            )
        )
        product.stock -= quantity
        db.session.add(
            InventoryMovement(
                product_id=product.id,
                movement_type="salida",
                quantity=quantity,
                note=f"Venta #{sale.id}",
            )
        )

    db.session.commit()
    return jsonify({"sale_id": sale.id, "total": total})


@app.route("/api/deshacer/<int:sale_id>", methods=["POST"])
def api_undo_sale(sale_id):
    csrf_error = validate_csrf()
    if csrf_error:
        return csrf_error
    sale = Sale.query.get_or_404(sale_id)
    if sale.voided:
        return jsonify({"error": "Esta venta ya fue anulada"}), 400
    created_at = sale.created_at
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    age_seconds = (datetime.now(timezone.utc) - created_at).total_seconds()
    if age_seconds > CAJERO_VOID_WINDOW_MINUTES * 60:
        return (
            jsonify(
                {
                    "error": (
                        "Esta venta ya no se puede anular desde el mostrador "
                        "(pasaron más de "
                        f"{CAJERO_VOID_WINDOW_MINUTES} minutos). Pide a un "
                        "administrador que la anule desde el panel."
                    )
                }
            ),
            403,
        )
    reason = ((request.get_json(silent=True) or {}).get("reason") or "").strip()
    if not reason:
        return jsonify({"error": "Indica el motivo de la cancelación"}), 400

    for item in sale.items:
        product = Product.query.get(item.product_id)
        quantity_to_return = item.quantity - item.returned_quantity
        if quantity_to_return <= 0:
            continue
        if product:
            product.stock += quantity_to_return
            db.session.add(
                InventoryMovement(
                    product_id=product.id,
                    movement_type="entrada",
                    quantity=quantity_to_return,
                    note=f"Cancelación de venta #{sale.id}",
                )
            )
        item.returned_quantity = item.quantity

    sale.voided = True
    sale.voided_at = datetime.now(timezone.utc)
    sale.void_reason = reason[:200]
    sale.void_source = "cajero"
    db.session.commit()
    return jsonify({"ok": True})


@app.route("/api/devolver/<int:sale_id>/<int:item_id>", methods=["POST"])
def api_return_item(sale_id, item_id):
    # Las devoluciones parciales las hace solo un administrador (desde el
    # historial de ventas). El mostrador solo puede deshacer una venta reciente.
    if not session.get("is_admin"):
        return jsonify({"error": "Solo un administrador puede registrar devoluciones"}), 403
    csrf_error = validate_csrf()
    if csrf_error:
        return csrf_error
    sale = db.session.get(Sale, sale_id)
    item = db.session.get(SaleItem, item_id)
    if not sale or not item or item.sale_id != sale.id or sale.voided:
        return jsonify({"error": "Venta o artículo inválido"}), 400
    try:
        quantity = int((request.get_json(silent=True) or {}).get("quantity", 0))
    except (TypeError, ValueError):
        quantity = 0
    available = item.quantity - item.returned_quantity
    if quantity <= 0 or quantity > available:
        return jsonify({"error": "Cantidad de devolución inválida"}), 400
    product = db.session.get(Product, item.product_id)
    if product:
        product.stock += quantity
        db.session.add(
            InventoryMovement(
                product_id=product.id,
                movement_type="entrada",
                quantity=quantity,
                note=f"Devolución de venta #{sale.id}",
            )
        )
    item.returned_quantity += quantity
    db.session.commit()
    return jsonify({"ok": True, "returned": item.returned_quantity})


@app.route("/ticket/<int:sale_id>")
def ticket(sale_id):
    sale = Sale.query.get_or_404(sale_id)
    return render_template("ticket.html", sale=sale)


if __name__ == "__main__":
    app.run(debug=app.config["DEBUG"], port=5000)

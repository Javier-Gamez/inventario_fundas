import os
import barcode
from barcode.writer import ImageWriter

LABELS_DIR = os.path.join(os.path.dirname(__file__), "static", "labels")
os.makedirs(LABELS_DIR, exist_ok=True)

# Categorías de producto soportadas y el prefijo que usa cada una en el SKU.
# El orden aquí es el orden en que aparecen en los formularios y filtros.
PRODUCT_CATEGORIES = [
    "Funda",
    "Protector de pantalla",
    "Cargador",
    "Cable",
    "Audífonos",
    "Power bank",
    "Otro accesorio",
]

CATEGORY_SKU_PREFIX = {
    "Funda": "FUN",
    "Protector de pantalla": "PRO",
    "Cargador": "CAR",
    "Cable": "CAB",
    "Audífonos": "AUD",
    "Power bank": "PWB",
    "Otro accesorio": "ACC",
}

DEFAULT_CATEGORY = "Otro accesorio"


def normalize_category(value: str) -> str:
    """Devuelve una categoría válida de PRODUCT_CATEGORIES a partir de texto
    libre (ej. de un CSV importado); si no coincide con ninguna, usa la
    categoría por defecto."""
    value = (value or "").strip()
    for category in PRODUCT_CATEGORIES:
        if category.lower() == value.lower():
            return category
    return DEFAULT_CATEGORY


def _ascii_alnum(text: str) -> str:
    """Deja solo letras/dígitos ASCII (el código de barras Code128 no admite
    acentos u otros caracteres fuera de ese rango, ej. "Audífonos")."""
    return "".join(c for c in text if c.isalnum() and c.isascii())


def generate_sku(category: str, phone_model: str, variant: str, running_number: int) -> str:
    """Genera un SKU legible, ej: FUN-IP13-TR-001 (funda) o ACC-CABLEUS-GEN-004."""
    prefix = CATEGORY_SKU_PREFIX.get(category, "ACC")
    model_source = phone_model or category
    model_code = _ascii_alnum(model_source.upper())[:6] or "GEN"
    variant_code = _ascii_alnum((variant or "GEN").upper())[:3] or "GEN"
    return f"{prefix}-{model_code}-{variant_code}-{running_number:03d}"


def generate_barcode_image(sku: str) -> str:
    """Genera la imagen del código de barras (Code128) para un SKU y devuelve la ruta relativa."""
    code128 = barcode.get_barcode_class("code128")
    writer = ImageWriter()
    writer.set_options({
        "module_height": 12.0,
        "font_size": 8,
        "text_distance": 3,
        "quiet_zone": 2,
    })
    filename = sku.replace("/", "-")
    filepath = os.path.join(LABELS_DIR, filename)
    saved_path = code128(sku, writer=writer).save(filepath)
    return os.path.relpath(saved_path, os.path.dirname(__file__))

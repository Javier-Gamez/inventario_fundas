import os
import barcode
from barcode.writer import ImageWriter

LABELS_DIR = os.path.join(os.path.dirname(__file__), "static", "labels")
os.makedirs(LABELS_DIR, exist_ok=True)


def generate_sku(phone_model: str, variant: str, running_number: int) -> str:
    """Genera un SKU legible, ej: FND-IP13-TR-001"""
    model_code = "".join(c for c in phone_model.upper() if c.isalnum())[:6]
    variant_code = "".join(c for c in (variant or "GEN").upper() if c.isalnum())[:3]
    return f"FND-{model_code}-{variant_code}-{running_number:03d}"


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

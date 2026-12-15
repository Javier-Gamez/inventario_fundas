# Inventario de fundas

Sistema de control de inventario para un negocio de venta de fundas de celular
y accesorios (cargadores, cables, audífonos, protectores, power banks, etc.),
con generación de códigos de barras internos, panel de administración
protegido por login, y una pantalla de cobro separada para quien atiende el
mostrador.

## Instalación

1. Instala Python 3.10 o superior.
2. Abre una terminal en esta carpeta e instala las dependencias:

   ```
   pip install -r requirements.txt
   ```

3. (Opcional) Copia `.env.example` como `.env` y ajusta los valores. Ver la
   sección [Variables de entorno](#variables-de-entorno).

## Ejecutar en desarrollo

```
python app.py
```

Esto abre el servidor en `http://127.0.0.1:5000`.

- **Panel de administración:** `http://127.0.0.1:5000/` (requiere iniciar sesión)
- **Pantalla de cobro (para el cajero):** `http://127.0.0.1:5000/cajero` (acceso libre, sin login)

## Ejecutar en producción

El servidor de desarrollo de Flask no está pensado para uso real (es
mono-hilo y no maneja bien varias conexiones a la vez). Para desplegar en el
negocio, usa el punto de entrada `wsgi.py`, que sirve la app con
[waitress](https://docs.pylonsproject.org/projects/waitress/):

```
python wsgi.py
```

Por defecto escucha en `0.0.0.0:5000`, es decir, queda accesible desde
cualquier otro dispositivo de la misma red local (por ejemplo, una tablet en
el mostrador). Puedes cambiarlo con las variables de entorno `HOST` y `PORT`.

**Antes de desplegar en el negocio real:**

- Define `INVENTARIO_SECRET_KEY` con un valor propio y fijo (ver abajo). Si no
  lo defines, la app genera uno automáticamente y lo guarda en `.secret_key`
  — funciona, pero conviene fijarlo tú mismo para no depender de ese archivo.
- Cambia la contraseña de administrador (la app te obligará a hacerlo en el
  primer inicio de sesión).
- Si vas a exponer la app fuera de tu red local, hazlo detrás de HTTPS (por
  ejemplo con un proxy como nginx o Caddy) y define `SESSION_COOKIE_SECURE=1`.

### Usuario administrador por defecto

Al ejecutar la app por primera vez se crea automáticamente una cuenta
`admin` con una **contraseña aleatoria**, que se muestra una sola vez en la
consola y se guarda en `credenciales_iniciales.txt` (este archivo no se sube
al repositorio). La app te pedirá cambiarla la primera vez que inicies
sesión — no podrás usar el panel hasta hacerlo. Después de cambiarla, borra
`credenciales_iniciales.txt`.

Después de 5 intentos fallidos de inicio de sesión seguidos desde el mismo
origen, el acceso se bloquea temporalmente por 5 minutos.

## Variables de entorno

Ver `.env.example` para la lista completa. Las más importantes:

| Variable | Para qué sirve | Default |
|---|---|---|
| `INVENTARIO_SECRET_KEY` | Firma las sesiones. Fíjala en producción. | se genera y persiste en `.secret_key` |
| `FLASK_DEBUG` | Activa el modo debug de Flask (solo desarrollo). | `0` |
| `SESSION_COOKIE_SECURE` | Exige HTTPS para la cookie de sesión. | `0` |
| `HOST` / `PORT` | Dirección donde escucha `wsgi.py`. | `0.0.0.0` / `5000` |
| `TIMEZONE` | Zona horaria del negocio. Define cuándo empieza y termina el "día" en reportes, cierre de caja y tickets. | `America/Mexico_City` |
| `INVENTARIO_DATA_DIR` | Carpeta de la base de datos, la clave secreta y los respaldos. | la carpeta del proyecto |

Si instalas `python-dotenv` (ya incluido en `requirements.txt`) puedes poner
estas variables en un archivo `.env` en la raíz del proyecto y se cargan
automáticamente.

## Pruebas

```
pip install -r requirements-dev.txt
pytest
```

Las pruebas usan una carpeta temporal, así que no tocan tu base de datos real.
Cubren la zona horaria (el cierre de caja y los reportes incluyen las ventas de
la noche), la detección de productos duplicados y la validación de datos.

## Roles y permisos

- **Administrador** (con login): agregar productos (uno por uno o importando
  un CSV), eliminarlos del inventario, editarlos, registrar entradas y
  ajustes de stock, consultar movimientos, consultar ventas, anular
  cualquier venta (incluso antiguas), exportar CSV, crear respaldos, cambiar
  la contraseña e imprimir hojas de etiquetas.
- **Cajero / mostrador** (sin login, pantalla `/cajero`): escanear un código
  de barras, filtrar el catálogo por categoría (fundas, cargadores, cables,
  audífonos...) o por nombre, y tocar el producto para agregarlo a la venta
  — sin necesidad de conocer el nombre exacto. Cobra exclusivamente en
  efectivo, calcula el cambio, permite editar cantidades, deshacer la última
  venta si hubo un error (solo dentro de los primeros 30 minutos; pasado ese
  tiempo debe pedírselo a un administrador) e imprimir el ticket. Las
  cancelaciones exigen un motivo y quedan registradas con fecha y origen. No
  puede agregar ni eliminar productos ni ver costos.

## Flujo de uso típico

1. **Dar de alta productos** (admin): panel → "Agregar producto" para uno a
   la vez, o "Importar productos CSV" para cargar el catálogo inicial de
   golpe. Cada producto tiene una **categoría** (Funda, Protector de
   pantalla, Cargador, Cable, Audífonos, Power bank, Otro accesorio); el
   modelo de celular solo aplica a fundas/protectores y se puede dejar en
   blanco para el resto. En ambos casos se genera automáticamente el código
   interno (SKU, con un prefijo según la categoría) y la imagen de código de
   barras.
2. **Imprimir etiquetas** (admin): botón "Etiquetas" — hoja lista para pegar
   en cada artículo.
3. **Vender** (cajero, en `/cajero`): escanea el código de barras, o navega
   el catálogo por categoría/nombre y toca el producto para agregarlo. El
   sistema arma el ticket y descuenta el stock al cobrar. Si algo salió mal,
   "Deshacer venta" regresa el stock y anula la venta (dentro de los
   primeros 30 minutos). "Imprimir ticket" abre una nota lista para
   imprimir.
4. **Reabastecer** (admin): junto a cada producto hay un botón rápido de
   "+ Entrada" para sumar stock cuando llega mercancía.
5. **Eliminar un producto** (admin): botón "Eliminar" en la fila del producto
   (no se borra el historial de ventas pasado, solo deja de aparecer en el
   inventario activo).

## Estructura del proyecto

```
app.py                Rutas y lógica principal (Flask)
wsgi.py                Punto de entrada para producción (waitress)
auth.py                Protección de rutas de administrador (login_required)
models.py              Modelos de base de datos (SQLite vía SQLAlchemy)
barcode_gen.py         Categorías de producto, generación de SKU y del código de barras
timeutils.py           Conversión entre UTC (como se guarda) y la hora local del negocio
tests/                 Pruebas automáticas (pytest)
templates/             Páginas HTML (login, dashboard, alta/importación de
                        producto, etiquetas, cobro, ticket, etc.)
static/css/            Estilos
static/labels/         Imágenes de códigos de barras generadas (se crean solas)
inventario.db          Base de datos SQLite (se crea sola al ejecutar por
                        primera vez, junto con el usuario admin por defecto)
.secret_key            Clave de sesión generada automáticamente (no se sube a git)
credenciales_iniciales.txt  Contraseña inicial del admin (no se sube a git)
```

## Notas

- Las fechas se guardan en UTC y se muestran en la hora local definida con
  `TIMEZONE`; un "día" de reporte o de cierre de caja va de medianoche a
  medianoche local.
- Dos productos se consideran duplicados si coinciden en categoría, modelo y
  variante (o en categoría, nombre y variante cuando no tienen modelo). Una
  funda y un protector del mismo modelo y color son productos distintos.
- Las ventas y anulaciones requieren el token CSRF de la sesión del cajero.
- La devolución parcial solo la puede registrar un administrador, desde el
  historial de ventas; el mostrador solo puede deshacer una venta reciente. La
  anulación completa de cualquier venta está disponible desde el panel admin.
- Las ventas no se borran: una cancelación conserva el ticket y marca su estado.
- El reporte y el cierre de caja excluyen ventas anuladas y descuentan devoluciones.
- El cierre de caja permite anotar el efectivo contado físicamente y ver la
  diferencia contra lo esperado según las ventas del día.
- El respaldo manual se guarda en la carpeta `backups/`.
- La aplicación inicia con `debug` desactivado; usa `FLASK_DEBUG=1` solo durante desarrollo.

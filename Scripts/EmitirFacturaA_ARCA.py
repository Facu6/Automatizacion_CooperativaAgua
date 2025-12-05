# -*- coding: utf-8 -*-
from __future__ import annotations
import json, base64
import logging
import os
import calendar
import sys
import traceback

from datetime import datetime
from pathlib import Path
from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.graphics.barcode import qr
from reportlab.graphics.shapes import Drawing
from reportlab.graphics import renderPDF
from reportlab.lib import colors
from decimal import Decimal, InvalidOperation
from dotenv import load_dotenv 
from google.oauth2 import service_account
from googleapiclient.http import MediaFileUpload
from googleapiclient.discovery import build
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request



sys.path.append('/opt/project/app')
from notificacionError import notificate_error                    # Función para notificar alerta de error a gmail "automatizar.clientes@gmail.com"
from Estructura_PDFfactura import generar_factura_desde_template




# =============================
# === CONFIGURACIÓN LOGGING ===
# =============================
LOGS_DIR = Path('Logs')
LOGS_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOGS_DIR / 'ConversionesPDF.log'

logger = logging.getLogger('CONVERSIONES_PDF_A')
logger.setLevel(logging.INFO)

# Evita duplicar handlers si se importa varias veces
if not logger.handlers:
    fh = logging.FileHandler(LOG_FILE, encoding='utf-8')
    ch = logging.StreamHandler() # Consola
    fmt = logging.Formatter('%(asctime)s | %(levelname)s | '
        '%(filename)s:%(lineno)d | %(funcName)s | '
        '%(message)s')
    fh.setFormatter(fmt)
    ch.setFormatter(fmt)  
    logger.addHandler(fh)
    logger.addHandler(ch)




# ==========================
# ====== DATOS EMISOR ======
# ==========================
load_dotenv()

datos_emisor = json.loads(os.getenv('DATOS_EMISOR'))


# ===============================================
# ======== FUNCIÓN CONEXIÓN GOOGLE DRIVE ========
# ===============================================

# Ruta base del proyecto (../ desde Scripts)
BASE_DIR = Path(__file__).resolve().parents[1]  
CLAVES_DIR = BASE_DIR / 'Claves'
OAUTH_CLIENT_PATH = CLAVES_DIR / 'credential_oauth_google.json'
token_path = BASE_DIR/ 'Claves' / 'token_drive.json'

# CREDENTIALS_JSON_B64 = os.getenv('GOOGLE_CREDENTIALS_JSON_BASE64')    # Para VPS
# CREDENTIALS_JSON = os.getenv('GOOGLE_CREDS')
GOOGLE_DRIVE_SCOPES = ['https://www.googleapis.com/auth/drive.file']
folder_id = os.getenv('FOLDER_ID_FACTURAS_A')


def get_DriveService(scopes=GOOGLE_DRIVE_SCOPES):

  """
  Crea y retorna un cliente autenticado de Google Drive usando una Cuenta de Servicio.
  Requiere:
    - CREDENTIALS_JSON: Json de la cuenta de servicio
    - GOOGLE_DRIVE_SCOPES: Lista de permisos 
  """
  
  try:
    creds = None
    
    # Si ya existe un token, lo reutilizamos
    if token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), GOOGLE_DRIVE_SCOPES)
        
    
    # Si no hay credenciales válidas, iniciar flujo OAuth
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        
        else:
            flow = InstalledAppFlow.from_client_secrets_file(
                str(OAUTH_CLIENT_PATH), GOOGLE_DRIVE_SCOPES
            )
            creds = flow.run_local_server(port=0)
        
        # Guardar token para futuras ejecuciones
        with token_path.open('w') as token_file:
            token_file.write(creds.to_json())
    
    # Crear servicio de Drive
    service = build('drive', 'v3', credentials=creds)
    return service
            
  
  except Exception as e:
    logger.exception(f'Error al crear el servicio de Google Drive: {e}')
    raise



# =====================================
# ======= UTILIDADES DE FORMATO =======
# =====================================

def as_float(x):
    s = str(x).strip()
    if not s:
        return 0.0

    # Quitamos símbolos no numéricos básicos
    s = s.replace("$", "").replace(" ", "")

    if not s:
        return 0.0

    # Posiciones de la última coma y el último punto
    comma = s.rfind(",")
    dot = s.rfind(".")

    try:
        if comma == -1 and dot == -1:
            # No hay separadores, número "pelado"
            return float(s)

        if comma != -1 and dot != -1:
            # Tiene coma y punto. El separador decimal suele ser el que está más a la derecha.
            if comma > dot:
                # Ej: "15.400,00"  -> coma decimal, punto miles
                s = s.replace(".", "").replace(",", ".")
            else:
                # Ej: "15,400.00"  -> punto decimal, coma miles
                s = s.replace(",", "")
        else:
            # Solo coma o solo punto
            if comma != -1:
                # Solo coma: asumimos coma decimal, quitamos puntos por si hay
                s = s.replace(".", "").replace(",", ".")
            else:
                # Solo punto: asumimos punto decimal, quitamos comas por si hay
                s = s.replace(",", "")

        return float(s)
    except Exception:
        return 0.0

def to_decimal(x):
    if x is None:
        return Decimal("0")
    if isinstance(x, (int, float, Decimal)):
        return Decimal(str(x))
    # limpiar strings tipo "$ 1.234,56" o "1,234.56"
    s = str(x).strip()
    s = s.replace("$", "").replace(" ", "")
    # si hay coma como decimal (formato AR), convertir a punto
    if "," in s and "." not in s:
        s = s.replace(".", "")     # quita miles con punto
        s = s.replace(",", ".")    # cambia decimal a punto
    else:
        # "1,234.56" -> quitar separador de miles coma
        parts = s.split(".")
        if len(parts) == 2 and "," in parts[0]:
            s = s.replace(",", "")
    try:
        return Decimal(s)
    except InvalidOperation:
        return Decimal("0")

def fmt_mon(n):
    v = to_decimal(n)
    # 1) formato US con coma miles y punto decimal
    s = f"{v:,.2f}"
    # 2) convertir a notación AR: punto miles, coma decimal
    return s.replace(",", "X").replace(".", ",").replace("X", ".")

def url_qr_afip(payload_dict):
    
    # JSON minificado -> base64 -> URL QR AFIP
    b = json.dumps(payload_dict, separators=(",", ":")).encode("utf-8")
    
    base_64 = "https://www.afip.gob.ar/fe/qr/?p="+base64.b64encode(b).decode("ascii")
    
    return "https://www.afip.gob.ar/fe/qr/?p="+base64.b64encode(b).decode("ascii")
 
def draw_qr(c, x, y, size, data_url):
    """
    Dibuja un QR en coordenadas y tamaño en PUNTOS.
    """
    code = qr.QrCodeWidget(data_url)
    b = code.getBounds()
    w, h = b[2] - b[0], b[3] - b[1]

    d = Drawing(size, size, transform=[size / w, 0, 0, size / h, 0, 0])
    d.add(code)

    # x, y ya están en puntos, no multiplicamos por mm
    renderPDF.draw(d, c, x, y)

def letra_por_tipo_cbte(cbte_tipo:int):
    """
    Mapea la letra del comprobante correspondiente al ID del tipo de comprobante
    """
    return {1: 'A', 6: 'B', 11: 'C'}.get(int(cbte_tipo), '?')

def formatear_fecha(fecha_yyyymmdd: str):
    """
    Si viene en formato "YYYYMMDD" -> DD/MM/YYYY
    """
    if not fecha_yyyymmdd or len(fecha_yyyymmdd) != 8 or not fecha_yyyymmdd.isdigit():
        raise ValueError('Fecha inválida')
    
    return f'{fecha_yyyymmdd[6:8]}/{fecha_yyyymmdd[4:6]}/{fecha_yyyymmdd[0:4]}'
    
def formatear_fecha_qr(fecha_yyyymmdd: str):
    """
    Si viene en formato "YYYYMMDD" -> DD/MM/YYYY
    """
    if not fecha_yyyymmdd or len(fecha_yyyymmdd) != 8 or not fecha_yyyymmdd.isdigit():
        raise ValueError('Fecha inválida')
    
    fecha = f'{fecha_yyyymmdd[6:8]}/{fecha_yyyymmdd[4:6]}/{fecha_yyyymmdd[0:4]}'
    
    fecha = datetime.strptime(fecha, "%d/%m/%Y").strftime("%Y-%m-%d")
    
    
    return fecha

def formatear_cuit_qr(cuit):
    
    """
    Elimina "-" en CUIT y lo devuelve como cadena continua.
    Ejemplo: 30-65921346-6 -> 30659213466
    """
    cuit = cuit.replace('-', '')
    return cuit
    
def generar_items_factura(datos_factura):
    """
    Genera un item por cada elemento de 'detalle_unitario'.
    Cada item:
      - Usa la misma descripción base (CARGO FIJO..., USUARIO, DOMICILIO, etc.)
      - Toma cantidad, costo unitario e importe de cada detalle_unitario.
    """

    descripcion_base = (
        "CARGO FIJO MAXIMO ASIGNADO\n"
        "DEL SERVICIO DEL AGUA POTABLE\n"
        f"USUARIO {datos_factura['titular']}\n"
        f"DOMICILIO {datos_factura['domicilio']}\n"
        f"PERIODO {datos_factura['mes']} {datos_factura['anio']}\n"
        f"PAGADO POR {datos_factura.get('entidad', 'NO ESPECIFICADO')}"
    )

    items = []

    for det in datos_factura.get("detalle_unitario", []):
        print("DEBUG → det['importe'] =", det["importe"], " | tipo:", type(det["importe"]))
        print("DEBUG → det['costo_unitario'] =", det["costo_unitario"], " | tipo:", type(det["costo_unitario"]))
        print("DEBUG → det['cantidad_m3'] =", det["cantidad_m3"], " | tipo:", type(det["cantidad_m3"]))

        items.append({
            "descripcion": descripcion_base,
            "item_cantidad": det["cantidad_m3"],
            "item_precio_unit": det["costo_unitario"],
            "item_unidadMedida": "m3",
            "item_porc_bonif": 0.0,
            "item_subtotal": det["importe"],   # o as_float(det["importe"]) si lo necesitás numérico
            "item_iva21": "21 %",
            "item_subtotalIva": (det["importe"] * 1.21)
        })

    print(f'=============== [ITEMS GENERADOS] ===============\n {json.dumps(items, indent=2, ensure_ascii=False)}')
    return items

def calcular_periodos(fecha_str: str):
    """
    Realiza el calculo para obtener los detalles de la factura:
        - "periodo_desde" -> "Período Facturado Desde"
        - "periodo_hasta" -> "Hasta"
        - "vto_pago" -> "Fecha de Vto. para el pago"
    
    Por ejemplo recibe "10/09/2025":
        * periodo_desde: 10/09/2025,
        * periodo_hasta: 30/09/2025,
        * vto_pago: 30/09/2025
    """
    
    fecha = datetime.strptime(fecha_str, '%d/%m/%Y')
    
    # periodo_desde: El mismo día del pago
    periodo_desde = fecha.strftime('%d/%m/%Y')
    
    # periodo_hasta: Último día del mes de esa fecha
    ultimo_dia = calendar.monthrange(fecha.year, fecha.month)[1]
    fecha_hasta = fecha.replace(day=ultimo_dia)
    periodo_hasta = fecha_hasta.strftime('%d/%m/%Y')

    # vto_pago: Asumimos igual al último día del mes
    vto_pago = periodo_hasta
    
    return periodo_desde, periodo_hasta, vto_pago



# =================================================================
# ====== RENDER DE UNA COPIA (ORIGINAL/DUPLICADO/TRIPLICADO) ======
# =================================================================

def dibujar_copia(c, datos, etiqueta_copia):
    """
    Dibuja una copia de la factura clonando el layout del PDF original
    según facturaA_template.json, pero reemplazando los valores dinámicos
    (fechas, totales, CAE, etc.) por los de `datos`.
    """
    
    TEMPLATE_JSON_PATH = Path(__file__).with_name("facturaA_template.json")

    with TEMPLATE_JSON_PATH.open(encoding="utf-8") as f:
        _TPL = json.load(f)

    _PAGE = _TPL["pages"][0]
    _PAGE_W = _PAGE["width"]
    _PAGE_H = _PAGE["height"]
    _SPANS = _PAGE["spans"]
    _DRAWINGS = _PAGE["drawings"]
    
    
    
    # ===== Tamaño de página según la factura original =====
    c.setPageSize((_PAGE_W, _PAGE_H))

    # ===== Helpers =====
    def _set_font(fontname, size):
        # Si en el JSON la fuente original tiene "Bold", usamos negrita
        if "Bold" in (fontname or ""):
            safe_name = "Helvetica-Bold"
        else:
            safe_name = "Helvetica"

        try:
            c.setFont(safe_name, size)
        except Exception:
            # Fallback por las dudas
            c.setFont("Helvetica", size)

    def _y_rl(y_bottom):
        """Convierte y del bbox (bottom, sistema MuPDF) a y de ReportLab."""
        return _PAGE_H - y_bottom

    def find_span(texto):
        """Devuelve el span cuya cadena está exactamente en el PDF modelo."""
        for s in _SPANS:
            if s["text"].strip() == texto.strip():
                return s
        return None
    
    def draw_multiline_from_span(c, marker_text, text, font_name="Helvetica", font_size=8, leading=9):
        span = find_span(marker_text)
        if not span:
            print(f"[WARN] No encontré el span para: {marker_text!r}")
            return

        x0, y0, x1, y1 = span["bbox"]
        x = x0
        # 👈 acá usamos el helper _y_rl, no y_rl (que es un float en los bucles)
        y = _y_rl(y1)

        c.setFont(font_name, font_size)

        for i, line in enumerate(text.split("\n")):
            c.drawString(x, y - i * leading, line)


    # Mapeo: índice del span -> nombre lógico del campo dinámico
    dynamic_spans = {
        1:  "etiqueta_copia",   # ORIGINAL (lo vamos a reemplazar por ORIGINAL/DUPLICADO/TRIPLICADO)
        12: "periodo_desde",
        13: "periodo_hasta",
        14: "vto_pago",
        15: "fecha_emision",
        16: "emisor_cuit",
        17: "receptor_cuit",
        18: "receptor_razonSocial",
        19: "receptor_domicilioComercial",
        20: "condicion_venta",
        26: "pto_vta",
        27: "nro_cmp",
        35: "emisor_cond_iva",
        36: "receptor_cond_iva",
        37: "emisor_inicio_act",
        38: "emisor_iibb",
        56: "item_cantidad",
        57: "item_unidadMedida",
        58: "item_precio_unit",
        59: "item_porc_bonif",
        60: "item_subtotal",
        61: "item_iva21",
        62: "item_subtotalIva",
        81: "cae_vto",
        82: "cae",
        87: "imp_netoGravado",
        91: "imp_iva",
        101: "imp_total"
    }

    def valor_campo(nombre):
        """Devuelve el valor de cada campo dinámico a partir de `datos`."""
        if nombre == "etiqueta_copia":
            return etiqueta_copia

        if nombre == "periodo_desde":
            return datos["periodo_desde"]

        if nombre == "periodo_hasta":
            return datos["periodo_hasta"]

        if nombre == "vto_pago":
            return datos["vto_pago"]
        
        if nombre == "fecha_emision":
            return datos["fecha_emision"]

        if nombre == "emisor_cuit":
            return datos["emisor_cuit"]
        
        if nombre == 'receptor_cuit':
            return datos['receptor_cuit']
        
        if nombre == 'receptor_razonSocial':
            return datos['receptor_razonSocial']
        
        if nombre == 'receptor_domicilioComercial':
            return datos['receptor_domicilioComercial']
        
        if nombre == "pto_vta":
            return f"{int(datos['pto_vta']):05d}"
        
        if nombre == "nro_cmp":
            return f"{int(datos['nro_cmp']):08d}"

        if nombre == "emisor_cond_iva":
            return datos.get("emisor_cond_iva", "")

        if nombre == "receptor_cond_iva":
            return datos["receptor_cond_iva"]

        if nombre == "emisor_inicio_act":
            return datos.get("emisor_inicio_act", "")
        
        if nombre == "emisor_iibb":
            return datos.get("emisor_iibb", "")

        if nombre == "item_cantidad":
            it = datos["items"][0]
            return it['item_cantidad']
            # return f"{it['item_cantidad']:.2f}".replace(".", ",")
        
        if nombre == "item_unidadMedida":
            unidadMedida = "m3"
            return unidadMedida 

        if nombre == "item_precio_unit":
            it = datos["items"][0]
            precio = it["item_precio_unit"]
            # Si ya viene como texto (por ejemplo "50.000,00"),
            # lo usamos directo para no re-formatearlo.
            if isinstance(precio, str):
                return precio

            # Si es número (float/Decimal/int), ahí sí aplicamos fmt_mon
            return fmt_mon(precio)

        if nombre == "item_subtotal":
            it = datos["items"][0]
            subtotal = it["item_subtotal"]


            if isinstance(subtotal, str):
                try:
                    subtotal = float(subtotal)
                except ValueError:
                    # Si por algún motivo viene mal, al menos no rompemos
                    subtotal = 0.0

            return fmt_mon(subtotal)


        if nombre == "item_porc_bonif":
            it = datos["items"][0]
            bonif = it.get("item_porc_bonif", 0)


            if isinstance(bonif, str):
                try:
                    bonif = float(bonif)
                except ValueError:
                    bonif = 0.0

            return fmt_mon(bonif)

        if nombre == "imp_trib":
            return fmt_mon(datos["imp_trib"])

        if nombre == "item_subtotalIva":
            it = datos["items"][0]
            subtotal_iva = it["item_subtotalIva"]
            return fmt_mon(float(subtotal_iva))
        
        if nombre == "cae_vto":
            return datos["cae_vto"]

        if nombre == "cae":
            return datos["cae"]

        if nombre == "imp_netoGravado":
            return fmt_mon(datos.get("imp_netoGravado"))
        
        if nombre == "imp_iva":
            return fmt_mon(datos.get("imp_iva", 0))
        
        if nombre == "imp_total":
            return fmt_mon(datos["imp_total"])


        return ""  # default



       # ===== 1bis) Fondo gris por columna en el encabezado =====
    from reportlab.lib import colors

    # spans que NO queremos que pinte el bucle general, porque
    # los vamos a manejar a mano (descripción + filas de items)
    descripcion_span_indices = {
        # Descripción del 1er bloque bajo "Producto / Servicio"
        49, 50, 51, 52, 53, 54, 55,
        # Descripción del 2º bloque de ejemplo
        63, 64, 65, 66, 67, 68, 69,
        # Celdas numéricas de ítems (1ª y 2ª fila de ejemplo)
        56, 57, 58, 59, 60, 61, 62,
        70, 71, 72, 73, 74, 75, 76,
    }



    # ===== 1bis) Fondo gris por columna en el encabezado =====
    from reportlab.lib import colors as rl_colors

    # Índices de los spans de los textos de cabecera
    # 39: Código / 40: Producto/Servicio / 41: Cantidad / 42: U. Medida /
    # 43: Precio Unit. / 44: % Bonif / 45: Subtotal / 46: Alicuota /
    # 47: IVA / 48: Subtotal c/IVA
    header_indices = [39, 40, 41, 42, 43, 44, 45, 46, 47, 48]

    header_spans = [(_SPANS[i], i) for i in header_indices]
    header_spans.sort(key=lambda t: t[0]["bbox"][0])

    padding_y = 3.0
    extra_left = 4
    extra_right = 8

    min_y0 = min(s["bbox"][1] for s, _ in header_spans)
    max_y1 = max(s["bbox"][3] for s, _ in header_spans)
    band_y0 = min_y0 - padding_y
    band_y1 = max_y1 + padding_y
    band_height = band_y1 - band_y0
    y_rect = _PAGE_H - band_y1

    c.setFillColorRGB(0.9, 0.9, 0.9)

    for pos, (span, idx) in enumerate(header_spans):
        x0, _, x1, _ = span["bbox"]

        if pos == 0:
            left = x0 - extra_left
        else:
            prev_span, _ = header_spans[pos - 1]
            prev_x1 = prev_span["bbox"][2]
            left = (prev_x1 + x0) / 2.0

        if pos == len(header_spans) - 1:
            right = x1 + extra_right
        else:
            next_span, _ = header_spans[pos + 1]
            next_x0 = next_span["bbox"][0]
            right = (x1 + next_x0) / 2.0

        width = right - left
        c.rect(left, y_rect, width, band_height, stroke=0, fill=1)

    # Volvemos a negro para el texto
    c.setFillColor(rl_colors.black)
    c.setStrokeColor(rl_colors.black)




    # ===== 1) Dibujar recuadros y líneas desde DRAWINGS =====
    for d in _DRAWINGS:
        rect = d.get("rect")
        if not rect:
            continue

        x0, y0, x1, y1 = rect
        width = x1 - x0
        height = y1 - y0
        y_rect = _PAGE_H - y1
        lw = d.get("width", 1) or 1
        c.setLineWidth(lw)
        c.rect(x0, y_rect, width, height, stroke=1, fill=0)

        
        
    # ===== 2) Dibujar textos (estáticos + dinámicos) =====
    # descripcion_span_indices = {49, 50, 51, 52, 53, 54, 55, 63, 64, 65, 66, 67, 68, 69, }

    # Campos que queremos alinear a la derecha dentro de su bbox
    right_aligned_fields = {
        "item_cantidad",
        "item_unidadMedida",
        "item_precio_unit",
        "item_porc_bonif",
        "item_subtotal",
        "item_iva21",
        "item_subtotalIva",
        "imp_total",
        "imp_iva",
    }

    for idx, s in enumerate(_SPANS):
        # No dibujar las líneas de descripción originales:
        if idx in descripcion_span_indices:
            continue

        x0, y0, x1, y1 = s["bbox"]
        y_rl = _y_rl(y1)
        fontname = s.get("font", "Helvetica")
        size = s.get("size", 9)
        texto_original = s.get("text", "")

        nombre_campo = dynamic_spans.get(idx)

        if nombre_campo:
            valor = valor_campo(nombre_campo)
            if valor in ("", None):
                continue
            valor = str(valor)

            # Primero seteamos la fuente con fallback
            _set_font(fontname, size)
            # Fuente efectiva (puede ser Helvetica si ArialMT no existe)
            eff_font = c._fontname

            # Alineamos a la derecha los campos numéricos
            if nombre_campo in right_aligned_fields:
                text_width = c.stringWidth(valor, eff_font, size)
                x = x1 - text_width
            else:
                x = x0

            c.drawString(x, y_rl, valor)

        else:
            # Texto estático del template
            _set_font(fontname, size)
            c.drawString(x0, y_rl, texto_original)



    
    # ===== 2bis) Descripción multilínea del ítem =====
    item = datos["items"][0]
    descripcion = item.get("descripcion", "")
    if descripcion:
        draw_multiline_from_span(
            c,
            marker_text="CARGO FIJO MAXIMO ASIGNADO DEL",  # texto EXACTO del PDF plantilla
            text=descripcion,
            font_name="Helvetica",
            font_size=8,
            leading=9
        )
        
    
        # ===== 2ter) Dibujar filas dinámicas de ítems =====
    def dibujar_items_dinamicos():
        items = datos.get("items", [])
        if not items:
            return

        # Tomamos como referencia la PRIMERA fila de ítems del template
        span_cant = _SPANS[56]   # "1,00" (Cantidad)
        span_unid = _SPANS[57]   # "m3" / "unidades"
        span_pu   = _SPANS[58]   # "79872,727200"
        span_bon  = _SPANS[59]   # "0,00"
        span_subt = _SPANS[60]   # "94061,16"
        span_iva  = _SPANS[61]   # "21%"
        span_subt_iva = _SPANS[62]  # "113814,00"

        # X para cada columna
        x_cant      = span_cant["bbox"][2]     # right align
        x_unid      = span_unid["bbox"][0]     # left align
        x_pu        = span_pu["bbox"][2]       # right align
        x_bon       = span_bon["bbox"][2]      # right align
        x_subt      = span_subt["bbox"][2]     # right align
        x_iva       = span_iva["bbox"][2]      # right align
        x_subt_iva  = span_subt_iva["bbox"][2] # right align

        # Y base de la primera fila
        y_base = _y_rl(span_cant["bbox"][3])

        # Altura de línea fija para las filas de ítems.
        # Con size=9, 11–13 pts suele verse bien.
        line_height = 12

        # Fuente de referencia para los ítems
        fontname = span_cant.get("font", "Helvetica")
        size = span_cant.get("size", 9)
        _set_font(fontname, size)
        eff_font = c._fontname

        def draw_right(x_right, y, text):
            if text is None:
                return
            text = str(text)
            tw = c.stringWidth(text, eff_font, size)
            c.drawString(x_right - tw, y, text)

        for idx_item, it in enumerate(items):
            y = y_base - idx_item * line_height

            # ===== Cantidad (right) =====
            cant = it.get("item_cantidad", 0)
            cant_txt = str(cant)
            draw_right(x_cant, y, cant_txt)

            # ===== Unidad de medida (left) =====
            unid_txt = str(it.get("item_unidadMedida", ""))
            c.drawString(x_unid, y, unid_txt)

            # ===== Precio Unitario (right) =====
            pu = it.get("item_precio_unit", 0)
            if isinstance(pu, str):
                try:
                    pu_val = float(pu.replace(".", "").replace(",", "."))
                except ValueError:
                    pu_val = 0.0
            else:
                pu_val = float(pu or 0)
            draw_right(x_pu, y, fmt_mon(pu_val))

            # ===== % Bonif (right) =====
            bon = it.get("item_porc_bonif", 0)
            if isinstance(bon, str):
                try:
                    bon_val = float(bon.replace(",", "."))
                except ValueError:
                    bon_val = 0.0
            else:
                bon_val = float(bon or 0)
            draw_right(x_bon, y, fmt_mon(bon_val))

            # ===== Subtotal (right) =====
            subt = it.get("item_subtotal", 0)
            if isinstance(subt, str):
                try:
                    subt_val = float(subt.replace(".", "").replace(",", "."))
                except ValueError:
                    subt_val = 0.0
            else:
                subt_val = float(subt or 0)
            draw_right(x_subt, y, fmt_mon(subt_val))

            # ===== IVA (right) =====
            iva_txt = str(it.get("item_iva21", "21 %"))
            draw_right(x_iva, y, iva_txt)

            # ===== Subtotal c/ IVA (right) =====
            subt_iva = it.get("item_subtotalIva", 0)
            if isinstance(subt_iva, str):
                try:
                    subt_iva_val = float(subt_iva.replace(".", "").replace(",", "."))
                except ValueError:
                    subt_iva_val = 0.0
            else:
                subt_iva_val = float(subt_iva or 0)
            draw_right(x_subt_iva, y, fmt_mon(subt_iva_val))

    # Llamamos a la función para dibujar los ítems
    dibujar_items_dinamicos()


    # ===== 3) QR AFIP (no viene del template, lo ubicamos abajo a la derecha) =====
    qr_url = url_qr_afip(datos["qr_payload"])
    qr_size = 80  # puntos
    qr_x = 25
    qr_y = 35
    draw_qr(c, qr_x, qr_y, qr_size, qr_url)


def generar_pdf_factura(drive_service, datos: dict, nombre_pdf: str, datos_factura:str):
    """
    Genera el PDF de la factura en local y luego lo sube a carpeta en Google Drive.
        - drive_service: Objeto de la API de Drive
        - datos: Dict con los datos de la factura
        - nombre_pdf: nombre base del archivo
        - return: dict con info del archivo en Drive
    """
    
    # 1) Ruta temporal local donde se va a generar el PDF
    ruta_pdf = Path(f'/tmp/{nombre_pdf}')
    
    # 2) Generar el PDF local usando reportlab
    c = canvas.Canvas(str(ruta_pdf), pagesize=A4)
    for etiqueta in ['ORIGINAL', 'DUPLICADO', 'TRIPLICADO']:
        dibujar_copia(c, datos, etiqueta)
        c.showPage()
    c.save()
    
    # 3) Preparar metadatos para subir a Drive
    descripcion = f'ID_PAGO: {datos_factura.get("idPago")}'
    print(f'[DESCRIPCIÓN] {descripcion}')
    
    file_metadata = {
        'name': f'{nombre_pdf}',
        'parents': [folder_id],
        'description': descripcion
    }
    
    media = MediaFileUpload(
        str(ruta_pdf),
        mimetype='application/pdf',
        resumable=False
    )
    
    # 4) Subir el archivo a Drive   
    archivo = drive_service.files().create(
        body=file_metadata,
        media_body=media,
        fields='id, name, webViewLink, description'
    ).execute()
    
    # Borrar archivo local
    ruta_pdf.unlink(missing_ok=True)
    
    logger.info(f'PDF generado y guardado con éxito en Google Drive.')
    


# ==================================================================
# ====== ARMAR PDF CON DATOS PROVENIENTES DE FACTURACIÓN ARCA ======
# ==================================================================

def armar_datos_pdf_A(datos_factura: dict, datos_emisor: dict):
    
    """
    Devuelve el diccionario final para el PDF factura.
    """
    
    try:
        # Obtenemos las fechas de "periodo_desde", "periodo_hasta" y "vto_pago"
        periodo_desde, periodo_hasta, vto_pago = calcular_periodos(datos_factura['fecha'])
        
        
        datos = {
            # Encabezado / Emisor
            'tipo_cmp_letra': letra_por_tipo_cbte(datos_factura['cbte_tipo']), 'codigo_cmp': datos_factura["cbte_tipo"],
            'emisor_razon':  datos_emisor['emisor_razon'],
            'emisor_dom_comercial': datos_emisor['emisor_dom_comercial'],
            'emisor_cuit': datos_emisor['emisor_cuit'],
            'emisor_iibb': datos_emisor['emisor_iibb'],
            'emisor_inicio_act': datos_emisor['emisor_inicio_act'],
            'emisor_cond_iva': datos_emisor['emisor_cond_iva'],
            'pto_vta': datos_factura['pto_vta'], 'nro_cmp': datos_factura["cbte_num"],
            'fecha_emision': formatear_fecha(datos_factura['cbte_fecha']),
            
            # Receptor 
            'receptor_cuit': datos_factura['doc_nro'],
            'receptor_razonSocial': datos_factura['titular'],
            'receptor_domicilioComercial': datos_factura['domicilio'],
            'receptor_cond_iva': datos_factura['condIva'],
            
            # Operación
            'condicion_venta': 'Otra',
            "periodo_desde": datos_factura['fecha_emisionArca'], 
            "periodo_hasta": periodo_hasta, 
            "vto_pago": vto_pago,       

            # Detalle
            'items': generar_items_factura(datos_factura),
            
            # Totales
            'imp_netoGravado': datos_factura['imp_neto'],
            'imp_iva': datos_factura["imp_iva"],
            'imp_subtotal': as_float(datos_factura["monto"]),     
            'imp_trib': 0.00,               
            'imp_total': as_float(datos_factura["monto"]),
            
            # Autorización
            'cae': datos_factura["cae"],
            'cae_vto': formatear_fecha(datos_factura["cae_vto"]),
            
            # Payload QR AFIP (¡ajustá con tus datos reales!)
            "qr_payload": {
                "ver": 1,                                   # ¿A QUÉ HACE REFERENCIA?
                "fecha": formatear_fecha_qr(datos_factura["cbte_fecha"]),
                "cuit": formatear_cuit_qr(datos_emisor["emisor_cuit"]),                        # ¿CUIT DE EMISOR O RECEPTOR?
                "ptoVta": datos_factura["pto_vta"],
                "tipoCmp": datos_factura["cbte_tipo"],        # 11 = Factura C
                "nroCmp": datos_factura["cbte_num"],
                "importe": as_float(datos_factura["monto"]),
                "moneda": "PES",
                "ctz": 1,
                "tipoDocRec": datos_factura["doc_tipo"],     # p.ej. 80=CUIT, 96=DNI (ajustá según tu caso)
                "nroDocRec": datos_factura["doc_nro"],  
                "tipoCodAut": "E",
                "codAut": datos_factura["cae"]
            }
            
        }
        
        # Definimos el nombre del PDF (Se utiliza "titular" + "cbte_fecha" para fácil distinción del archivo)
        nombre_pdf = f"{datos_factura['titular']}_{datos_factura['cbte_fecha']}.pdf"
        
        # Ruta del "template_json" el cual se utiliza cómo guía para ubicación de elementos en Factura B original
        template_json = Path('/home/facu/Proyecto Coop. San Pablo/deploy/Scripts/facturaB_template.json').resolve()
        
        drive_service = get_DriveService()
        generar_pdf_factura(drive_service, datos, nombre_pdf, datos_factura)
    
    except Exception as e:
        logger.exception('Error armando PDF Factura A')    
        
        notificate_error(
            subject="⚠️ Error armando PDF Factura A",
            body_html=f"""
            <h3>Error armando PDF Factura A</h3>
            <b>Error:</b> {str(e)}<br><br>
            <pre>{traceback.format_exc()}</pre>
            """
        )
        raise




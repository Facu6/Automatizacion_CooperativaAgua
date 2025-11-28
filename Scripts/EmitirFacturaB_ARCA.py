# -*- coding: utf-8 -*-
from __future__ import annotations
import json, base64
import logging
import os
import calendar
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



from Estructura_PDFfactura import generar_factura_desde_template




# =============================
# === CONFIGURACIÓN LOGGING ===
# =============================
LOGS_DIR = Path('Logs')
LOGS_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOGS_DIR / 'ConversionesPDF.log'

logger = logging.getLogger('CONVERSIONES_PDF_B')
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
datos_emisor = {
    # TESTEO
    "emisor_razon": "ANGIE NOELIA SIELI",
    "emisor_dom_comercial": "Salvador Civit 1300 - Las Heras, Mendoza",
    "emisor_cuit": "27-34771276-6",
    "emisor_iibb": "0755774",
    "emisor_inicio_act": "02/02/2017",
    "emisor_cond_iva": "IVA Responsable Inscripto"
    
    # FINALES
    # "emisor_razon": "COOPERATIVA SAN PABLO",
    # "emisor_dom_comercial": "Salvador Civit 1300 - Las Heras, Mendoza",
    # "emisor_cuit": "30-65921346-6",
    # "emisor_iibb": "0755774",
    # "emisor_inicio_act": "02/02/2017",
    # "emisor_cond_iva": "IVA Responsable Inscripto"
}



# ===============================================
# ======== FUNCIÓN CONEXIÓN GOOGLE DRIVE ========
# ===============================================
load_dotenv()


# Ruta base del proyecto (../ desde Scripts)
BASE_DIR = Path(__file__).resolve().parents[1]  
CLAVES_DIR = BASE_DIR / 'Claves'
OAUTH_CLIENT_PATH = CLAVES_DIR / 'credential_oauth_google.json'
token_path = BASE_DIR/ 'Claves' / 'token_drive.json'

# CREDENTIALS_JSON_B64 = os.getenv('GOOGLE_CREDENTIALS_JSON_BASE64')    # Para VPS
# CREDENTIALS_JSON = os.getenv('GOOGLE_CREDS')
GOOGLE_DRIVE_SCOPES = ['https://www.googleapis.com/auth/drive.file']
folder_id = '1UdiCA10ScwHfNXBCnl-IfSmfyShvcRLd'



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
    según facturaB_template.json, pero reemplazando los valores dinámicos
    (fechas, totales, CAE, etc.) por los de `datos`.
    """
    
    TEMPLATE_JSON_PATH = Path(__file__).with_name("facturaB_template.json")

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
        11: "periodo_desde",
        12: "periodo_hasta",
        13: "vto_pago",
        14: "fecha_emision",
        15: "emisor_cuit",
        16: "condicion_venta",
        22: "pto_vta",
        23: "nro_cmp",
        31: "emisor_cond_iva",
        32: "receptor_iva",
        33: "emisor_iibb",
        34: "emisor_inicio_act",
        52: "item_cantidad",
        53: "item_unidadMedida",
        54: "item_precio_unit",
        55: "item_subtotal",
        56: "item_porc_bonif",
        57: "item_imp_bonif",
        58: "imp_trib",
        59: "imp_subtotal",
        60: "imp_total",
        68: "cae_vto",
        69: "cae",
        74: "iva_contenido",
    }

    def valor_campo(nombre):
        """Devuelve el valor de cada campo dinámico a partir de `datos`."""
        if nombre == "etiqueta_copia":
            return etiqueta_copia

        if nombre == "fecha_emision":
            return datos["fecha_emision"]

        if nombre == "periodo_desde":
            return datos["periodo_desde"]

        if nombre == "periodo_hasta":
            return datos["periodo_hasta"]

        if nombre == "vto_pago":
            return datos["vto_pago"]

        if nombre == "emisor_cuit":
            return datos["emisor_cuit"]

        if nombre == "emisor_cond_iva":
            return datos.get("emisor_cond_iva", "")

        if nombre == "receptor_iva":
            return datos["receptor_iva"]

        if nombre == "emisor_iibb":
            return datos.get("emisor_iibb", "")

        if nombre == "emisor_inicio_act":
            return datos.get("emisor_inicio_act", "")

        if nombre == "pto_vta":
            return f"{int(datos['pto_vta']):05d}"

        if nombre == "nro_cmp":
            return f"{int(datos['nro_cmp']):08d}"

        if nombre == "item_cantidad":
            it = datos["items"][0]
            return f"{it['cantidad']:.2f}".replace(".", ",")
        
        if nombre == "item_unidadMedida":
            unidadMedida = "m3"
            return unidadMedida
            

        if nombre == "item_precio_unit":
            it = datos["items"][0]
            precio = it["precio_unit"]
            # Si ya viene como texto (por ejemplo "50.000,00"),
            # lo usamos directo para no re-formatearlo.
            if isinstance(precio, str):
                return precio

            # Si es número (float/Decimal/int), ahí sí aplicamos fmt_mon
            return fmt_mon(precio)

        if nombre == "item_subtotal":
            it = datos["items"][0]
            subtotal = it["subtotal"]


            if isinstance(subtotal, str):
                try:
                    subtotal = float(subtotal)
                except ValueError:
                    # Si por algún motivo viene mal, al menos no rompemos
                    subtotal = 0.0

            return fmt_mon(subtotal)


        if nombre == "item_porc_bonif":
            it = datos["items"][0]
            bonif = it.get("bonif", 0)


            if isinstance(bonif, str):
                try:
                    bonif = float(bonif)
                except ValueError:
                    bonif = 0.0

            return fmt_mon(bonif)

        if nombre == "item_imp_bonif":
            it = datos["items"][0]
            return fmt_mon(it.get("imp_bonif", 0))

        if nombre == "imp_trib":
            return fmt_mon(datos["imp_trib"])

        if nombre == "imp_subtotal":
            return fmt_mon(datos["imp_subtotal"])

        if nombre == "imp_total":
            return fmt_mon(datos["imp_total"])

        if nombre == "cae":
            return datos["cae"]

        if nombre == "cae_vto":
            return datos["cae_vto"]

        if nombre == "iva_contenido":
            return fmt_mon(datos.get("iva_contenido", 0))

        return ""  # default



       # ===== 1bis) Fondo gris por columna en el encabezado =====
    from reportlab.lib import colors

    # Índices de los spans de los textos: "Código", "Producto / Servicio", etc.
    header_indices = [37, 38, 39, 40, 41, 42, 43, 44]

    # Obtenemos los spans y los ordenamos de izquierda a derecha según x0
    header_spans = [(_SPANS[i], i) for i in header_indices]
    header_spans.sort(key=lambda t: t[0]["bbox"][0])

    # Ajustes verticales y horizontales
    padding_y = 4.5      # agranda el alto del gris (arriba/abajo)
    extra_left = 4     # cuánto se extiende el gris hacia la izquierda de la 1ª columna
    extra_right = 34    # cuánto se extiende hacia la derecha de la última columna

    # Calculamos la banda vertical común a todas las columnas del encabezado
    min_y0 = min(s["bbox"][1] for s, _ in header_spans)
    max_y1 = max(s["bbox"][3] for s, _ in header_spans)
    band_y0 = min_y0 - padding_y
    band_y1 = max_y1 + padding_y
    band_height = band_y1 - band_y0
    y_rect = _PAGE_H - band_y1  # coord Y en sistema ReportLab (desde arriba)

    # Pintamos cada columna con su rectángulo propio
    c.setFillColorRGB(0.9, 0.9, 0.9)  # gris clarito

    for pos, (span, idx) in enumerate(header_spans):
        x0, _, x1, _ = span["bbox"]

        # Borde izquierdo de la celda gris
        if pos == 0:
            # Primera columna: un poco antes del texto
            left = x0 - extra_left
        else:
            prev_span, _ = header_spans[pos - 1]
            prev_x1 = prev_span["bbox"][2]
            # Mitad de camino entre la columna anterior y ésta
            left = (prev_x1 + x0) / 2.0

        # Borde derecho de la celda gris
        if pos == len(header_spans) - 1:
            # Última columna: un poco después del texto
            right = x1 + extra_right
        else:
            next_span, _ = header_spans[pos + 1]
            next_x0 = next_span["bbox"][0]
            # Mitad de camino entre esta columna y la siguiente
            right = (x1 + next_x0) / 2.0

        width = right - left
        c.rect(left, y_rect, width, band_height, stroke=0, fill=1)

    # Volvemos colores a negro para texto y líneas
    c.setFillColor(colors.black)
    c.setStrokeColor(colors.black)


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
    descripcion_span_indices = {45, 46, 47, 48, 49, 50, 51}

    # Campos que queremos alinear a la derecha dentro de su bbox
    right_aligned_fields = {
        "item_cantidad",
        "item_unidadMedida",
        "item_precio_unit",
        "item_subtotal",
        "item_porc_bonif",
        "item_imp_bonif",
        "imp_trib",
        "imp_subtotal",
        "imp_total",
        "iva_contenido",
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
            marker_text="CARGO FIJO MAXIMO ASIGNADO",  # texto EXACTO del PDF plantilla
            text=descripcion,
            font_name="Helvetica",
            font_size=8,
            leading=9
        )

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
    
    
    
    
    # c = canvas.Canvas(str(ruta_pdf), pagesize=A4)
    # for etiqueta in ["ORIGINAL", "DUPLICADO", "TRIPLICADO"]:
    #     dibujar_copia(c, datos, etiqueta)
    #     c.showPage()
    # c.save()


# ==================================================================
# ====== ARMAR PDF CON DATOS PROVENIENTES DE FACTURACIÓN ARCA ======
# ==================================================================

def armar_datos_pdf_B(datos_factura: dict, datos_emisor: dict):
    
    """
    Devuelve el diccionario final para el PDF factura.
    """
    
    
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
        'receptor_nombre': datos_factura['titular'],
        'receptor_domicilio': datos_factura['domicilio'],
        'receptor_iva': datos_factura['condIva'],
        
        # Operación
        'condicion_venta': 'Otra',
        "periodo_desde": formatear_fecha(datos_factura['periodo_desde']),
        "periodo_hasta": formatear_fecha(datos_factura['periodo_hasta']),
        "vto_pago": formatear_fecha(datos_factura['vto_pago']),

        # Detalle
        'items': [
            {'descripcion': (
                "CARGO FIJO MAXIMO ASIGNADO\n"
                "DEL SERVICIO DEL AGUA POTABLE\n"
                f"USUARIO {datos_factura['titular']}\n"
                f"DOMICILIO {datos_factura['domicilio']}\n"
                f"PERIODO {datos_factura['mes']} {datos_factura['anio']}\n"
                f"PAGADO POR {datos_factura.get('entidad', 'NO ESPECIFICADO')}"
            ),
            'cantidad': datos_factura['detalle_unitario'][0]['cantidad_m3'],
            'precio_unit': datos_factura['detalle_unitario'][0]['costo_unitario'],  
            'unidadMedida': "m3",
            'bonif': 0.0,               # AJUSTAR
            'subtotal': as_float(datos_factura["monto"])}     
        ],
        
        # Totales
        'imp_subtotal': as_float(datos_factura["monto"]),     
        'imp_trib': 0.00,               
        'imp_total': as_float(datos_factura["monto"]),          
        'iva_contenido': datos_factura['imp_iva'],
        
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
    
    logger.info(f'[IVA CONTENIDO] {datos["iva_contenido"]}')
    
    # Definimos el nombre del PDF (Se utiliza "titular" + "cbte_fecha" para fácil distinción del archivo)
    nombre_pdf = f"{datos_factura['titular']}_{datos_factura['cbte_fecha']}.pdf"
    
    # Ruta del "template_json" el cual se utiliza cómo guía para ubicación de elementos en Factura A original
    # template_json = Path('/home/facu/Proyecto Coop. San Pablo/deploy/Scripts/facturaA_template.json').resolve()
    
    drive_service = get_DriveService()
    generar_pdf_factura(drive_service, datos, nombre_pdf, datos_factura)
    



# =======================
# ====== EJECUCIÓN ======
# =======================


# if __name__ == "__main__":
#     datos = {
#         # Encabezado / emisor
#         "tipo_cmp_letra": "C", "codigo_cmp": 11,
#         "emisor_razon": "COOPERATIVA SAN PABLO",
#         "emisor_dom_comercial": "Salvador Civit 1300 - Las Heras, Mendoza",
#         "emisor_cuit": "30-65921346-6",
#         "emisor_iibb": "0755774",
#         "emisor_inicio_act": "02/02/2017",
#         "pto_vta": 1, "nro_cmp": 194,
#         "fecha_emision": "09/09/2025",

#         # Receptor
#         "receptor_nombre": "SIELI ANGIE NOELIA",
#         "receptor_domicilio": "Bº Oha Mzna A Casa 3 - Luzuriaga, Mendoza",
#         "receptor_iva": "Responsable Monotributo",

#         # Operación
#         "condicion_venta": "Otros medios de pago electrónico",
#         "periodo_desde": "09/09/2025",
#         "periodo_hasta": "09/09/2025",
#         "vto_pago": "09/09/2025",

#         # Detalle
#         "items": [
#             {"descripcion": "A cuenta honorarios profesionales",
#              "cantidad": 1.00, "precio_unit": 490000.00, "bonif": 0.0, "subtotal": 490000.00}
#         ],

#         # Totales (para C no hay IVA discriminado; si usás A/B, sumá IVA/tributos aparte)
#         "imp_subtotal": 490000.00,
#         "imp_trib": 0.00,
#         "imp_total": 490000.00,

#         # Autorización
#         "cae": "75386277453619",
#         "cae_vto": "20251003",

#         # Payload QR AFIP (¡ajustá con tus datos reales!)
#         "qr_payload": {
#             "ver": 1,
#             "fecha": "20251003",
#             "cuit": 27347712766,
#             "ptoVta": 1,
#             "tipoCmp": 11,        # 11 = Factura C
#             "nroCmp": 194,
#             "importe": 490000.00,
#             "moneda": "PES",
#             "ctz": 1,
#             "tipoDocRec": 96,     # p.ej. 80=CUIT, 96=DNI (ajustá según tu caso)
#             "nroDocRec": 30659213,  # ajustar
#             "tipoCodAut": "E",
#             "codAut": 75386277453619
#         }
#     }

#     salida = Path("/home/facu/Proyecto Coop. San Pablo/deploy/ARCAFactura.pdf").resolve()
#     generar_pdf_factura(salida, datos)
#     print("OK ->", salida)

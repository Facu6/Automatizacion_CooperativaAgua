from google.oauth2 import service_account
from google.auth.transport.requests import AuthorizedSession
from dotenv import load_dotenv                                      
from pathlib import Path
from urllib.parse import urlencode
from datetime import datetime
import gspread, pathlib, os, sys, time, unicodedata, logging


# =============================
# === CONFIGURACIÓN LOGGING ===
# =============================
LOGS_DIR = Path('Logs')
LOGS_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOGS_DIR / 'ConversionesPDF.log'

logger = logging.getLogger('CONVERSIONES_PDF')
logger.setLevel(logging.INFO)

# Evita duplicar handlers si se importa varias veces
if not logger.handlers:
    fh = logging.FileHandler(LOG_FILE, encoding='utf-8')
    ch = logging.StreamHandler() # Consola
    fmt = logging.Formatter('%(asctime)s | %(levelname)s | %(message)s')
    fh.setFormatter(fmt)
    ch.setFormatter(fmt)
    logger.addHandler(fh)
    logger.addHandler(ch)

# ===================================
# === CONFIGURACIÓN GOOGLE SHEETS ===
# ===================================
load_dotenv()
SPREADSHEETS_ID = '1ZA-i07dpe_6RpASUM1ZpsBkh7e84eNBccrMxMnMCXZw'
SHEET_NAME = 'Comprobante Enviar Usuario'
PDF_SALIDA = 'ComprobanteUsuario.pdf'
CREDENTIALS_JSON = os.getenv('GOOGLE_CREDS')



# Scopes mínimos: Leer Sheets y Drive
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/drive.readonly",]



# === FUNCIONES PRINCIPALES ===
def convertidor_sheets_pdf():

    # Credenciales
    cred_path = Path(CREDENTIALS_JSON)
    if not cred_path.exists():
        raise FileNotFoundError(f"No existe el JSON de credenciales: {cred_path}")

    creds = service_account.Credentials.from_service_account_file(str(cred_path), scopes=SCOPES)
    session = AuthorizedSession(creds)

    # Obtener gid de la hoja por nombre
    gc = gspread.authorize(creds)
    sh = gc.open_by_key(SPREADSHEETS_ID)
    ws = sh.worksheet(SHEET_NAME)
    gid = ws.id  # int o str, da igual


    # === Lectiura y transformación de datos de Sheets para renombrar archivo .pdf ===
    nombre_norm = ws.acell('C10').value
    fecha_norm = ws.acell('C15').value

    # Parseo de "fecha"
    fecha_norm1 = datetime.strptime(fecha_norm.strip(), '%d/%m/%Y')

    # Construcción "nombre"
    nombre = normalizar_nombresArchivos(nombre_norm)
    fecha = fecha_norm1.strftime('%d-%m-%Y')
    #fecha = normalizar_nombresArchivos(fecha_norm1.replace('/', '-'))

    pdf_name = f'{nombre}_{fecha}.pdf'


    # Construir URL de exportación con urlencode (evita typos y problemas de escape)
    base = f"https://docs.google.com/spreadsheets/d/{SPREADSHEETS_ID}/export"
    params = {
        "format": "pdf",
        "gid": str(gid),
        "portrait": "true",        # vertical
        "size": "A4",
        "fitw": "true",            # ajustar al ancho
        "scale": "3",              # 1=100%
        # Márgenes en pulgadas
        "top_margin": f"{cm(1.9)}",
        "bottom_margin": f"{cm(1.9)}",
        "left_margin": f"{cm(1.6)}",
        "right_margin": f"{cm(0.6)}",
        # Celdas seleccionadas A1:E76
        'r1': '0', 'c1': '0',
        'r2': '76', 'c2': '5',
        # Limpieza visual
        "sheetnames": "false",
        "printtitle": "false",
        "pagenumbers": "false",
        "gridlines": "false",
        "fzr": "true"              # repetir filas congeladas
    }
    export_url = f"{base}?{urlencode(params)}"

    # Reintentos básicos por si Google devuelve 5xx transitorio
    for attempt in range(3):
        r = session.get(export_url, timeout=60)
        if r.status_code < 500:
            break
        time.sleep(1.5 * (attempt + 1))  # backoff simple

    r.raise_for_status()

    out = Path(pdf_name).resolve()
    out.write_bytes(r.content)
    print(f"✅ PDF generado en: {out}")



# === FUNCIONES UTILIDADES ===

# Convertir a pulgadas para ubicación PDF
def cm(a):  # cm -> inches
    return round(a / 2.54, 2)


# Normalizar nombres archivos p/ Windows
def normalizar_nombresArchivos(dato):
    """
    Quita acentos, reemplaza espacios por nada y elimina caracteres no válidos para nombrar archivos en Windows
    """
    dato = unicodedata.normalize('NFKD', dato).encode('ascii', 'ignore').decode('ascii')
    dato = dato.replace(' ', '') # Ej: Juan Gomez -> JuanGomez

    # Eliminación caracteres no válidos en Windows
    no_valido = r'/\:*?"<>|'
    dato_final = ''.join(ch for ch in dato if ch not in no_valido)
    return dato_final




if __name__ == "__main__":
    convertidor_sheets_pdf()



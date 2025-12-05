"""
Script el cual se encarga de leer los archivos PDFs cargados en la carpeta "Comprobante Enviar Usuario PDFs" a fin de extraer los datos "Cantidad" y "Precio Unitario".
Dichos datos serán pasados al script "main_testeo.py" para la emisión de la factura correspondiente en ARCA. 
"""

import io
import unicodedata
import re
import os 
import logging
import json
import sys
from googleapiclient.http import MediaIoBaseDownload
from google.oauth2 import service_account
from googleapiclient.discovery import build
from PyPDF2 import PdfReader
from dotenv import load_dotenv  
from pathlib import Path



sys.path.append('/opt/project/app')
from notificacionError import notificate_error                    # Función para notificar alerta de error a gmail "automatizar.clientes@gmail.com"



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
    fmt = logging.Formatter('%(asctime)s | %(levelname)s | '
        '%(filename)s:%(lineno)d | %(funcName)s | '
        '%(message)s')
    fh.setFormatter(fmt)
    ch.setFormatter(fmt)  
    logger.addHandler(fh)
    logger.addHandler(ch)
    
 
 
# ===========================
# === CONFIGURACIÓN REGEX ===
# ===========================   
patrones_consumo = {
    "lineas_consumo_importe": (
        r"(Cargo (?:Fijo de servicio maximo Asignado x m³|x consumo[^\n]*?))"         # 1: Detalle
        r"\s+(\d+)"                                                                   # 2: Cantidad m3
        r"\s*\(\s*(?:([\d\.,]+)|-+)\s*\)"                                             # 3: Precio Unitario
        r"\s*\(\s*([\d\.,]+)\s*\)"),                                                  # 4: Importe total unitario
    "lineas_total_iva": (
        r"TOTAL\s+A\s+PAGAR\s+DE\s+LA\s+PRESENTE\s+LIQUIDACION\s*\(?\s*([\d\.,]+)"    # 5: Importe total IVA incluido
    )
}


# ===============================================
# ======== FUNCIÓN CONEXIÓN GOOGLE DRIVE ========
# ===============================================
load_dotenv()

#CREDENTIALS_JSON_B64 = os.getenv('GOOGLE_CREDENTIALS_JSON_BASE64')    # Para VPS
GOOGLE_CREDS = os.getenv('GOOGLE_CREDS')
GOOGLE_DRIVE_SCOPES = ['https://www.googleapis.com/auth/drive.readonly']
folder_id = os.getenv('FOLDER_ID_COMPR_ENVIAR_USUARIO')



def get_DriveService(credentials_json=GOOGLE_CREDS, scopes=GOOGLE_DRIVE_SCOPES):

  """
  Crea y retorna un cliente autenticado de Google Drive usando una Cuenta de Servicio.
  Requiere:
    - CREDENTIALS_JSON: Json de la cuenta de servicio
    - GOOGLE_DRIVE_SCOPES: Lista de permisos 
  """
  
  try:
    
    # Chequeamos que "CREDENTIALS_JSON" sea válida
    if not credentials_json:
      msg = 'Error: La variable "CREDENTIALS_JSON" está vacía.'
      logger.error(msg)
      raise ValueError(msg)

    # Cargar credenciales desde la cuenta de servicio
    creds = service_account.Credentials.from_service_account_file(credentials_json, scopes=scopes)

    # Construir cliente de Drive 
    service = build ('drive', 'v3', credentials=creds)
    
    logger.info('Servicio de Google Drive creado correctamente.')
    return service
  
  except Exception as e:
    logger.exception(f'Error al crear el servicio de Google Drive: {e}')
    raise



# ======================================
# ======== FUNCIONES UTILIDADES ========
# ======================================

def normalizar_nombre_archivo(nombre: str) -> str:
    """
    Normaliza el nombre eliminando acentos, espacios y caracteres no válidos
    para que coincida con el formato que usás en los PDFs:
    Ejemplo:
        "Altavilla Hugo" -> "AltavillaHugo"
    """
    # Eliminar acentos
    nombre_norm = unicodedata.normalize('NFKD', nombre).encode('ascii', 'ignore').decode('ascii')
    # Quitar espacios
    nombre_norm = nombre_norm.replace(' ', '')
    # Quitar caracteres no válidos para nombres de archivo
    no_validos = r'/\:*?"<>|'
    nombre_final = ''.join(ch for ch in nombre_norm if ch not in no_validos)
    return nombre_final


def to_float(valor: str):
  
  return float(valor.replace(',', ''))



def normalizar_importe_pdf(valor: str) -> str:
    v = str(valor).strip().replace(" ", "")

    # Caso raro: solo punto y demasiados "decimales": 855.53348
    if "." in v and "," not in v:
        left, right = v.split(".", 1)
        if right.isdigit() and len(right) > 2:
            digits = left + right       # '85553348'
            return digits[:-2] + "." + digits[-2:]  # '855533.48'

    if "." in v and v.endswith(".0"):
        left = v.split(".")[0]
        if left.isdigit() and len(left) == 5:
            return left[:-2] + "." + left[-2:]

    # Solo coma, sin punto: "485,68" -> "485.68"
    if "," in v and "." not in v:
        return v.replace(",", ".")

    # Coma y punto: decidir si es formato LATAM (14.600,00) o US (14,600.00)
    if "," in v and "." in v:
        # si la coma aparece DESPUÉS del punto -> formato LATAM "14.600,00"
        if v.rfind(",") > v.rfind("."):
            # 14.600,00 -> 14600,00 -> 14600.00
            return v.replace(".", "").replace(",", ".")
        else:
            # formato tipo US "14,600.00" -> 14600.00
            return v.replace(",", "")

    # Caso normal: devolver tal cual
    return v



# =======================================
# ======== FUNCIONES PRINCIPALES ========
# =======================================

def buscar_pdf_por_nombre(service, folder_id: str, nombre: str):
  
  """
  Busca en una carpeta de Drive un PDF cuyo nombre comience con el nombre
  normalizado seguido de guion bajo, independientemente de la fecha.

  Ej:
    nombre = "Altavilla Hugo"
    Busca archivos como: "AltavillaHugo_17-10-2025.pdf"

  Retorna:
    dict con {"id": file_id, "name": file_name} o None si no lo encuentra.
  """

  try: 
    
    logger.info(f'=== Buscando PDF en Drive por nombre ===')
    # Normaliza nombre para que coincida con el formato del archivo
    nombre_norm = normalizar_nombre_archivo(nombre)

    # Query para Drive: Busca PDFs que contengan ese nombre base
    query = (
      f"'{folder_id}' in parents and "        # Filtra por carpeta
      f"mimeType = 'application/pdf' and "    # Solo PDFs
      f"trashed = false and "                 # Evita archivos en papelera
      f"name contains '{nombre_norm}_'"       # Contiene el nombre base + "_"
    )
    
    # Ejecuta la búsqueda en Drive
    resp = service.files().list(
      q=query,
      spaces='drive',
      fields='files(id, name)'                # Solo necesitamos "ID" y "Nombre"
    ).execute()
    
    # Obtiene lista de candidatos
    archivos = resp.get('files', [])
    if not archivos:
      return None
    
    # Filtramos aquellos que comiencen con "Nombre_"
    candidatos = [
      f for f in archivos 
      if f['name'].startswith(f'{nombre_norm}')  # Coincide con el prefijo exacto
      and f['name'].lower().endswith('.pdf')      # Asegura que sea PDF
    ]
    
    # Si no quedo ninguno devolvemos None
    if not candidatos:
      logger.info(f'No existen candidatos para "{nombre}"')
    
    
    # Retornamos el primer match
    return candidatos[0]

  except Exception as e:
    logger.exception(f'Error al buscar PDF por nombre: {e}')
    raise


def descargar_pdf_bytes(service, file_id:str):
  
  """
  Descarga un PDF desde Drive y devuelve su contenido en bytes.
  """
  
  try:
    
    logger.info(f'=== Descargando PDF Bytes ===')
    
    # Solicita el contenido binario del archivo (PDF)
    request = service.files().get_media(fileId=file_id)
    
    # Crea un buffer en memoria para guardar los bytes
    buffer = io.BytesIO()
    
    # Objeto que maneja la descarga por chunks
    downloader = MediaIoBaseDownload(buffer, request)
    
    done = False 
    
    # Descarga fragmentos hasta completarse
    while not done:
      status, done = downloader.next_chunk()
    
    # Vuelve el puntero al inicio del archivo
    buffer.seek(0)
    
    # Devuelve los bytes del PDF
    return buffer.getvalue()

  except Exception as e:
    logger.exception(f'Error al descargar PDF Bytes: {e}')
    raise


def extraerTexto_pdfDesdeBytes(pdf_bytes: bytes):
  
  """
  Recibe bytes de un PDF y devuelve el texto extraído.
  Sirve tanto para luego hacer búsquedas simples como regex.
  """  
  
  try:
    logger.info(f'=== Extrayendo texto PDF desde Bytes ===')
    
    # Carga los bytes del PDF como archivo en memoria
    reader = PdfReader(io.BytesIO(pdf_bytes))  
    
    texto = ''
    
    # Recorre cada página del PDF 
    for page in reader.pages:
      texto += page.extract_text() or ''      # Extrae el texto de la página (puede ser None, por eso el "or ''" )
      
    
    # Retorna el texto completo del PDF
    return texto

  except Exception as e:
    logger.exception(f'Error al extraer texto del PDF desde Bytes: {e}')
    raise


def extraerDatos_porRegex(texto: str, patrones):
  
  """
  Extrae datos del texto según un diccionario de patrones regex.
  Ej:

    patrones = {
      'cuit': r'\d{2}-\d{8}-\d',
      'total': r'Total\s*\$?\s*([\d.,]+)'
    }
  """
  
  try:
    logger.info(f'=== Extrayendo datos por regex ===')
    
    resultados = {}
    
    # Recorre cada campo y su patrón regex
    for campo, patron in patrones.items():
      m = re.search(patron, texto, flags=re.IGNORACASE)     # Busca la coincidencia en el texto del PDF
      
      # Si encuentra
      if m:
        resultado[campo] = m.group(1) if m.lastindex else m.group(0)      # Si tiene grupos capturados, usamos el primero
      
      else:
        resultados[campo] = None        # Si no encuentra nada, guardamos None
        
      
      # Retorna los campos encontrados
      return resultados
  
  except Exception as e:
    logger.exception(f'Error al extraer datos por regex: {e}')
    raise
    

def extraer_consumosValidos(texto_pdf: str, patrones: dict):
  
  """
  Recorre el texto del PDF, busca las filas de 'Cargo x consumo ...' y devuelve una lista de dicts con:
    - detalle (texto completo de la fila)
    - cantidad_m3
    - costo_unitario
    - importe
  SOLO para las filas donde "Importe" tiene un valor numérico (no "-").
  """
  
  try:
    logger.info(f'=== Extrayendo sólo consumos validos ===')
    
    # Usamos los patrones armados
    patron_consumoUnitario = patrones['lineas_consumo_importe']
    patron_totalIva = patrones['lineas_total_iva']
    
    resultados = []
    

    # 1) == LINEAS DE CONSUMO ==
    # finditer recorre todas las coincidencias del patrón en el texto
    for match in re.finditer(patron_consumoUnitario, texto_pdf):
      
      logger.info(f'=== Extrayendo sólo consumos validos 1 ===')
      
      # Nos aseguramos que todos los datos estén cargados
      if match.group(1).strip() is None or match.group(2).strip() is None or match.group(3).strip() is None or match.group(4).strip() is None:
        logger.exception(f'Algunos de los datos correspondientes a "Cantidad", "Precio Unitario", "Total IVA incluido" en el PDF son "None"')
        raise
      
      detalle = match.group(1).strip() 
      cantidad_str = match.group(2).strip()
      costo_str = match.group(3).strip()
      importe_str = match.group(4).strip()
    
      # Valores numéricos en formato string se convierten a int/float
      cantidad_m3 = int(cantidad_str)
      costo_unitario =  to_float(normalizar_importe_pdf(costo_str))
      importe = to_float(normalizar_importe_pdf(importe_str))
         
         
      # Se crea el return con los valores obtenidos
      resultados.append({
        'detalle': detalle,
        'cantidad_m3': cantidad_m3,
        'costo_unitario': costo_unitario,
        'importe': importe
      })
      
    
    # 2) == TOTAL IVA INCLUIDO ==
    match_total = re.search(patron_totalIva, texto_pdf)
    total_ivaIncluido_str = match_total.group(1).strip()
    logger.info(f"DEBUG → 'total_ivaIncluido_str' = {total_ivaIncluido_str}")
    
    total_ivaIncluido_str2 = normalizar_importe_pdf(total_ivaIncluido_str)
    logger.info(f"DEBUG → 'total_ivaIncluido_str2' = {total_ivaIncluido_str2}")
    
    total_ivaIncluido = to_float(total_ivaIncluido_str2)
    logger.info(f"DEBUG → 'total_ivaIncluido' = {total_ivaIncluido}")
    
      
    return {
      'detalle_unitario': resultados,
      'total_ivaIncluido': total_ivaIncluido
    }
  
  except Exception as e:
    logger.exception(f'Error al extraer consumos validos: {e}')
    raise
    
    
  

# === FUNCIÓN DE LLAMADO COMPLETA ===
def obtenerDatosFactura_Drive(nombre: str, service=None, folder_id: str = folder_id, patrones: dict = patrones_consumo):
  
  """
  Ejecuta el flujo completo:
  1) Busca el PDF correspondiente al nombre dado
  2) Lo descarga desde Drive
  3) Extrae el texto del PDF
  4) Aplica regex para obtener valores específicos
  """
  
  try:
    
    logger.info(f'=== Iniciando extracción de datos de comprobante desde Drive para obtener "Cantidad" y "Precio Unitario" para {nombre} ===')
    
    # 1) Creamos el Service de Drive
    if service is None:
      service = get_DriveService()
    
    # 2) Buscar PDF en Drive
    archivo = buscar_pdf_por_nombre(service, folder_id, nombre)
    
    # Si no se encontró archivo para ese nombre
    if not archivo:
      return {
        'encontrado': False, 
        'file_id': None,
        'file_name': None,
        'datos': None,
        'texto_crudo': None
      }
      
    # 3) Descargar PDF desde Drive en memoria
    pdf_bytes = descargar_pdf_bytes(service, archivo['id'])
    
    # 4) Extraer el texto del PDF
    texto = extraerTexto_pdfDesdeBytes(pdf_bytes)
    
    # 5) Extraer datos usando regex
    datos = extraer_consumosValidos(texto, patrones_consumo)
    
    # Estructura final con toda la información retornada
    resultado = {
      'encontrado': True,
      'file_id': archivo['id'],
      'file_name': archivo['name'],
      **datos,
      #'texto_crudo': texto
    }
    logger.info(f'Datos extraídos correctamente para "{nombre}"\n: {json.dumps(resultado, indent=2, ensure_ascii=False)}')
    
    return resultado
  
  except Exception as e:
    logger.exception(f'Error en "obtenerDatosFactura_Drive" para "{nombre}": {e}')
    
    notificate_error(
      subject="⚠️ Error crítico leyendo PDF de Drive",
      body_html=f"""
      <h3>Error leyendo PDF desde Drive</h3>
      <b>Error:</b> {str(e)}<br><br>
      <pre>{traceback.format_exc()}</pre>
      """
    )
    
    raise
    






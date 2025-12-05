import os 
import time
import json
import logging
import threading
import base64
import sys
import locale
import re
import traceback
from datetime import datetime, timezone
from typing import Dict, Any, List, Tuple

from dotenv import load_dotenv
load_dotenv()

from google.oauth2 import service_account
from googleapiclient.discovery import build

sys.path.append('/opt/project/Scripts')
#sys.path.append('/home/facu/Proyecto Coop. San Pablo/deploy/Scripts')
from script_arcaCopia2 import process_pago                        # Función para utilizar WebServices de ARCA
from EmitirFacturaA_ARCA import armar_datos_pdf_A, datos_emisor   # Función para confeccionar PDF Factura A
from EmitirFacturaB_ARCA import armar_datos_pdf_B, datos_emisor   # Función para confeccionar PDF Factura B
from Leer_PDFDrive import obtenerDatosFactura_Drive               # Función para obtener "Cantidad" y "Precio Unitario" desde "Comprobante Enviar Usuario" (Drive)
from notificacionError import notificate_error                    # Función para notificar alerta de error a gmail "automatizar.clientes@gmail.com"



# =======================
# ======= CONFIG ========
# =======================
SPREADSHEET_ID = os.getenv('SPREADSHEETS_ID_REG_PAGOS_COMPR')
SHEET_NAME_REG_PAG = os.getenv('SHEET_REG_PAG_COMPR')
SHEET_NAME_BASE_US = os.getenv('SHEET_BASE_DATOS_US')

# Encabezados (fila 1: Detectados por nombre)
COL_PAGOS_ID = 'ID PAGO' # A
COL_PAGOS_FECHA = 'FECHA' # B
COL_PAGOS_CEL = 'CELULAR' # H
COL_PAGOS_MONTO = 'MONTO' # E
COL_PAGOS_ENTIDAD = 'ENTIDAD' # C

COL_USUARIOS_TEL = 'TELÉFONO' # K
COL_USUARIOS_TIT = 'TITULAR' # B
COL_USUARIOS_DOM = 'DOMICILIO' # I
COL_USUARIOS_CUIT_DNI = 'CUIT/CUIL/DNI' # C
COL_USUARIOS_DOC_TIPO = 'DOC. TIPO' # D
COL_USUARIOS_COND_IVA = 'CONDICIÓN IVA' # M
COL_USUARIOS_COND_IVA_ID = 'CONDICIÓN IVA ID' # N
COL_USUARIOS_COMPROBANTE = 'TIPO COMPROBANTE' # O
COL_USUARIOS_PUNTO_VENTA = 'PUNTO VENTA' # P

# Debounce (ms)
QUIET_PERIOD_MS = 30000

# Estado persistente (para encolar)
STATE_PATH = './pagos_state.json'
STATE_KEYS = {
    'LAST_ROW': 'lastProcessRow_RegPagos_PAGOS',
    'LAST_EDIT_TS': 'lastEditTs_PAGOS'
}

# Polling (cada cuánto miramos la planilla para simular onChange)
POLL_INTERVAL_SECONDS = 5

# Google Credentials
raw_json = os.getenv('GOOGLE_CREDS')
path_json = os.getenv('GOOGLE_APPLICATION_CREDENTIALS')
b64 = os.getenv('GOOGLE_CREDENTIALS_JSON_BASE64')
SCOPES = ['https://www.googleapis.com/auth/spreadsheets.readonly']


_STOP = threading.Event()


# Diccionario de meses para mapear nombre del mismo
meses = {
    1: "ENERO", 2: "FEBRERO", 3: "MARZO", 4: "ABRIL",
    5: "MAYO", 6: "JUNIO", 7: "JULIO", 8: "AGOSTO",
    9: "SEPTIEMBRE", 10: "OCTUBRE", 11: "NOVIEMBRE", 12: "DICIEMBRE"
}

# =======================
# ======= LOGGING =======
# =======================
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s | %(levelname)s | %(message)s',
)


# =================================
# ======= HELPERS DE ESTADO =======
# =================================
def load_state():
    
    if not os.path.exists(STATE_PATH):
        return {}
    try:
        with open(STATE_PATH, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}
    
def save_state(state):
    
    path = os.path.abspath(STATE_PATH)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)  # crea carpeta si no existe
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(tmp, path)

def reset_pointer():
    state = load_state()
    state.pop(STATE_KEYS['LAST_ROW'], None)
    save_state(state)
    logging.info('[PAGOS] Puntero reseteado.')


# ====================================
# ======= GOOGLE SHEETS CLIENT =======
# ====================================
def sheets_service():

    if b64:
        info = json.loads(base64.b64decode(b64).decode('utf-8'))
        creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
    
    elif raw_json:
        creds = service_account.Credentials.from_service_account_info(json.loads(raw_json), scopes=SCOPES)
    
    elif path_json and os.path.exists(path_json):
        creds = service_account.Credentials.from_service_account_file(path_json, scopes=SCOPES)
    
    else:
        raise RuntimeError("Configura GOOGLE_CREDENTIALS_JSON_BASE64 o GOOGLE_CREDENTIALS_JSON/GOOGLE_CREDS (JSON) o GOOGLE_APPLICATION_CREDENTIALS (ruta).")

    return build('sheets', 'v4', credentials=creds, cache_discovery=False)

def get_values(svc, sheet_name:str):
    
    res = svc.spreadsheets().values().get(
        spreadsheetId = SPREADSHEET_ID,
        range = f'{sheet_name}'
    ).execute()
    return res.get('values', [])


# ===============================
# ======= NORMALIZACIONES =======
# ===============================
def normalize_phone(raw):
    
    s = ''.join(ch for ch in str(raw) if ch.isdigit())
    if not s:
        return ''
    if s.startswith('00'):
        s = s[2:]
    return s


def to_float(valor):
    """
    Convierte montos en cualquier formato:
    - "$14,600.00"
    - "14.600,00"
    - "14,600.00"
    - "14.600"
    - "14,600"
    - "14600"
    - "14.6"
    - "14,6"
    
    Todo se convierte correctamente al valor float real.
    """
    s = str(valor).strip()
    s = s.replace("$", "").replace(" ", "")
    
    # Caso 1: Formato argentino con miles y decimales: 14.600,00
    if re.fullmatch(r"\d{1,3}(\.\d{3})+,\d{2}", s):
        s = s.replace(".", "").replace(",", ".")
        return float(s)
    
    # Caso 2: Formato inglés con miles y decimales: 14,600.00
    if re.fullmatch(r"\d{1,3}(,\d{3})+\.\d{2}", s):
        s = s.replace(",", "")
        return float(s)
    
    # Caso 3: Solo miles argentino: 14.600
    if re.fullmatch(r"\d{1,3}(\.\d{3})+", s):
        s = s.replace(".", "")
        return float(s)

    # Caso 4: Solo miles inglés: 14,600
    if re.fullmatch(r"\d{1,3}(,\d{3})+", s):
        s = s.replace(",", "")
        return float(s)
    
    # Caso 5: Decimales con coma: 14,6 o 14,60
    if re.fullmatch(r"\d+,\d+", s):
        s = s.replace(",", ".")
        return float(s)
    
    # Caso 6: Decimales con punto: 14.6 o 14.60
    if re.fullmatch(r"\d+\.\d+", s):
        return float(s)
    
    # Caso 7: Número entero limpio
    if s.isdigit():
        return float(s)
    
    # Fallback final (seguro)
    s = s.replace(".", "").replace(",", ".")
    return float(s)

    
# ====================================
# ======= MAPEO DE ENCABEZADOS =======
# ====================================
def header_index_map(rows):
    
    if not rows:
        return {}
    header = rows[0]
    mapping = {}
    for i, cell in enumerate(header):
        key = str(cell or '').strip()
        if key:
            mapping[key] = i
    return mapping


# =================================================
# ======= BUILD ÍNDICE DE USUARIOS POR TEL. =======
# =================================================
def build_user_phone_index(users_rows, idx_tel, idx_tit, idx_dom, idx_cuit_dni_users, idx_docTipo_users, idx_condIva_users, idx_condIvaId_users, idx_comprobante_users, idx_puntoVenta_users):
    
    index: Dict[str, Dict[str, str]] = {}
    for row in users_rows[1:]:
        tel = normalize_phone(row[idx_tel] if idx_tel < len(row) else '')
        if not tel:
            continue
        
        titular = str(row[idx_tit] if idx_tit < len(row) else '').strip()
        domicilio = str(row[idx_dom] if idx_dom < len(row) else '').strip()
        doc_nro = str(row[idx_cuit_dni_users] if idx_cuit_dni_users < len(row) else '').strip()
        doc_tipo = str(row[idx_docTipo_users] if idx_docTipo_users < len(row) else '').strip()
        condIva = str(row[idx_condIva_users] if idx_condIva_users < len(row) else '').strip()
        condIvaId = str(row[idx_condIvaId_users] if idx_condIvaId_users < len(row) else '').strip()
        comprobante = str(row[idx_comprobante_users] if idx_comprobante_users < len(row) else '').strip()
        pto_vta = str(row[idx_puntoVenta_users] if idx_puntoVenta_users < len(row) else '').strip()
        
        index[tel] = {'titular': titular, 'domicilio': domicilio, 'doc_nro': doc_nro, 'doc_tipo': doc_tipo, 'condIva': condIva, 'condIvaId': condIvaId, 'comprobante': comprobante, 'pto_vta': pto_vta}
    return index


# =================================
# ======= DEBOUNCE Y RUNNER =======
# =================================
def mark_change_detected():
    
    state = load_state()
    state[STATE_KEYS['LAST_EDIT_TS']] = int(time.time() * 1000)
    save_state(state)
    
def should_run_now():
    
    state = load_state()
    last_edit = int(state.get(STATE_KEYS['LAST_EDIT_TS'], 0))
    if last_edit == 0:
        return False
    now_ms = int(time.time() * 1000)
    return (now_ms - last_edit) >= QUIET_PERIOD_MS


# =====================================
# ======= PROCESAR FILAS NUEVAS =======
# =====================================
def process_new_rows():
    
    
    svc = sheets_service()
    
    pagos_rows = get_values(svc, SHEET_NAME_REG_PAG)
    user_rows = get_values(svc, SHEET_NAME_BASE_US)
    
    if not pagos_rows:
        logging.info(f'Hoja no encontrada o vacía: {SHEET_NAME_REG_PAG}')
        return

    if not user_rows:
        logging.info(f'Hoja no encontrada o vacía: {SHEET_NAME_BASE_US}')
        return
    
    pagos_map = header_index_map(pagos_rows)
    users_map = header_index_map(user_rows)

    
    # Validación de encabezados
    for needed, sheet_map, sheet_name in [
        (COL_PAGOS_ID, pagos_map, SHEET_NAME_REG_PAG),
        (COL_PAGOS_FECHA, pagos_map, SHEET_NAME_REG_PAG),
        (COL_PAGOS_CEL, pagos_map, SHEET_NAME_REG_PAG),
        (COL_PAGOS_MONTO, pagos_map, SHEET_NAME_REG_PAG),
        (COL_PAGOS_ENTIDAD, pagos_map, SHEET_NAME_REG_PAG),
        (COL_USUARIOS_TEL, users_map, SHEET_NAME_BASE_US),
        (COL_USUARIOS_TIT, users_map, SHEET_NAME_BASE_US),
        (COL_USUARIOS_DOM, users_map, SHEET_NAME_BASE_US),
        (COL_USUARIOS_CUIT_DNI, users_map, SHEET_NAME_BASE_US),
        (COL_USUARIOS_DOC_TIPO, users_map, SHEET_NAME_BASE_US),
        (COL_USUARIOS_COND_IVA, users_map, SHEET_NAME_BASE_US),
        (COL_USUARIOS_COND_IVA_ID, users_map, SHEET_NAME_BASE_US),
        (COL_USUARIOS_COMPROBANTE, users_map, SHEET_NAME_BASE_US),
        (COL_USUARIOS_PUNTO_VENTA, users_map, SHEET_NAME_BASE_US)
    ]:
        if needed not in sheet_map:
            logging.warning(f'Encabezado faltante: {needed} en hoja "{sheet_name}"')
            return
    
    idx_idPago_pagos = pagos_map[COL_PAGOS_ID]
    idx_fecha_pagos = pagos_map[COL_PAGOS_FECHA]
    idx_cel_pagos = pagos_map[COL_PAGOS_CEL] 
    idx_monto_pagos = pagos_map[COL_PAGOS_MONTO]
    idx_entidad_pagos = pagos_map[COL_PAGOS_ENTIDAD]    
    idx_tel_users = users_map[COL_USUARIOS_TEL]
    idx_tit_users = users_map[COL_USUARIOS_TIT]
    idx_dom_users = users_map[COL_USUARIOS_DOM]
    idx_cuit_dni_users = users_map[COL_USUARIOS_CUIT_DNI]
    idx_docTipo_users = users_map[COL_USUARIOS_DOC_TIPO]
    idx_condIva_users = users_map[COL_USUARIOS_COND_IVA]
    idx_condIvaId_users = users_map[COL_USUARIOS_COND_IVA_ID]
    idx_comprobante_users = users_map[COL_USUARIOS_COMPROBANTE]
    idx_puntoVenta_users = users_map[COL_USUARIOS_PUNTO_VENTA]
    

    # Índice de usuarios por teléfono normalizado
    user_index = build_user_phone_index(user_rows, idx_tel_users, idx_tit_users, idx_dom_users, idx_cuit_dni_users, idx_docTipo_users, idx_condIva_users, idx_condIvaId_users, idx_comprobante_users, idx_puntoVenta_users)
    
    # Cargar estado
    state = load_state()
    last_processed = int(state.get(STATE_KEYS['LAST_ROW'], 1))
    last_row = len(pagos_rows)
    
    if last_row <= 1 or last_row <= last_processed:
        logging.info('[PAGOS] No hay filas nuevas para procesar.')
        return
    
    # Rango de nuevas filas
    processed_until = last_processed
    start = last_processed + 1 # Siguiente a la última procesada
    
    # Convertimos a 0-based para indexar la lista
    for row_number_1b in range(start, last_row + 1):
        
        try:
            i = row_number_1b - 1 # 0-based
            row = pagos_rows[i] if i < len(pagos_rows) else []
            
            idPago = row[idx_idPago_pagos] if idx_idPago_pagos < len(row) else ''
            fecha = row[idx_fecha_pagos] if idx_fecha_pagos < len(row) else ''
            celular_raw = str(row[idx_cel_pagos] if idx_cel_pagos < len(row) else '').strip()
            monto = row[idx_monto_pagos] if idx_monto_pagos < len(row) else ''
            entidad = row[idx_entidad_pagos] if idx_entidad_pagos < len(row) else ''
            
            if not celular_raw:
                logging.info(f'[PAGOS Fila {row_number_1b}] CELULAR vacío. Se salta.')
                processed_until = row_number_1b
                continue
            
            
            norm = normalize_phone(celular_raw)
            user = user_index.get(norm)
            if not user:
                logging.info(f'[PAGOS Fila {row_number_1b}] No se encontró usuario con TELÉFONO = {celular_raw} (normalizado: {norm})')
                processed_until = row_number_1b
                continue

            
            # Establecer el locale en español (solo si tu sistema lo soporta)
            #locale.setlocale(locale.LC_TIME, 'es_ES.UTF-8')
            
            # Normalizamos fecha para extraer mes (nombre) y año (número)
            fecha = datetime.strptime(fecha, '%d/%m/%Y %H:%M') # Convertir la cadena a objeto datetime
            
            # Extraer mes y año
            fecha_norm = fecha.strftime('%d/%m/%Y')
            mes_nombre = meses[fecha.month]
            anio_numero = fecha.strftime('%Y')
            
            
            # Print de validación 
            logging.info(f'[PAGOS OK Fila {row_number_1b}] ID PAGO: {idPago} | CELULAR: {celular_raw} | TITULAR: {user["titular"]} | DOMICILIO: {user["domicilio"]} | MONTO: {monto} | ENTIDAD: {entidad} | FECHA: {fecha_norm} | PERIODO MES: {mes_nombre} | PERIODO AÑO: {anio_numero} | CUIT/CUIL/DNI: {user["doc_nro"]} | DOC. TIPO: {user["doc_tipo"]} | CONDICIÓN IVA: {user["condIva"]} | CONDICIÓN IVA ID: {user["condIvaId"]} | TIPO COMPROBANTE: {user["comprobante"]} | PUNTO VENTA: {user["pto_vta"]}')
            
            
            # Armar payload para pasarle a "process_pago" (Función encargada de emitir factura en "script_arcaCopia2.py")
            payload = {
                'fila': int(row_number_1b),
                'teléfono': str(norm),
                
                # Receptor
                'titular': user.get('titular').strip(),
                'domicilio': user.get('domicilio').strip(),
                'doc_tipo': user.get('doc_tipo'),
                'doc_nro': user.get('doc_nro').strip(),
                'condIva': user.get('condIva'),
                'condIvaId': user.get('condIvaId'),
                
                # Emisión
                'monto': monto,
                'cbte_tipo': user.get('comprobante'),
                'pto_vta': user.get('pto_vta'),
                'fecha_pago': fecha_norm,
                'mes': mes_nombre,
                'anio': anio_numero,
                'entidad': entidad,
                'idPago': idPago,
            }
            
            resultado = process_pago(payload)
            
            # Si "resultado"
            if not resultado.get("ok"):
                logging.error(f'[Fila {row_number_1b}] Error en ARCA/AFIP: {resultado.get("msg")}')
                notificate_error(
                    subject=f"⚠️ Error ARCA/AFIP en fila {row_number_1b}",
                    body_html=f"""
                    <h3>Error en process_pago()</h3>
                    <b>Fila:</b> {row_number_1b}<br>
                    <b>Titular:</b> {payload.get('titular')}<br>
                    <b>ID Pago:</b> {payload.get('idPago')}<br><br>
                    <b>Mensaje:</b> {resultado.get('msg')}<br>
                    """
                )
                
                
            # =================================================================================================
            # Llamamos a función para obtener "Cantidad" y "Precio Unitario" desde "Comprobante Enviar Usuario" 
            # (Archivos PDFs cargados en carpeta Drive)
            # =================================================================================================
            try:
                cantidad_precioUnitario = obtenerDatosFactura_Drive(nombre=payload['titular'])
            
            except Exception as e:
                logging.exception(f'[FILA {row_number_1b}] Error leyendo y extrayendo info de PDF en Drive')
                notificate_error(
                    subject=f"⚠️ Error Drive/PDF en fila {row_number_1b}",
                    body_html=f"""
                    <h3>Error en lectura de PDF desde Google Drive</h3>
                    <b>Fila:</b> {row_number_1b}<br>
                    <b>Titular:</b> {titular}<br>
                    <b>ID Pago:</b> {idPago}<br><br>
                    <b>Error:</b> {str(e)}<br><br>
                    <pre>{traceback.format_exc()}</pre>
                    """
                )
            
            
            # ==========================================================================
            # Verificamos que le MONTO IVA, obtenido desde "Comprobante Enviar Usuario", 
            # coincidda con el MONTO obtenido desde "Registros Pagos Comprobantes"
            # ==========================================================================
            try:
                # Si coinciden los datos y está todo ok, se crea "datos_factura" integrando todos los datos obtenidos
                if resultado.get('ok') == True and to_float(cantidad_precioUnitario['total_ivaIncluido']) == to_float(payload['monto']):
                    datos_factura = {**payload, **resultado, **cantidad_precioUnitario}
                    
                else:
                    # Fuerzo una excepción lógica para capturarla abajo
                    raise ValueError(
                        f'No coinciden datos_factura al crear:\n'
                        f'- OK: {resultado.get('ok')}\n'
                        f'- PRECIO IVA: {to_float(cantidad_precioUnitario['total_ivaIncluido'])}\n'
                        f'- PRECIO MONTO: {to_float(payload['monto'])}'
                    )
            
            # En caso de error, enviamos notificación a gmail
            except Exception:
                logging.excepción('[ERROR] Error al crear datos_factura')
                notificate_error(
                    subject=f'⚠️ Error en ARCA. Fila {row_number_1b}',
                    body_html=f"""
                    <h3>Error en "process_pago()"</h3>
                    <b>Fila:</b> {row_number_1b}<br>
                    <b>Titular:</b> {payload.get('titular')}<br>
                    <b>ID Pago:</b> {payload.get('idPago')}<br><br>
                    <b>Traceback:</b><br>
                    <pre>{traceback.format_exc()}</pre>
                    """
                )
                    
                
                
            # Loggeamos resultado final de los datos unificados    
            logging.info(f'[RESULTADO FINAL] Datos finales de emisión factura ARCA previos a generar el correspondiente PDF de factura:\n{json.dumps(datos_factura, indent=2, ensure_ascii=False)}')
            
            
            # ===============================================================================
            # Estrutura el flujo para llamar a funciones si corresponde Factura A o Factura B
            # ===============================================================================
            if datos_factura['condIva'].strip().lower() == 'responsable inscripto' and datos_factura['condIvaId'] == "1":
                generar_pdf = armar_datos_pdf_A(datos_factura, datos_emisor)
            
            elif datos_factura['condIva'].strip().lower() == 'consumidor final' and datos_factura['condIvaId'] == "5":
                generar_pdf = armar_datos_pdf_B(datos_factura, datos_emisor)
            

            processed_until = row_number_1b

            # Guardar puntero
            state[STATE_KEYS["LAST_ROW"]] = processed_until
            save_state(state)
        except Exception as e:
            logging.exception(f'Error al ejecutar "process_pago" para {payload["titular"]}: {e}')


def stop_loop(): _STOP.set()
def is_stopped(): return _STOP.is_set()
def clear_stop(): _STOP.clear()


# # ==========================
# # Bucle principal (simula: onChange → schedule → runner)
# # ==========================
def detect_changes_and_debounce_loop():
    """
    - “Detecta cambios” mirando getLastRow() de la hoja de pagos.
    - Si detecta cambio, marca lastEditTs (mark_change_detected).
    - Cuando se cumple QUIET_PERIOD_MS sin cambios, corre process_new_rows().
    """
    svc = sheets_service()
    last_seen_rows = 0

    while True:
        try:
            pagos_rows = get_values(svc, SHEET_NAME_REG_PAG)
            current_rows = len(pagos_rows)

            if current_rows != last_seen_rows:
                # “onChange”: cambió la cantidad de filas (nuevo registro)
                last_seen_rows = current_rows
                mark_change_detected()
                logging.info(f"[onChange] Detectado cambio en {SHEET_NAME_REG_PAG}: filas={current_rows}")

            # “debounce runner”
            if should_run_now():
                logging.info("[debounce] Quiet period cumplido. Procesando nuevas filas...")
                process_new_rows()
                # reset del lastEditTs para no re-ejecutar de inmediato
                state = load_state()
                state[STATE_KEYS["LAST_EDIT_TS"]] = 0
                save_state(state)

        except Exception as e:
            logging.exception(f"Loop error: {e}")
            
            # Se envía notificación de error a Gmail (automatizar.clientes@gmail.com)
            notificate_error(
                subject = "⚠️ Error en script de facturación",
                body_html = f"""
                    <h2>Error en script Python</h2>
                    <b>Archivo:</b> main_testeo.py<br>
                    <b>Función:</b> detect_and_debounce_loop<br>
                    <b>Error:</b> {str(e)}<br><br>
                    
                    <b>Traceback:</b><br>
                    <pre>{traceback.format_exc()}</pre>
                    """
            )

        time.sleep(POLL_INTERVAL_SECONDS)



# # ==========================
# # Entrypoint
# # ==========================
if __name__ == "__main__":
    logging.info("Iniciando watcher PAGOS (debounce). Ctrl+C para salir.")
    detect_changes_and_debounce_loop()
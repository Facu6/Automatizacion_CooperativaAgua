# Scripts/main.py

from Lectura_ComprobantesPDF2 import seleccionar_deteccion_pdf
from Lectura_ComprobantesImage import seleccionar_deteccion_image
import gspread, os, json, traceback, logging, argparse

from dotenv import load_dotenv  
from datetime import datetime
from pathlib import Path
from google.oauth2.service_account import Credentials

load_dotenv()



def setup_logger(base_dir: Path, archivo_path: str) -> logging.Logger:
    # Carpeta de logs dentro de /data (montada como volumen en el contenedor)
    log_dir = (base_dir.parent / 'Logs')
    # Si estamos en contenedor, forzamos /data/Logs (más seguro para escritura)
    data_dir = os.getenv("DATA_DIR", "/data")
    if os.path.isdir(data_dir):
        log_dir = Path(data_dir) / "Logs"

    log_dir.mkdir(parents=True, exist_ok=True)

    ext = os.path.splitext(archivo_path)[1].lower()
    if ext == '.pdf':
        tipo = 'pdf'
    elif ext in ('.jpg', '.jpeg', '.png'):
        tipo = 'image'
    else:
        tipo = 'desconocido'

    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    log_path = f'{log_dir}/{timestamp}_{tipo}.log'

    logging.basicConfig(
        level=logging.DEBUG,
        format='%(asctime)s | %(levelname)s | %(name)s | %(message)s',
        handlers=[
            logging.FileHandler(log_path, encoding='utf-8'),
            logging.StreamHandler()
        ]
    )
    logger = logging.getLogger('[MAIN]')
    logger.info(f'Iniciando ejecución tipo {tipo.upper()}, log en "{log_path}"')
    return logger


def get_gs_client(logger: logging.Logger):
    """
    Usa GOOGLE_CREDS (ruta a JSON de service account) y crea cliente de gspread.
    """
    SCOPES = ['https://www.googleapis.com/auth/spreadsheets']
    creds_path = os.getenv("GOOGLE_CREDS")
    if not creds_path or not os.path.exists(creds_path):
        logger.error(f'GOOGLE_CREDS no configurado o archivo no existe: {creds_path}')
        raise FileNotFoundError("Variable GOOGLE_CREDS ausente o ruta inválida")

    creds = Credentials.from_service_account_file(creds_path, scopes=SCOPES)
    logger.info('Credencial aplicada')
    client = gspread.authorize(creds)
    logger.info('Cliente gspread creado')
    return client


# Claves canónicas y alternativas (tal cual tu código)
CANONICAL_KEYS = [
    "ID Pago","Fecha","Entidad","NroTransaccion","Monto",
    "Motivo","NombreRemitente","Celular","CuitRemitente",
    ("CBU_Remitente","CVU_Remitente"),
    "NombreDestinatario","CuitDestinatario",
    ("CBU_Destinatario","CVU_Destinatario"),
]


def cargar_sheets(archivo_path: str, celularUsuario: str):
    """
    Procesa un comprobante (PDF o imagen) -> extrae datos -> los mapea a columnas ->
    inserta una fila nueva en la hoja 'Registros Pagos'.
    """
    base_dir = Path(__file__).resolve().parent
    logger = setup_logger(base_dir, archivo_path)

    try:
        # 1) Extraer datos del comprobante
        if archivo_path.lower().endswith('.pdf'):
            datos_comprobante = seleccionar_deteccion_pdf(archivo_path)
            logger.info(f'Extraer datos PDF OK\n{datos_comprobante}')
        elif archivo_path.lower().endswith(('.jpg', '.jpeg', '.png')):
            datos_comprobante = seleccionar_deteccion_image(archivo_path)
            logger.info(f'Extraer datos Image OK\n{datos_comprobante}')
        else:
            raise ValueError(f"Extensión no soportada: {archivo_path}")
        
        # Agregamos el valor "celularUsuario" al diccionario de datos devuelto
        if celularUsuario:
            logger.info(f'CELULAR USUARIO ====== {celularUsuario}')
            datos_comprobante['Celular'] = celularUsuario
            

        # 2) Google Sheets
        folder_id = os.getenv('SPREADSHEETS_ID_REG_PAGOS_COMPR')
        client = get_gs_client(logger)
        spreadsheet = client.open_by_key(folder_id)
        worksheet = spreadsheet.worksheet('Registros Pagos Comprobantes')
        logger.info('Spreadsheet y worksheet listos')


        # 3) Calcular nuevo ID
        all_values = worksheet.get_all_values()
        if len(all_values) > 1 and all_values[-1][0].strip().isdigit():
            ultimo_id = int(all_values[-1][0])
            nuevo_id = ultimo_id + 1
        else:
            nuevo_id = 1
        logger.info(f'NUEVO ID: {nuevo_id}')

        datos_comprobante['ID Pago'] = nuevo_id


        row = [
            (datos_comprobante.get(k) if isinstance(k, str)
             else (datos_comprobante.get(k[0]) or datos_comprobante.get(k[1])))
            for k in CANONICAL_KEYS
        ]

        datos_final = ['-' if (x is None or x == '') else x for x in row]
        logger.info(f'Fila final:\n{datos_final}')

        worksheet.append_row(datos_final)
        logger.info('Datos cargados correctamente a Sheets')

    except Exception:
        logger.exception('Error no controlado:\n' + traceback.format_exc())
        raise


if __name__ == '__main__':
    # Parsear argumento --pdf para correrlo a mano o desde subprocess
    parser = argparse.ArgumentParser()
    parser.add_argument('--pdf', required=True, help='Ruta absoluta del PDF/imagen a procesar')
    parser.add_argument('--celularUsuario', required=True, help='Celular del cual se recibió el comprobante de pago por parte del usuario')
    args = parser.parse_args()
    
    cargar_sheets(args.pdf, celularUsuario=args.celularUsuario)

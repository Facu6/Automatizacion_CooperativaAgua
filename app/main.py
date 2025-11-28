import io, os, json, uuid, threading, logging
from fastapi import FastAPI, Request, Response, HTTPException, BackgroundTasks
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload
from pathlib import Path
from .run_main import run_main_with_path, run_procesar_pago

from .main_testeo import (
    detect_changes_and_debounce_loop,
    process_new_rows,
    reset_pointer,
    mark_change_detected,
    is_stopped,
    stop_loop
)



# =============================
# === CONFIGURACIÓN LOGGING ===
# =============================
LOGS_DIR = Path('Logs')
LOGS_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOGS_DIR / 'FastAPI.log'

logger = logging.getLogger('FAST_API')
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



#==============================================================
# Inicializa la aplicación FastAPI
app = FastAPI()

@app.get("/")
def root():
    """
    Devuelve un estado simple para verificar que la aplicación está funcionando.
    """
    try:
        logger.info("GET / llamado correctamente")
        return {"status": "ok"}
    except Exception as e:
        logger.exception("Error en endpoint GET /")
        raise HTTPException(status_code=500, detail="internal error")


@app.get("/health")
def health():
    """
    Devuelve un estado de salud detallado
    """
    try:
        logger.info("GET /health llamado correctamente")
        return {"ok": True}
    except Exception:
        logger.exception("Error en endpoint GET /health")
        raise HTTPException(status_code=500, detail="internal error")


def drive_client():
    """
    Inicializa y autentica el cliente de la API de Google Drive
    - Retorna un objeto de servicio de Google Drive API
    """
    try:
        logger.info("Inicializando cliente de Google Drive")

        # Se definen los ámbitos (scopes) de acceso necesarios para Google Drive (solo lectura)
        scopes = ["https://www.googleapis.com/auth/drive.readonly"]

        # Se obtienen credenciales desde ".env"
        #creds_json = os.getenv("GOOGLE_CREDENTIALS_JSON_BASE64")
        creds_path = os.getenv("GOOGLE_CREDS")

        # if creds_json:
        #     logger.info("Cargando credenciales de servicio desde GOOGLE_CREDENTIALS_JSON_BASE64")
        #     creds = service_account.Credentials.from_service_account_info(
        #         json.loads(creds_json), scopes=scopes
        #     )
        if creds_path and os.path.exists(creds_path):
            logger.info("Cargando credenciales de servicio desde archivo: %s", creds_path)
            creds = service_account.Credentials.from_service_account_file(
                creds_path, scopes=scopes
            )
        else:
            logger.error("No se encontraron credenciales de Google configuradas")
            raise RuntimeError("No Google credentials configured")

        service = build("drive", "v3", credentials=creds, cache_discovery=False)
        logger.info("Cliente de Google Drive inicializado correctamente")
        return service

    except Exception:
        logger.exception("Error inicializando cliente de Google Drive")
        raise


def download_pdf(file_id: str, out_dir: str) -> str:
    """
    Descarga un archivo PDF específico de Google Drive a un directorio local.
    - file_id: El ID único del archivo en Google Drive
    - out_dir: El directorio local donde se guardará el archivo
    - Retorna out_path: Ruta completa del archivo PDF descargado localmente
    """
    try:
        logger.info("Iniciando descarga de PDF desde Drive | file_id=%s | out_dir=%s", file_id, out_dir)

        # Se crea el directorio de salida si no existe
        os.makedirs(out_dir, exist_ok=True)

        # Obtiene cliente de la API Google Drive
        service = drive_client()

        # Obtiene metadatos del archivo (nombre y tipo MIME) de Drive
        meta = service.files().get(fileId=file_id, fields="name,mimeType").execute()
        name = meta["name"]
        logger.info("Metadatos obtenidos para file_id=%s | name=%s | mimeType=%s",
                    file_id, name, meta.get("mimeType"))

        # Crea la ruta de salida
        out_path = os.path.join(out_dir, f"{uuid.uuid4()}_{name}")

        # Se crea la solicitud para descargar el contenido multimedia del archivo
        request = service.files().get_media(fileId=file_id)

        with open(out_path, "wb") as fh:
            downloader = MediaIoBaseDownload(fh, request)
            done = False
            while not done:
                _, done = downloader.next_chunk()

        logger.info("Descarga de PDF completada correctamente | path=%s", out_path)
        return out_path

    except Exception:
        logger.exception("Error descargando PDF desde Drive | file_id=%s", file_id)
        raise


def check_secret(req: Request) -> bool:
    """
    Verifica si la solicitud entrante contiene el secreto compartido de seguridad
    - req: El objeto de solicitud HTTP entrante de FastAPI
    - Retorna bool: "True" si la verificación pasa, "False" en caso contrario
    """
    expected = os.getenv("SHARED_SECRET", "")
    provided = req.headers.get("x-shared-secret")
    ok = (not expected) or (provided == expected)

    if not expected:
        logger.debug("SHARED_SECRET vacío: bypass de chequeo de secreto")
    elif ok:
        logger.debug("Secreto compartido válido recibido")
    else:
        logger.warning("Secreto compartido inválido | esperado=%s | recibido=%s", expected, provided)

    return ok


def job_process(file_id: str, celularUsuario: str):
    """
    Orquesta el flujo de trabajo: Descargar PDF y ejecutar el procesamiento principal del sistema.
    - file_id: El ID del archivo de Google Drive a procesar.
    - celularUsuario: El celular desde donde se recibió el comprobante de pago.
    """
    try:
        logger.info(f"job_process iniciado | file_id=%s {file_id} | celularUsuario=%s {celularUsuario}")

        out_dir = os.getenv("DATA_DIR", "/data")
        pdf_path = download_pdf(file_id, out_dir)

        logger.info("Llamando a run_main_with_path | pdf_path=%s", pdf_path)
        run_main_with_path(pdf_path, celularUsuario)

        logger.info("job_process finalizado correctamente | file_id=%s", file_id)

    except Exception:
        logger.exception("Error en job_process | file_id=%s", file_id)
        # Como es tarea en background, solo logueamos; no hay HTTPException aquí.


@app.post("/process-id")
async def process_id(request: Request, background: BackgroundTasks):
    """
    Endpoint Webhook para iniciar el procesamiento de un archivo de Google Drive de forma asíncrona.
    Es llamado desde el flujo "2-Procesar Comprobante Enviado Por Usuario" en N8N.
    """
    try:
        logger.info("POST /process-id recibido")

        if not check_secret(request):
            logger.warning("Acceso no autorizado en /process-id")
            raise HTTPException(status_code=401, detail="unauthorized")

        body = await request.json()
        logger.debug("Body recibido en /process-id: %s", body)

        
        # Obtenemos el "fileId" y "celularUsuario" 
        file_id = body.get("fileId")
        celularUsuario = body.get('celularUsuario')
        
        if not file_id or not celularUsuario:
            logger.warning("Solicitud /process-id sin 'fileId' y/o 'celularUsuario'")
            raise HTTPException(status_code=400, detail="fileId required")

        logger.info(f"Agregando job_process a BackgroundTasks | file_id=%s {file_id} | celularUsuario=%s {celularUsuario}")
        background.add_task(job_process, file_id, celularUsuario)

        logger.info(f"/process-id aceptado correctamente | file_id=%s {file_id} | celularUsuario=%s {celularUsuario}")
        return Response(status_code=202)

    except HTTPException:
        # Ya está logueado arriba
        raise
    except Exception:
        logger.exception("Error inesperado en /process-id")
        raise HTTPException(status_code=500, detail="internal error")


# ======= MAIN_TESTEO =======
watcher_thread: threading.Thread | None = None

def start_watcher_thread():
    """
    Inicializa y ejecuta un hilo separado de la función que observa cambios en la fuente de datos.
    """
    try:
        global watcher_thread

        if watcher_thread and watcher_thread.is_alive():
            logger.info("Watcher ya estaba en ejecución, no se inicia uno nuevo")
            return

        logger.info("Iniciando hilo watcher de pagos")
        watcher_thread = threading.Thread(
            target=detect_changes_and_debounce_loop,
            name='pagos_watcher',
            daemon=True
        )
        watcher_thread.start()
        logger.info("Watcher de pagos iniciado correctamente")

    except Exception:
        logger.exception("Error al iniciar watcher_thread")
        raise


@app.on_event('startup')
def startup():
    """
    Hook de inicio de FastAPI. Llama a "start_watcher_thread" para comenzar el monitoreo al arrancar la API.
    """
    try:
        logger.info("Evento startup de FastAPI")
        start_watcher_thread()
        logger.info("Startup completado correctamente")
    except Exception:
        logger.exception("Error en evento startup")


@app.on_event('shutdown')
def shutdown():
    """
    Hook de apagado de FastAPI. Detiene el bucle observador y espera a que el hilo termine antes de cerrar la aplicación.
    """
    try:
        logger.info("Evento shutdown de FastAPI: solicitando stop_loop()")
        stop_loop()

        global watcher_thread
        if watcher_thread and watcher_thread.is_alive():
            logger.info("Esperando a que watcher_thread termine...")
            watcher_thread.join(timeout=5)
            logger.info("watcher_thread detenido correctamente o timeout alcanzado")

    except Exception:
        logger.exception("Error en evento shutdown")


@app.post('/watcher/start')
async def watcher_start(request: Request):
    """
    Endpoint para iniciar el observador de cambios bajo demanda (si no estaba corriendo).
    """
    try:
        logger.info("POST /watcher/start recibido")

        if not check_secret(request):
            logger.warning("Acceso no autorizado en /watcher/start")
            raise HTTPException(status_code=401, detail='unauthorized')

        start_watcher_thread()
        logger.info("/watcher/start ejecutado correctamente")
        return {'started': True}

    except HTTPException:
        raise
    except Exception:
        logger.exception("Error inesperado en /watcher/start")
        raise HTTPException(status_code=500, detail="internal error")


@app.post('/watcher/process-now')
async def watcher_process_now(request: Request):
    """
    Endpoint para forzar la ejecución inmediata de la lógica de procesamiento de filas nuevas.
    """
    try:
        logger.info("POST /watcher/process-now recibido")

        if not check_secret(request):
            logger.warning("Acceso no autorizado en /watcher/process-now")
            raise HTTPException(status_code=401, detail='unauthorized')

        logger.info("Ejecutando process_new_rows() desde /watcher/process-now")
        process_new_rows()
        logger.info("process_new_rows() completado correctamente")
        return {'processed': True}

    except HTTPException:
        raise
    except Exception:
        logger.exception("Error inesperado en /watcher/process-now")
        raise HTTPException(status_code=500, detail="internal error")


@app.post('/watcher/mark-change')
async def watcher_mark_change(request: Request):
    """
    Endpoint para registrar manualmente que se ha producido un cambio.
    """
    try:
        logger.info("POST /watcher/mark-change recibido")

        if not check_secret(request):
            logger.warning("Acceso no autorizado en /watcher/mark-change")
            raise HTTPException(status_code=401, detail='unauthorized')

        logger.info("Marcando cambio detectado vía mark_change_detected()")
        mark_change_detected()
        logger.info("Cambio marcado correctamente")
        return {'marked': True}

    except HTTPException:
        raise
    except Exception:
        logger.exception("Error inesperado en /watcher/mark-change")
        raise HTTPException(status_code=500, detail="internal error")


@app.get('/watcher/status')
def watcher_status():
    """
    Endpoint para verificar el estado de ejecución del bucle de monitoreo de cambios.
    """
    try:
        running = not is_stopped()
        logger.info("GET /watcher/status | running=%s", running)
        return {'running': running}
    except Exception:
        logger.exception("Error en /watcher/status")
        raise HTTPException(status_code=500, detail="internal error")
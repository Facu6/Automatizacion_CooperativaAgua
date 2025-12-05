import cv2
import re
import pytesseract
import pdfplumber
import os
import logging
import numpy as np

from pathlib import Path
from pytesseract import Output
from PIL import Image, ImageDraw

# Ruta local al ejecutable de Tesseract en servicio Easypanel (usado por pytesseract)
pytesseract.pytesseract.tesseract_cmd = "/usr/bin/tesseract"



# =============================
# === CONFIGURACIÓN LOGGING ===
# =============================
LOGS_DIR = Path('Logs')
LOGS_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOGS_DIR / 'LecturasComprobantesPago_Usuarios.log'

logger = logging.getLogger('LECTURA COMP. USUARIOS')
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
    


# Diccionario global donde se van guardando los datos parseados del comprobante
datos_comprobante = {
    'ID Pago' : None,
    'Fecha' : None,
    'Entidad' : None,
    'NroTransaccion' : None,
    'Monto' : None,
    'Motivo' : None,
    'NombreRemitente' : None,
    'CuitRemitente' : None,
    'CBU_Remitente' : None,
    'NombreDestinatario' : None,
    'CuitDestinatario' : None,
    'CBU_Destinatario' : None
}

# =============================================================
# ====== FUNCIÓN PARA CENTRALIZAR MANEJO DE COMPROBANTES ======
# =============================================================
def seleccionar_deteccion_image(image_path):
    """
    Dado un path de imagen, intenta detectar primero si es un comprobante tipo BNA
    y, de no serlo, intenta como Mercado Pago. Devuelve el diccionario global
    'datos_comprobante' poblado por la función que matchee.
    """
    
    first_err = None
    
    # == BNA ==
    try:
        if detectar_entidad_imageBNA(image_path):
            return datos_comprobante
    except ValueError as e:
        # “No es BNA”: guardamos el primer error para contexto
        first_err = first_err or e
    except Exception as e:
        # Error inesperado en BNA: re-lanzar inmediatamente
        raise
        
    
    # == Mercado Pago ==
    try:
        if detectar_entidad_imageMP(image_path):
            return datos_comprobante
    except ValueError as e:
        # “No es MP: guardamos el primer error para contexto
        first_err = first_err or e
    except Exception as e:
        # Error inesperado en BNA: re-lanzar inmediatamente
        raise
    

    # == Galicia ==
    try:
        if detectar_entidad_imageGalicia(image_path):
            return datos_comprobante
    except ValueError as e:
        # “No es Galicia: guardamos el primer error para contexto
        first_err = first_err or e
    except Exception as e:
        # Error inesperado en BNA: re-lanzar inmediatamente
        raise


    # == MODO-SUPERVIELLE ==
    try:
        if detectar_entidad_imageModoSupervielle(image_path):
            return datos_comprobante
    except ValueError as e:
        first_err = first_err or e
    except Exception as e:
        raise


    # == BRUBANK ==
    try:
        if detectar_entidad_imageBrubank(image_path):
            return datos_comprobante
    except ValueError as e:
        first_err = first_err or e
    except Exception as e:
        raise
    

    # Si ninguna detectó
    raise RuntimeError("No se pudo detectar la entidad del comprobante a partir de la imagen.")



# ====================================
# ====== MANEJO DE BANCO NACIÓN ======
# ====================================
# Detección de entidad en comprobantes BNA
def detectar_entidad_imageBNA(image_path, proporcion_alto=0.20):
    """
    Heurística de detección para BNA+:
    - Define una región (ROI) donde debería estar el encabezado/logo BNA+.
    - Preprocesa el ROI para OCR (gris, CLAHE, filtro bilateral, binarización).
    - Realiza OCR con psm=7 (una línea) y whitelist enfocado en 'BNA+'.
    - Si detecta, guarda 'Entidad' y delega a ocr_image_BNA para extraer campos.
    """
    try:
        
        logger.info('[DETECCIÓN IMAGENES] INGRESANDO BNA')
        # Cargar imagen
        imagen = cv2.imread(image_path)
        alto, ancho = imagen.shape[:2]
        
        # ROI donde se espera el logo BNA+ (porcentual sobre alto/ancho de la imagen)
        y0, y1 = int(alto*0.107), int(alto*0.26)
        x0, x1 = int(ancho*0.18), int(ancho*0.82)
        roi = imagen[y0:y1, x0:x1]
        
        # A gris
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        
        # Escalado si el ROI es chico → mejora OCR
        if max(gray.shape) < 1200:
            scale = 1200 / float(max(gray.shape))
            gray = cv2.resize(gray, (int(gray.shape[1]*scale), int(gray.shape[0]*scale)), interpolation=cv2.INTER_CUBIC)
            
        # Mejora local de contraste + suavizado preservando bordes
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        gray = clahe.apply(gray)
        gray = cv2.bilateralFilter(gray, d=7, sigmaColor=50, sigmaSpace=50)

        # Binarización Otsu; si queda “oscuro” (muy poca tinta blanca), invertir
        _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        if cv2.countNonZero(bw) < bw.size * 0.30:
            _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
            
        # OCR de una línea con caracteres permitidos (B, N, A y '+')
        cfg = r"--oem 3 --psm 7 -c tessedit_char_whitelist=BNA+"
        raw = pytesseract.image_to_string(bw, lang="eng", config=cfg) or ""

        # Normaliza a mayúsculas y filtra caracteres ajenos
        entidad = re.sub(r"[^A-Z+]", "", raw.upper())
        
        # Si se detecta BNA/BNA+ se delega la extracción de campos
        if entidad in ('BNA', 'BNA+'):
            datos_comprobante['Entidad'] = entidad
            datos_comprobanteFinal = ocr_image_BNA(image_path)
            logger.info(f'[DATOS BNA] -> {datos_comprobanteFinal}')
            return datos_comprobanteFinal
        else:
            # Señal para el caller principal: este detector no matchea
            raise ValueError(f'No es BNA/BNA+ (detectado: "{entidad or raw.strip()}")')
    
    except ValueError:
        # Re-lanzamos tal cual para que el caller lo capture y pruebe otra entidad
        raise
    except Exception as e:
        # Cualquier otro error (archivo corrupto, etc.) también se propaga
        # Podés loguearlo si querés, pero lo re-lanzamos para que el caller decida.
        raise RuntimeError(f"Error al intentar detectar BNA: {e}")
    
    
# Extraer datos de comprobante BNA 
def ocr_image_BNA(image_path):
    """
    OCR y extracción de campos para comprobantes tipo BNA.
    - OCR sobre imagen completa (psm=6, bloques).
    - Patrones regex para cada campo a extraer.
    - Mapea resultados a 'datos_comprobante'.
    """
    # Carga + gris
    image = cv2.imread(image_path)
    color_gris = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    
    # OCR general de bloque
    cfg = r'--oem 3 --psm 6'
    texto = pytesseract.image_to_string(color_gris, lang='spa', config=cfg)
    texto = texto.replace('\r', '')
    
    # Patrones de búsqueda (toleran acentos y variantes de rótulos)
    pat_dest   = r'Destinatario\s+([^\n]+)'
    pat_cuit   = r'CUIT\s*([\d\-]+)'  # alternativa: 'CUIT/CUIL:\s*...'
    pat_monto  = r'Monto\s+\$?([0-9\.\,]+)'
    pat_alias  = r'Alias\s+([A-Za-z0-9\.\-_]+)'
    # Banco: toma la línea siguiente a "Banco" evitando que consuma otros rótulos
    pat_banco  = re.compile(r'Banco\s*\n(?!Destinatario|CUIT|Monto|Alias|Banco|Motivo|N[úu]mero de transacci[óo]n|Fecha)([^\n]+)',re.IGNORECASE)
    pat_motivo = r'Motivo\s+([^\n]+)'
    pat_num_tx = r'N[úu]mero?\s*de\s*transacci[óo]n'
    pat_fecha  = r'Fecha\s+([^\n]+)'
    
    # ==== Extracción ====
    # Destinatario (nombre)
    nombre_destinatario_line = re.search(pat_dest, texto, re.IGNORECASE)
    nombre_destinatario = nombre_destinatario_line.group(1).strip()
    nombre_destinatario = capitalizar_cada_palabra(nombre_destinatario)
    logger.info(f'[IMAGE] Destinatario ---> {nombre_destinatario}')
    
    # CUIT destinatario
    cuit_destinatario_line = re.search(pat_cuit, texto, re.IGNORECASE)
    cuit_destinatario = cuit_destinatario_line.group(1).strip()
    logger.info(f'[IMAGE] CUIT Destinatario ---> {cuit_destinatario}')
    
    # Monto (parte numérica)
    monto_line = re.search(pat_monto, texto, re.IGNORECASE)
    monto = monto_line.group(1).strip()
    monto = normalizar_monto(monto)
    logger.info(f'[IMAGE] Monto ---> {monto}')
    
    # Alias (si existe)
    alias_destinatario_line = re.search(pat_alias, texto, re.IGNORECASE)
    alias_destinatario = alias_destinatario_line.group(1).strip()
    logger.info(f'[IMAGE] Alias ---> {alias_destinatario}')
    
    # Banco destinatario (usa el patrón con lookahead negativo)
    banco_destinatario_line = pat_banco.search(texto)
    logger.info(f'[IMAGE] Banco Destinatario1 ---> {banco_destinatario_line}')
    banco_destinatario = banco_destinatario_line.group(1).strip() if banco_destinatario_line else '-'
    logger.info(f'[IMAGE] Banco Destinatario2 ---> {banco_destinatario}')
    
    # Motivo
    motivo_line = re.search(pat_motivo, texto, re.IGNORECASE)
    motivo = motivo_line.group(1).strip()
    logger.info(f'[IMAGE] Motivo ---> {motivo}')
    
    # Nº de transacción: busca el rótulo y toma la primera línea no vacía que le sigue
    nro_transaccion_line = re.search(pat_num_tx, texto, re.IGNORECASE)
    tail = texto[nro_transaccion_line.end():]
    for lineas in tail.splitlines():
        linea = lineas.strip()
        if linea:
            break
    nro_transaccion = linea.strip().replace(')', 'J')  # corrección visual típica
    logger.info(f'[IMAGE] N° Transacción ---> {nro_transaccion}')
    
    # Fecha transferencia
    fecha_transferencia_line = re.search(pat_fecha, texto, re.IGNORECASE)
    fecha_transferencia = fecha_transferencia_line.group(1).strip()
    fecha = normalizar_fecha(fecha_transferencia)
    logger.info(f'[IMAGE] Fecha Transferencia ---> {fecha}')
    
    # Mapeo al diccionario global
    datos_comprobante['Fecha'] = fecha
    datos_comprobante['NroTransaccion'] = nro_transaccion
    datos_comprobante['Monto'] = monto
    datos_comprobante['Motivo'] = motivo
    datos_comprobante['NombreDestinatario'] = nombre_destinatario
    datos_comprobante['CuitDestinatario'] = cuit_destinatario
    datos_comprobante['AliasDestinatario'] = alias_destinatario
    datos_comprobante['BancoDestinatario'] = banco_destinatario
    
    return datos_comprobante



# ====================================
# ====== MANEJO DE MERCADO PAGO ======
# ====================================
# Detección de entidad en comprobantes Mercado Pago
def detectar_entidad_imageMP(image_path, proporcion_alto=0.14):
    """
    Heurística de detección para Mercado Pago:
    - Define un ROI en la franja superior-izquierda donde suele estar el encabezado "mercado pago".
    - Guarda una copia de la imagen con un recuadro rojo marcando ese ROI.
    - Preprocesa (gris, CLAHE, bilateral, Otsu) y hace OCR con psm=6.
    - Normaliza el texto y verifica la presencia de MERCADO...PAGO (tolerante).
    - Si detecta, guarda 'Entidad' y delega a ocr_image_MP.
    """
    logger.info('[DETECCIÓN IMAGENES] INGRESANDO MERCADO PAGO')
    
    try:  
        # Cargar imagen y obtener dimensiones
        imagen = cv2.imread(image_path)
        alto, ancho = imagen.shape[:2]
        
        # ROI superior donde se espera el encabezado (porcentual del alto/ancho)
        y0, y1 = int(alto*0.02), int(alto*max(0.02, proporcion_alto))
        x0, x1 = int(ancho*0.05), int(ancho*0.55)
        y0, y1 = max(0, y0), min(alto, y1)
        x0, x1 = max(0, x0), min(ancho, x1)
        roi = imagen[y0:y1, x0:x1]
        
        # Guarda imagen de depuración con recuadro rojo del ROI
        base, ext = os.path.splitext(image_path)
        dbg = imagen.copy()
        cv2.rectangle(dbg, (x0, y0), (x1, y1), (0, 0, 255), 3)
        cv2.imwrite(f'{base}_debug_roi{ext}', dbg)
        
        # Preproceso para OCR
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        if max(gray.shape) < 1200:
            scale = 1200.0 / float(max(gray.shape))
            gray = cv2.resize(gray, (int(gray.shape[1]*scale), int(gray.shape[0]*scale)), interpolation=cv2.INTER_CUBIC)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        gray = clahe.apply(gray)
        gray = cv2.bilateralFilter(gray, d=7, sigmaColor=50, sigmaSpace=50)
        _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        if cv2.countNonZero(bw) < bw.size * 0.30:
            _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
        
        # OCR (psm=6 para bloques, más tolerante que psm=7)
        # cfg = r'--oem 3 --psm 7 -c tessedit_char_whitelist=ABCDEFGHIJKLMNOPQRSTUVWXYZ '
        cfg = r'--oem 3 --psm 6'
        raw = pytesseract.image_to_string(gray, lang='spa', config=cfg) 
        
        # Normalización y chequeo tolerante: MERCADO ... PAGO
        texto = raw.upper()
        texto = (texto
                .replace('\xa0',' ')          # NBSP → espacio normal
                .replace("Á","A").replace("É","E").replace("Í","I").replace("Ó","O").replace("Ú","U")
                .replace("0","O"))
        texto = re.sub(r'[^A-Z ]', ' ', texto)   # deja solo letras/espacios
        texto = re.sub(r'\s+', ' ', texto).strip()
        texto_sin = texto.replace(' ', '')       # versión sin espacios (MERCADOPAGO / MERCADOSYPAGO)
        
        # Inicializamos "entidad"
        entidad = None
        
        # Patrón con tolerancia a texto intermedio (hasta 10 letras)
        pat = re.compile(r'MERCADO\s*[A-Z]{0,10}\s*PAGO')
        if pat.search(texto) or ('MERCADOPAGO' in texto_sin) or ('MERCADOSYPAGO' in texto_sin):
            entidad = "Mercado Pago"

        
        # Si se detecta, setea entidad y delega a extracción completa
        if entidad == 'Mercado Pago':
            datos_comprobante['Entidad'] = entidad
            datos_comprobanteFinal = ocr_image_MP(image_path)
            logger.info(f'[DATOS MERCADO PAGO] -> {datos_comprobanteFinal}')
            return datos_comprobanteFinal
        else:
            # Señal para el caller principal: este detector no matchea
            raise ValueError(f'No es Mercado Pago (detectado: "{entidad or raw.strip()}")')
    
    except ValueError:
        # Re-lanzamos tal cual para que el caller lo capture y pruebe otra entidad
        raise
    except Exception as e:
        # Cualquier otro error (archivo corrupto, etc.) también se propaga
        # Podés loguearlo si querés, pero lo re-lanzamos para que el caller decida.
        raise RuntimeError(f"Error al intentar detectar Mercado Pago: {e}")


# Extraer datos de comprobante Mercado Pago 
def ocr_image_MP(image_path):
    """
    OCR y extracción de campos para comprobantes Mercado Pago:
    - OCR general (psm=6) + normalización de cabeceras mal leídas ("e De", "2 Para").
    - Patrones regex para Monto, Motivo, De/Para, CUIT/CVU/CBU/Banco, Nº de operación, Código.
    - Monto se obtiene por OCR focalizado en un ROI anclado a la palabra "MOTIVO".
    - Mapeo final a 'datos_comprobante'.
    """
    imagen = cv2.imread(image_path)
    color_gris = cv2.cvtColor(imagen, cv2.COLOR_BGR2GRAY)
    
    # OCR general
    cfg = r'--oem 3 --psm 6'
    texto = pytesseract.image_to_string(color_gris, lang='spa', config=cfg)
    texto = texto.replace('\r', '')
    
    # Normalización de texto para facilitar regex (NBSP → espacio; fix de encabezados)
    texto_norm = (texto.replace('\xa0', ' ')
                        .replace(' ', ' '))
    texto_norm = re.sub(r'(?mi)^\s*[eE]\s+De\b', 'De', texto_norm)     # "e De" → "De"
    texto_norm = re.sub(r'(?mi)^\s*\d+\s+Para\b', 'Para', texto_norm)  # "2 Para" → "Para"
    
    # Patrones principales (toleran mayúsc/minúsc y acentos)
    pat_monto = r'[$]\s*([0-9]{1,3}(?:[.\s][0-9]{3})+(?:,[0-9]{2})?)'
    pat_motivo = r'Motivo\s*:\s*([^\n]+)'
    pat_de = re.compile(
        r'(?mis)^\s*(?:[•\u2022·\-]?\s*)?De\b\s*\n'       # línea de rótulo "De"
        r'(.+?)'                                          # contenido del bloque
        r'(?=^\s*(?:Para\b|N[uú]mero|C[oó]digo|\Z))'      # corte en "Para/Número/Código" o fin
    )
    pat_para = re.compile(r'Para\s*(.+?)(?:\n\s*N[úu]mero|\n\s*C[óo]digo|\Z)', re.IGNORECASE | re.DOTALL)
    pat_cuit    = r'CUIT\/?CUIL\s*:\s*([\d\-]+)'
    pat_cvu     = r'CVU\s*:\s*([0-9]{8,})'
    pat_cbu     = r'CBU\s*:\s*([0-9]{8,})'
    pat_banco   = r'Banco\s*([A-Za-zÁÉÍÓÚÑ\s]+)'
    pat_nroop   = r'N[uú]mero\s+de\s+operaci[oó]n\s+de\s+Mercado\s+Pago\s*([0-9]+)'
    pat_codigo  = r'C[oó]digo\s+de\s+identificaci[oó]n\s*([A-Z0-9]+)'
    # Fecha del encabezado (día de semana opcional)
    pat_fecha   = re.compile(
        r'(?:Lunes|Martes|Mi[eé]rcoles|Jueves|Viernes|S[aá]bado|Domingo)?[, ]*\s*'
        r'(\d{1,2}\s+de\s+\w+\s+de\s+\d{4}\s+a\s+las\s+\d{1,2}:\d{2}\s*hs?)',
        re.IGNORECASE
    )
    
    # ==== Extracción ====
    # Monto: se calcula con OCR "focalizado" alrededor de la palabra "MOTIVO"
    data = pytesseract.image_to_data(color_gris, lang='spa', config='--oem 3 --psm 6', output_type=Output.DICT)
    idxs = [i for i,w in enumerate(data['text']) if w and 'MOTIVO' in w.upper()]
    monto = ''
    if idxs:
        i = idxs[0]
        top, left = data['top'][i], data['left'][i]
        width, height = data['width'][i], data['height'][i]
        # ROI por encima de "Motivo" (donde Mercado Pago muestra el número grande)
        y0 = max(0, top - int(1.8*height) - 120)
        y1 = max(0, top - 5)
        x0 = max(0, left - 220)
        x1 = min(color_gris.shape[1], left + width + 320)
        roi = color_gris[y0:y1, x0:x1]
        if roi.size > 0:
            # Upscale + Otsu y OCR con whitelist numérica para forzar el patrón de monto
            if max(roi.shape) < 1000:
                s = 1000.0 / float(max(roi.shape))
                roi = cv2.resize(roi, (int(roi.shape[1]*s), int(roi.shape[0]*s)), interpolation=cv2.INTER_CUBIC)
            _, bw = cv2.threshold(roi, 0, 255, cv2.THRESH_BINARY+cv2.THRESH_OTSU)
            raw_amt = pytesseract.image_to_string(bw, lang='spa', config='--oem 3 --psm 7 -c tessedit_char_whitelist=$S0123456789.,') or ''
            raw_amt = raw_amt.replace('S', '$')  # corrección típica ($ leído como 'S')
            m2 = re.search(pat_monto, raw_amt)
            if m2:
                monto = m2.group(1).strip()
                monto = normalizar_monto(monto)
    logger.info(f'[IMAGE] Monto: {monto}')
    
    # Motivo (línea con "Motivo: ...")
    m_motivo = re.search(pat_motivo, texto_norm, re.IGNORECASE)
    motivo = m_motivo.group(1).strip() if m_motivo else ''
    logger.info(f'[IMAGE] Motivo _---> {motivo}')
    
    # Fecha del encabezado
    m_fecha = pat_fecha.search(texto_norm)
    fecha = m_fecha.group(1).strip()
    logger.info('FECHA')
    fecha = normalizar_fecha(fecha)
    logger.info(f'[IMAGE] Fecha: {fecha}')
    
    # Bloque "De" (remitente): nombre + CUIT + CVU
    de_nombre = de_cuit = de_cvu = ''
    m_de = pat_de.search(texto_norm)
    logger.info(f'M_DE: {m_de}')
    if m_de:
        bloque_de = m_de.group(1).strip()
        
        # Primer renglón "válido" como nombre (descarta rótulos o palabras de cabecera)
        for i in bloque_de.splitlines():
            i = i.strip()
            if not i:
                continue
            if re.match(r'(?i)^(cuit|cuil|cvu|mercado\s+pago)\b', i):
                continue
            if re.search(r'(?i)\b(comprobante|transferencia|lunes|martes|miércoles|jueves|viernes|sábado|domingo)\b', i):
                continue
            de_nombre = i
            nombre_remitente = capitalizar_cada_palabra(de_nombre)
            break

        m = re.search(pat_cuit, bloque_de, re.IGNORECASE)
        if m:
            de_cuit = m.group(1).strip()
        m = re.search(pat_cvu, bloque_de, re.IGNORECASE)
        if m:
            de_cvu = m.group(1).strip()
        logger.info(f'[IMAGE] Remitente: {nombre_remitente}')
        logger.info(f'[IMAGE] CUIT Remitente: {de_cuit}')
        logger.info(f'[IMAGE] CVU Remitente: {de_cvu}')
        
    # Bloque "Para" (destinatario): nombre + CUIT + Banco + CBU
    para_nombre = para_cuit = para_banco = para_cbu = ''
    m_para = pat_para.search(texto_norm)
    if m_para:
        bloque_para = m_para.group(1).strip()
        # Primer renglón de texto "útil" como nombre (evita rótulos)
        for ln in bloque_para.splitlines():
            ln = ln.strip()
            if ln and not ln.lower().startswith(('cuit','cuil','banco','cbu')):
                para_nombre = ln
                nombre_destinatario = capitalizar_cada_palabra(para_nombre)
                break
        m = re.search(pat_cuit, bloque_para, re.IGNORECASE)
        if m: para_cuit = m.group(1).strip()
        m = re.search(pat_banco, bloque_para, re.IGNORECASE)
        if m:
            linea_banco = m.group(1)
            # Si Banco y CBU/CUIT quedaron en la misma línea por OCR, corta antes de esos rótulos
            linea_banco = re.split(r'\b(?:CBU|CUIT|CUI[LT]|N[úu]mero|C[oó]digo)\b', linea_banco, maxsplit=1)[0]
            para_banco = re.sub(r'[^A-Za-zÁÉÍÓÚÑ ]+', '', linea_banco).strip()
        m = re.search(pat_cbu, bloque_para, re.IGNORECASE)
        if m: para_cbu = m.group(1).strip()
        logger.info(f'[IMAGE] Destinatario: {para_nombre}')
        logger.info(f'[IMAGE] CUIT Destinatario: {para_cuit}')
        logger.info(f'[IMAGE] Banco Destinatario: {para_banco}')
        logger.info(f'[IMAGE] CBU Destinatario: {para_cbu}')
        
    # Nº de operación MP
    m = re.search(pat_nroop, texto_norm, re.IGNORECASE)
    nro_operacion = m.group(1).strip()
    logger.info(f'[IMAGE] Número Operación: {nro_operacion}')
    
    # Código de identificación
    m = re.search(pat_codigo, texto_norm, re.IGNORECASE)
    if m:
        codigo_ident = m.group(1).strip()
    else:
        codigo_ident = '-'
    logger.info(f'[IMAGE] Código Identificación: {codigo_ident}')
    
    # Mapeo al diccionario global (campos finales para Sheets)
    datos_comprobante['Fecha'] = fecha
    datos_comprobante['Monto'] = monto
    datos_comprobante['Motivo'] = motivo
    datos_comprobante['NombreRemitente'] = nombre_remitente
    datos_comprobante['CuitRemitente'] = de_cuit
    datos_comprobante['CVU_Remitente'] = de_cvu
    datos_comprobante['NombreDestinatario'] = para_nombre
    datos_comprobante['CuitDestinatario'] = para_cuit
    datos_comprobante['BancoDestinatario'] = para_banco or '-'
    datos_comprobante['CBU_Destinatario'] = para_cbu
    datos_comprobante['NroTransaccion'] = nro_operacion
    
    return datos_comprobante




# ===============================
# ====== MANEJO DE GALICIA ======
# ===============================
# Detección de entidad en comprobantes Galicia
def detectar_entidad_imageGalicia(image_path, proporcion_alto=0.08):
    
    logger.info('[DETECCIÓN IMAGENES] INGRESANDO GALICIA')
    
    try:
        # Cargar imagen y obtener dimensiones
        imagen = cv2.imread(image_path)
        alto, ancho = imagen.shape[:2]
        
        # ROI superior donde se espera el encabezado (porcentual del alto/ancho)
        y0, y1 = int(alto*0.02), int(alto*max(0.02, proporcion_alto))
        x0, x1 = int(ancho*0.21), int(ancho*0.37)
        y0, y1 = max(0, y0), min(alto, y1)
        x0, x1 = max(0, x0), min(ancho, x1)
        roi = imagen[y0:y1, x0:x1]
        
        # Guarda imagen de depuración con recuadro rojo del ROI
        base, ext = os.path.splitext(image_path)
        dbg = imagen.copy()
        cv2.rectangle(dbg, (x0, y0), (x1, y1), (0, 0, 255), 3)
        cv2.imwrite(f'{base}_debug_roi{ext}', dbg)
        
        # Preproceso para OCR
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        if max(gray.shape) < 1200:
            scale = 1200.0 / float(max(gray.shape))
            gray = cv2.resize(gray, (int(gray.shape[1]*scale), int(gray.shape[0]*scale)), interpolation=cv2.INTER_CUBIC)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        gray = clahe.apply(gray)
        gray = cv2.bilateralFilter(gray, d=7, sigmaColor=50, sigmaSpace=50)
        _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        if cv2.countNonZero(bw) < bw.size * 0.30:
            _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

        # OCR (psm=6 para bloques, más tolerante que psm=7)
        cfg = r'--oem 3 --psm 6'
        raw = pytesseract.image_to_string(gray, lang='spa', config=cfg) 
        
        # Normalización y chequeo tolerante: MERCADO ... PAGO
        texto = raw.upper()
        texto = (texto or '').upper().replace('\xa0', ' ')
        texto = re.sub(r'[^A-Z\s]', ' ', texto)
        lineas = []
        for l in texto.splitlines():
            texto= l.strip() 
            if not texto:
                continue
            if re.fullmatch(r'[O0]', texto):
                continue
            if len(texto) == 1:
                continue
            lineas.append(l)
        # Unir y colapsar
        texto = ' '.join(lineas)
        entidad = re.sub(r'\s+', ' ', texto).strip()
        entidad = capitalizar_cada_palabra(entidad)
        
        if entidad == 'Galicia':
            datos_comprobante['Entidad'] = entidad
            datos_comprobanteFinal = ocr_image_Galicia(image_path)
            
            logger.info(f'[DATOS GALICIA] -> {datos_comprobanteFinal}')
            return datos_comprobanteFinal
        
        # Señal para el caller principal: este detector no matchea
        raise ValueError(f'No es Galicia (detectado: "{entidad or raw.strip()}")')
    
    except ValueError:
        # Re-lanzamos tal cual para que el caller lo capture y pruebe otra entidad
        raise
    except Exception as e:
        # Cualquier otro error (archivo corrupto, etc.) también se propaga
        # Podés loguearlo si querés, pero lo re-lanzamos para que el caller decida.
        raise RuntimeError(f"Error al intentar detectar Galicia: {e}")

# Extraer datos de comprobante Galicia
def ocr_image_Galicia(image_path):
    
    try:
        imagen = cv2.imread(image_path)
        color_gris = cv2.cvtColor(imagen, cv2.COLOR_BGR2GRAY)
        
        # OCR general
        cfg = r'--oem 3 --psm 6'
        texto = pytesseract.image_to_string(color_gris, lang='spa', config=cfg)
        texto = texto.replace('\r', '')
        
        # ===== PATRONES PRINCIPALES =====
        # Monto 
        pat_monto = r'[$S]?\s*([0-9]{1,3}(?:[.\s][0-9]{3})*(?:,[0-9]{2})?)'
        
        # Fecha
        pat_fecha = re.compile(
        r"(\d{1,2}[/-]\d{1,2}[/-]\d{4})"     
        r"\s*(?:[:·•∙\.\-])\s*"              
        r"(\d{1,2}[:.]\d{2})\s*(?:h|hs)?",   
        re.IGNORECASE)
        
        # Bloque "De" 
        pat_bloque_de = re.compile(r"(?mis)^\s*(?:[•\u2022·\-]|\d+|[eE])?\s*De\s*:?\s*\n(.+?)(?=^\s*(?:Para\s*:|Concepto\b|N[\?°ºo]\s*de\s*operaci[oó]n|\Z))")
        # Patrones internos del bloque
        pat_cuit = re.compile(r'(?mi)^\s*CUIT(?:\/?CUIL)?\s*:?\s*([\d\-]+)')
        pat_cuenta_en = re.compile(r'(?mi)^\s*Cuenta\s+en\s+([^\n]+)')
        
        # Bloque "Para"
        pat_bloque_para = re.compile(r"(?mis)^\s*(?:\d+\s+)?Para\s*:?\s*\n(.+?)(?=^\s*Concepto\b|^\s*N[\?°ºo]\s*de\s*operaci[oó]n|\Z)")
        
        pat_motivo = re.compile(r'(?mi)^\s*Concepto\s*\n\s*([^\n]+)')
        pat_nroop = re.compile(r"(?mi)^\s*N[\?°ºo]?\s*de\s*operaci[oó]n\s*([0-9]+)")
        pat_cuit = r'CUIT(?:\/?CUIL)?\s*:?\s*([\d\-]+)'
        pat_cbu  = r'CBU\s*:?\s*([0-9]{10,22})'
        
        
        # ==== EXTRACCIÓN ====
        # Monto
        monto = re.search(pat_monto, texto)
        monto = monto.group(1).strip()
        monto = normalizar_monto(monto)
        logger.info(f'- MONTO: {monto}')
        
        # Fecha
        fecha = pat_fecha.search(texto)
        fecha = f'{fecha.group(1)} {fecha.group(2)}'
        fecha = normalizar_fecha(fecha)
        logger.info(f'- FECHA: {fecha}')
        
        # Bloque "De" (Remitente)
        remitente_nombre = remitente_cuit  = cuentaBanco_remitente = ''
        bloque_de = pat_bloque_de.search(texto)
        if bloque_de:
            
            bloque_de1 = bloque_de.group(1).strip()
            # Nombre
            for l in bloque_de1.splitlines():
                
                data = l.strip()
                if re.match(r'(?i)^(cuit|cuil|cbu|cvu|cuenta\s+en|ca\b|cc\b)', data):
                    continue
                
                remitente_nombre = data
                remitente_nombre = capitalizar_cada_palabra(remitente_nombre)
                logger.info(f'- REMITENTE NOMBRE: {remitente_nombre}')
                break
                
            # Cuit
            remitente_cuit = re.search(pat_cuit, bloque_de1)
            remitente_cuit = remitente_cuit.group(1).strip()
            logger.info(f'- REMITENTE CUIT: {remitente_cuit}')
            
            # Cuenta En...
            cuentaBanco_remitente = pat_cuenta_en.search(bloque_de1)
            cuentaBanco_remitente = cuentaBanco_remitente.group(1).strip()     
            logger.info(f'- CUENTA REMITENTE: {cuentaBanco_remitente}')
            
        # Bloque "Para" (Destinatario)
        destinatario_nombre = destinatario_cuit = destinatario_cbu = destinatario_cuentaBanco = ''
        bloque_para = pat_bloque_para.search(texto)
        if bloque_para:
            
            bloque_para1 = bloque_para.group(1).strip()
            # Nombre
            for l in bloque_para1.splitlines():
                
                data = l.strip()
                if re.match(r'(?i)^(cuit|cuil|cbu|cuenta\s+en|banco)\b', data):
                    continue
                
                destinatario_nombre = data
                destinatario_nombre = capitalizar_cada_palabra(destinatario_nombre)
                logger.info(f'- DESTINATARIO NOMBRE: {destinatario_nombre}')
                break
            
            # Cuit
            destinatario_cuit = re.search(pat_cuit, bloque_para1)
            destinatario_cuit = destinatario_cuit.group(1).strip()
            logger.info(f'- DESTINATARIO CUIT: {destinatario_cuit}')
            
            # CBU
            destinatario_cbu = re.search(pat_cbu, bloque_para1)
            destinatario_cbu = destinatario_cbu.group(1).strip()
            logger.info(f'- DESTINATARIO CBU: {destinatario_cbu}')
            
            # Cuenta Banco
            destinatario_cuentaBanco = re.search(pat_cuenta_en, bloque_para1)
            destinatario_cuentaBanco = destinatario_cuentaBanco.group(1).strip()
            logger.info(f'- DESTINATARIO CUENTA BANCO: {destinatario_cuentaBanco}')
        
        # Motivo
        motivo = pat_motivo.search(texto)
        motivo = motivo.group(1).strip()
        logger.info(f'- MOTIVO: {motivo}')
            
        # N° Operación
        nro_operacion = pat_nroop.search(texto)
        nro_operacion = nro_operacion.group(1).strip()
        logger.info(f'- N° OPERACIÓN: {nro_operacion}')
        
        
        # ==== MAPEO AL DICCIONARIO GLOBAL (campos finales para Sheets) ==== 
        datos_comprobante['Fecha'] = fecha
        datos_comprobante['Monto'] = monto
        datos_comprobante['Motivo'] = motivo
        datos_comprobante['NombreRemitente'] = remitente_nombre
        datos_comprobante['CuitRemitente'] = remitente_cuit
        datos_comprobante['CVU_Remitente'] = None
        datos_comprobante['NombreDestinatario'] = destinatario_nombre
        datos_comprobante['CuitDestinatario'] = destinatario_cuit
        datos_comprobante['BancoDestinatario'] = destinatario_cuentaBanco or '-'
        datos_comprobante['CBU_Destinatario'] = destinatario_cbu
        datos_comprobante['NroTransaccion'] = nro_operacion
        
        return datos_comprobante
    
    except Exception:
        logger.error('Error en OCR Galicia', exc_info=True)
        
        # Propagamos contexto claro
        raise
    
# ========================================
# ====== MANEJO DE MODO-SUPERVIELLE ======
# ========================================
# Detección de entidad en comprobantes Modo-Supervielle
def detectar_entidad_imageModoSupervielle(image_path, proporcion_alto=0.05):
    
    logger.info('[DETECCIÓN IMAGENES] INGRESANDO MODO-SUPERVIELLE')
    
    try:
        # Cargar imagen
        imagen = cv2.imread(image_path)
        alto, ancho = imagen.shape[:2]
        
        # ROI donde se espera el logo Modo-Supervielle
        top_frac  = 0.08                        # empieza ~3% desde arriba
        band_frac = max(0.05, proporcion_alto)    # alto de la banda (>=6%)

        y0 = int(alto * top_frac)
        y1 = y0 + int(alto * band_frac)           # ¡siempre > y0!
        x0 = int(ancho * 0.15)
        x1 = int(ancho * 0.90)

        # Clamp + debug
        y0, y1 = max(0,y0), min(alto,y1)
        x0, x1 = max(0,x0), min(ancho,x1)
        roi = imagen[y0:y1, x0:x1]
        
        # Guarda imagen de depuración con recuadro rojo del ROI
        base, ext = os.path.splitext(image_path)
        dbg = imagen.copy()
        cv2.rectangle(dbg, (x0, y0), (x1, y1), (0, 0, 255), 3)
        cv2.imwrite(f'{base}_debug_roi{ext}', dbg)
    
        # Preproceso para OCR
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        if max(gray.shape) < 1200:
            scale = 1200.0 / float(max(gray.shape))
            gray = cv2.resize(gray, (int(gray.shape[1]*scale), int(gray.shape[0]*scale)), interpolation=cv2.INTER_CUBIC)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        gray = clahe.apply(gray)
        gray = cv2.bilateralFilter(gray, d=7, sigmaColor=50, sigmaSpace=50)
        _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        if cv2.countNonZero(bw) < bw.size * 0.30:
            _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    

        # OCR (psm=6 para bloques, más tolerante que psm=7)
        cfg = r'--oem 3 --psm 6'
        raw = pytesseract.image_to_string(gray, lang='spa', config=cfg)
    
        # Normalización y chequeo tolerante
        texto = raw.upper()
        texto = (texto
                .replace('\xa0',' ')          # NBSP → espacio normal
                .replace("Á","A").replace("É","E").replace("Í","I").replace("Ó","O").replace("Ú","U")
                .replace("0","O"))
        texto = re.sub(r'[^A-Z ]', ' ', texto)   # deja solo letras/espacios
        entidad = re.sub(r'\s+', ' ', texto).strip()
        logger.info(f'[ENTIDAD MODO-SUPERVIELLE] =========== \n{entidad}')
        entidad = capitalizar_cada_palabra(entidad)
        logger.info(f'[ENTIDAD MODO-SUPERVIELLE2] =========== \n{entidad}')
        
        if entidad == 'Modo Supervielle':
            logger.info(f'[ENTIDAD MODO-SUPERVIELLE]3 =========== \n{entidad}')
            datos_comprobante['Entidad'] = entidad
            datos_comprobanteFinal = ocr_image_ModoSupervielle(image_path)
            
            logger.info(f'[DATOS MODO-SUPERVIELLE] -> {datos_comprobanteFinal}')
            return datos_comprobanteFinal
        
        else:
            # Señal para el caller principal: este detector no matchea
            raise ValueError(f'No es MODO-SUPERVIELLE (detectado: "{entidad or raw.strip()}")')
    
    except ValueError:
        raise
    except Exception as e:
        raise RuntimeError(f'Error al intentar detectar Modo-Supervielle: {e}')


# Extraer datos de comprobante Modo-Supervielle     
def ocr_image_ModoSupervielle(image_path):

    try:
        # Abrir imagen
        imagen1 = Image.open(image_path).convert('RGB')
        w, h = imagen1.size

        # Definir ROI para "Monto"
        x0_rel, y0_rel = 0.15, 0.27
        x1_rel, y1_rel = 0.80, 0.45

        # Convertir a coordenadas absolutas
        x0 = int(w * x0_rel)
        y0 = int(h * y0_rel)
        x1 = int(w * x1_rel)
        y1 = int(h * y1_rel)

        
        # Recortar ROI
        roi_imagen = imagen1.crop((x0, y0, x1, y1))

        # Definir ROI para comprobante entero
        x0_rel, y0_rel = 0.15, 0.0
        x1_rel, y1_rel = 0.95, 0.9

        # Convertir a coordenadas absolutas
        x0 = int(w * x0_rel)
        y0 = int(h * y0_rel)
        x1 = int(w * x1_rel)
        y1 = int(h * y1_rel)


        # Guarda imagen de depuración con recuadro rojo del ROI
        overlay = imagen1.copy()
        draw = ImageDraw.Draw(overlay)
        draw.rectangle([x0, y0, x1, y1], outline=(255, 0, 0), width=5)
        
        # 5) Recortar ROI
        roi = imagen1.crop((x0, y0, x1, y1))

        # 6) Guardar archivos para descarga si hace falta
        boxed_path = r"C:\Users\dispe\OneDrive\Documentos\Automatizar\Proyecto Coop. San Pablo\Comprobantes\Modo-Supervielle_ROI.jpg"
        overlay.save(boxed_path, quality=95)
        overlay.save(boxed_path, quality=95)

        
        cfg = "--oem 1 --psm 6 -c tessedit_char_blacklist=|~` -c preserve_interword_spaces=1"
        
        texto = pytesseract.image_to_string(roi, lang='spa', config=cfg)                

        # Para Montos
        cfg_monto = '--oem 1 --psm 7 -c tessedit_char_whitelist=0123456789.,$'
        monto_raw = pytesseract.image_to_string(roi_imagen, lang='eng', config=cfg)
        lineas_monto = [l.strip() for l in monto_raw.splitlines() if l.strip()]
        monto_valor = lineas_monto[-1]
        monto = normalizar_monto(monto_valor)
        logger.info(f'MONTO: {monto}')


        # ==== EXTRACCIÓN ====
        # Dividimos texto en líneas
        lineas = [l.strip() for l in texto.splitlines() if l.strip()]

        # Búsqueda de valores en función de etiquetas
        for i, linea in enumerate(lineas):
            if 'Pagaste a' in linea and i+1 < len(lineas):
                nombre_destinatario = lineas[i+1]
                datos_comprobante['NombreDestinatario'] = capitalizar_cada_palabra(nombre_destinatario)

            if 'Fecha y Hora' in linea and i+1 < len(lineas):
                fecha = lineas[i+1]
                datos_comprobante['Fecha'] = normalizar_fecha(fecha)

            if 'Comprobante de pago número' in linea and i+1 < len(lineas):
                datos_comprobante['NroTransaccion'] = lineas[i+1]

        if monto:
            datos_comprobante['Monto'] = monto

        return datos_comprobante

    except Exception:
        logger.error('Error en OCR Modo-Supervielle', exc_info=True)
        
        # Propagamos contexto claro
        raise

# ===============================
# ====== MANEJO DE BRUBANK ======
# ===============================
# Detección de entidad en comprobantes Brubank
def detectar_entidad_imageBrubank(image_path, proporcion_alto=0.01):

    logger.info('[DETECCIÓN IMAGENES] INGRESANDO BRUBANK')

    try:
        # Cargar imagen
        imagen = cv2.imread(image_path)
        alto, ancho = imagen.shape[:2]
        
        # ROI donde se espera el logo Brubank
        desp = int(alto*0.1)
        y0, y1 = int(alto*0.02) + desp, int(alto*max(0.1, proporcion_alto)) + desp
        x0, x1 = int(ancho*0.21), int(ancho*0.77)
        y0, y1 = max(0, y0), min(alto, y1)
        x0, x1 = max(0, x0), min(ancho, x1)
        roi = imagen[y0:y1, x0:x1]
        
        # Guarda imagen de depuración con recuadro rojo del ROI
        base, ext = os.path.splitext(image_path)
        dbg = imagen.copy()
        cv2.rectangle(dbg, (x0, y0), (x1, y1), (0, 0, 255), 3)
        cv2.imwrite(f'{base}_debug_roi{ext}', dbg)

        # Preproceso para OCR
        gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        if max(gray.shape) < 1200:
            scale = 1200.0 / float(max(gray.shape))
            gray = cv2.resize(gray, (int(gray.shape[1]*scale), int(gray.shape[0]*scale)), interpolation=cv2.INTER_CUBIC)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        gray = clahe.apply(gray)
        gray = cv2.bilateralFilter(gray, d=7, sigmaColor=50, sigmaSpace=50)
        _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        if cv2.countNonZero(bw) < bw.size * 0.30:
            _, bw = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

        # OCR (psm=6 para bloques, más tolerante que psm=7)
        cfg = r'--oem 3 --psm 6'
        raw = pytesseract.image_to_string(gray, lang='spa', config=cfg)

        # Normalización y chequeo tolerante
        texto = raw.upper()
        texto = texto.replace('\xa0', ' ')
        texto = re.sub(r'[^A-Z ]', ' ', texto)   # deja solo letras/espacios
        entidad = re.sub(r'\s+', ' ', texto).strip()
        entidad = capitalizar_cada_palabra(entidad)

        if entidad == 'Brubank':
            datos_comprobante['Entidad'] = entidad
            datos_comprobanteFinal = ocr_image_Brubank(image_path)
            
            logger.info(f'[DATOS BRUBANK] -> {datos_comprobanteFinal}')
            return datos_comprobanteFinal

    except ValueError:
        raise
    except Exception as e:
        raise RuntimeError(f'Error al intentar detectar Brubank: {e}')



# Extraer datos de comprobante Modo-Supervielle  
def ocr_image_Brubank(image_path):

    try:    
        # Abrir imagen
        imagen = cv2.imread(image_path)
        alto, ancho = imagen.shape[:2]

        # Configuración general de OCR
        cfg = "--oem 1 --psm 6 -c tessedit_char_blacklist=|~` -c preserve_interword_spaces=1"


        # ==== "MONTO" ====
        # Definir ROI para "monto"
        x0, y0 = int(ancho * 0.15), int(alto * 0.27)
        x1, y1 = int(ancho * 0.80), int(alto * 0.45)

        # Ajustes
        margen = 90        # achica el ROI
        despl_x, despl_y = 220, 180   # mueve a la derecha y abajo

        # Aplicar margen
        x0, y0 = x0 + margen, y0 + margen
        x1, y1 = x1 - margen, y1 - margen

        # Aplicar desplazamiento
        x0, x1 = x0 + despl_x, x1 + despl_x
        y0, y1 = y0 + despl_y, y1 + despl_y

        # Recortar ROI
        roi_monto = imagen[y0:y1, x0:x1]

        # Configuración para "Monto"
        cfg_monto = '--oem 1 --psm 7 -c tessedit_char_whitelist=0123456789.,$'
        monto_raw = pytesseract.image_to_string(roi_monto, lang='eng', config=cfg_monto)
        lineas_monto = [l.strip() for l in monto_raw.splitlines() if l.strip()]
        monto_valor = lineas_monto[-1]
        monto = normalizar_monto(monto_valor)
        logger.info(f'MONTO: {monto}')


        # ==== "TITULO (DESTINATARIO)" ====
        logger.info(f'Intentando leer "Destinatario" ---- BRUBANK')
        # ROI para "Título"
        x0, y0 = int(ancho * 0.36), int(alto * 0.25)
        x1, y1 = int(ancho * 0.91), int(alto * 0.33)
        logger.info(f'Intentando leer "Destinatario" ---- BRUBANK2')
        roi_destinatario = imagen[y0:y1, x0:x1]
        destinatario = pytesseract.image_to_string(roi_destinatario, lang="spa", config=cfg).strip()
        logger.info(f'Intentando leer "Destinatario" ---- BRUBANK3')
        destinatario = capitalizar_cada_palabra(destinatario)
        logger.info(f'DESTINATARIO: {destinatario}')
        

        # ==== "FECHA" ====
        # ROI para "Fecha"
        x0, y0 = int(ancho * 0.37), int(alto * 0.34)
        x1, y1 = int(ancho * 0.92), int(alto * 0.42)
        roi_fecha = imagen[y0:y1, x0:x1]
        fecha = pytesseract.image_to_string(roi_fecha, lang='eng', config=cfg).strip()
        fecha = normalizar_fecha(fecha)
        logger.info(f'FECHA: {fecha}')

        
        
        # ==== "NRO. TRANSACCIÓN" ====
        # ROI para "Nro. Transacción"
        x0, y0 = int(ancho * 0.37), int(alto * 0.54)
        x1, y1 = int(ancho * 0.92), int(alto * 0.62)
        roi_nroTransaccion = imagen[y0:y1, x0:x1]
        nro_transaccion = pytesseract.image_to_string(roi_nroTransaccion, lang='eng', config=cfg).strip()


        # Guarda imagen de depuración con recuadro rojo del ROI
        # base, ext = os.path.splitext(image_path)
        # dbg = imagen.copy()
        # cv2.rectangle(dbg, (x0, y0), (x1, y1), (0, 0, 255), 3)
        # cv2.imwrite(f'{base}_debug_roi{ext}', dbg)


        # ==== MAPEO AL DICCIONARIO GLOBAL (campos finales para Sheets) ==== 
        datos_comprobante['Fecha'] = fecha
        datos_comprobante['Monto'] = monto
        datos_comprobante['NombreDestinatario'] = destinatario
        datos_comprobante['NroTransaccion'] = nro_transaccion

        return datos_comprobante

    except Exception:
        logger.error('Error en OCR Brubank', exc_info=True)
        
        # Propagamos contexto claro
        raise
        
        



    



# ==== FUNCIONES UTILIDADES ====
def normalizar_fecha(fecha: str) -> str:
    """
    Devuelve 'dd/mm/yyyy HH:MM' desde:
      - dd/mm/yy(yy) HH:MM[:SS] [hs]
      - dd/mm/yy(yy) - HH:MM
      - [opcional dia_semana,] dd de <mes> de yy(yy) [a las] HH:MM[:SS] [hs]
        (también sin día de semana: '08 de septiembre de 2025 a las 16:17 hs')
    """
    import re
    print(f'[NORM. FECHA] Fecha: {fecha}')
    if not fecha:
        raise ValueError('"normalizar_fecha": texto vacío')

    # Normalización base
    s = fecha.replace("\xa0", " ").strip().lower()
    s = re.sub(r"\s+", " ", s)
    s = s.replace("–", "-").replace("—", "-")
    s = re.sub(r"\balas\b", " a las ", s)   # 'alas' -> 'a las'
    s = re.sub(r"\s*-\s*", " ", s)          # quitar guión entre fecha y hora si aparece

    # 1) Formato numérico: dd/mm/yy(yy) HH:MM[:SS] [hs]
    m_num = re.search(
        r'^\s*(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\s*(?:a\s*las\s*)?'
        r'(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(?:hs\.?)?\s*$',
        s, flags=re.IGNORECASE
    )
    if m_num:
        d_str, m_str, y_str, hh_str, mm_str, _ss = m_num.groups()
        d, m = int(d_str), int(m_str)
        y = 2000 + int(y_str) if len(y_str) == 2 else int(y_str)
        hh, mm = int(hh_str), int(mm_str)
        return f"{d:02d}/{m:02d}/{y} {hh:02d}:{mm:02d}"

    # 2) Texto con mes, con o sin día de semana, con/ sin 'a las' y 'hs'
    meses_dict = {
        "enero":"01","febrero":"02","marzo":"03","abril":"04","mayo":"05","junio":"06",
        "julio":"07","agosto":"08","septiembre":"09","setiembre":"09",
        "octubre":"10","noviembre":"11","diciembre":"12"
    }
    m_txt = re.search(
        r'^\s*(?:(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo),?\s*)?'  # día de semana opcional
        r'(\d{1,2})\s+de\s+([a-záéíóú]+)\s+de\s+(\d{2,4})\s*'                           # día, mes texto, año
        r'(?:a\s*las\s+)?'                                                               # 'a las' opcional
        r'(\d{1,2}):(\d{2})(?::(\d{2}))?\s*'                                            # hora:min[:seg] opcional
        r'(?:hs\.?)?\s*$',                                                               # 'hs' opcional
        s, flags=re.IGNORECASE
    )
    if m_txt:
        dia_str, mes_txt, y_str, hh_str, mm_str, _ss = m_txt.groups()
        dia = int(dia_str)
        mes = meses_dict.get(mes_txt)
        if not mes:
            raise ValueError(f'normalizar_fecha: mes no reconocido "{mes_txt}" en OCR="{fecha}"')
        y = 2000 + int(y_str) if len(y_str) == 2 else int(y_str)
        hh, mm = int(hh_str), int(mm_str)
        return f"{dia:02d}/{mes}/{y} {hh:02d}:{mm:02d}"

    # Nada coincidió
    raise ValueError(f'normalizar_fecha: no coincide ningún patrón. OCR="{fecha}"')


def normalizar_monto(monto : str):
    """
    Limpia y convierte a float un monto con separadores “latinos”.
    - Borra '$' y espacios.
    - Si trae miles '.' y decimales ',' → transforma a formato float estándar.
    """
    monto1 = monto.replace('$', '').strip()
    
    if ',' in monto1 and '.' in monto1:
        monto1 = monto1.replace('.', '').replace(',', '.')
    else:
        monto1 = monto1.replace('.', '')
    
    return float(monto1)


def capitalizar_cada_palabra(texto: str) -> str:
    """Primera letra de CADA palabra en mayúscula (title case sencillo)."""
    import re
    if not texto:
        return texto
    t = texto.replace("\xa0", " ").strip().lower()
    return re.sub(r"(\b\w)(\w*)", lambda m: m.group(1).upper() + m.group(2), t)


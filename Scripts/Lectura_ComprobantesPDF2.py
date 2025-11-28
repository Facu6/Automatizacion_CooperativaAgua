import numpy as np
import re, pdfplumber, fitz, cv2, pytesseract, traceback, os, logging


# === CONFIGURACIÓN DE LOGGER ===
logger = logging.getLogger('[COMPROBANTES PDF]')

# Logger Mercado Pago
logger_mpDeteccionExtraccion = logging.getLogger('[PDF].[DETECCIÓN-EXTRACCIÓN].[MERCADO PAGO]')

# Logger Ualá
logger_ualaDeteccionExtraccion = logging.getLogger('[PDF].[DETECCIÓN-EXTRACCIÓN].[UALÁ]')



# === CATÁLOGO DE "IDENTIDADES" POSIBLES DETECTABLES EN EL PDF ===
# Clave = nombre amigable; Valor = regex para buscar en el texto del PDF
entidades = {
    'Mercado Pago' : r'\bMercado\s+Pago\b',
    'BBVA' : r'\bBBVA\b',
    'Naranja X' : r'\bNaranja\s+X\b',
    'Galicia Más' : r'\bGalicia\s*M[áa]s\b',
    'Ualá' : r'\bUal[áa]\b'
}


# === DICCIONARIO GLOBAL DONDE SE ACUMULAN DATOS EXTRAÍDOS ===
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


# === CREACIÓN DE CLASES PARA MANEJO DE ERRORES ===
class SeleccionEntidadError(Exception):
    """No se pudo determinar la entidad del comprobante (se probaron todas)."""

class ExtraccionEntidadError(Exception):
    """Se detectó la entidad pero falló la extracción de campos concretos."""

class UnsupportedComprobanteError(Exception):
    """Tipo o extensión de comprobante no soportado para este módulo."""




# =============================================================
# ====== FUNCIÓN PARA CENTRALIZAR MANEJO DE COMPROBANTES ======
# =============================================================
def seleccionar_deteccion_pdf(pdf_path):

    motivos_no_formato = []
    first_err = None

    try:
        # == MERCADO PAGO ==
        try: 
            entidad_mp = detectar_entidad_pdfMP(pdf_path)
            if entidad_mp == 'Mercado Pago':
                logger_mpDeteccionExtraccion.info(f'Entidad detectada: {entidad_mp}')
                datos = ocr_pdf_MP(pdf_path)
                logger_mpDeteccionExtraccion.info('Extracción de datos Mercado Pago completada.')
                return datos
        except Exception as e:
            logger_mpDeteccionExtraccion.exception('Error durante detección o extracción de Mercado Pago.')
            raise ExtraccionEntidadError('Falla en extracción Mercado Pago') from e


        # == UALÁ ==
        try: 
            entidad_uala = detectar_entidad_pdfUala(pdf_path)
            if entidad_uala == 'Ualá':
                logger_ualaDeteccionExtraccion.info(f'Entidad detectada: {entidad_uala}')
                datos = ocr_pdf_Uala(pdf_path)
                logger_ualaDeteccionExtraccion.info('Extracción de datos Ualá completada.')                
                return datos
        except Exception as e:
            logger_ualaDeteccionExtraccion.exception('Error durante detección o extracción de Ualá.')
            raise ExtraccionEntidadError('Falla en extracción Ualá') from e


        # === Si ninguna entidad coincidió ===
        logger.error('Nos e pudo determinar la entidad del comprobante.')
        raise SeleccionEntidadError('No se pudo determinar la entidad del comprobante.')

    except (SeleccionEntidadError, ExtraccionEntidadError):
        # Ya se registró la excepción detallada arriba, re-lanzamos para explotar en main
        raise
    except Exception as e:
        logger.exception("Error inesperado en seleccionar_deteccion_pdf")
        raise



# ====================================
# ====== MANEJO DE MERCADO PAGO ======
# ====================================
# Detección de entidad en comprobantes MERCADO PAGO
def detectar_entidad_pdfMP(pdf_path):

    """
    Intenta identificar la “entidad” del comprobante dentro del PDF.
    - Si el PDF tiene texto embebido, busca directamente con regex.
    - Si no (imagen raster), rasteriza y hace OCR del encabezado (header).
    - Si identifica Mercado Pago, deriva a lectura específica del formato.
    """
    try:
        # Se abre el PDF y se extrae el texto de la 1° página (si existe texto embebido)
        with fitz.open(pdf_path) as pdf:
            texto = pdf[0].get_text('text')
        
        # Caso 1: PDF “con texto” → buscar entidad por regex en texto completo
        if texto:
            for entidad, patron in entidades.items():
                if re.search(patron, texto, flags=re.IGNORECASE):
                    return entidad
                    break
                    
        # Caso 2: PDF “sin texto” → tratar como imagen (OCR en zona de encabezado)
        else:
            img = renderizar_bgr(pdf_path)
            img_alto, img_ancho = img.shape[:2]
            header = img[0:int(img_alto*header_ratio), :]        # recorte superior (porción del alto)
            
            texto_header = ocr_texto(header)   
            for entidad, patron in entidades.items():
                if re.search(patron, texto_header, flags=re.IGNORECASE):
                    entidad = capitalizar_cada_palabra(entidad)
                    return entidad
                    break
                 
        return None
            
    except Exception:
        logger_mpDeteccionExtraccion.debug(f'Error detectando entidad Mercado pago', exc_info=True)
        return None


# Extraer datos de comprobante MERCADO PAGO
def ocr_pdf_MP(pdf_path):

    """
    Extrae campos de un comprobante de Mercado Pago en formato PDF.
    - Lee todas las páginas con pdfplumber y concatena su texto.
    - Usa regex para capturar cada dato (fecha, monto, motivo, etc.).
    - Asigna los resultados en el dict global `datos_comprobante`.
    """
    try:
        with pdfplumber.open(pdf_path) as pdf:
            texto = '\n'.join((p.extract_text()) for p in pdf.pages)  # concatena texto de todas las páginas
            
        # ===== CAPTURAS PRINCIPALES =====
        
        # == Fecha ==
        # Busca una línea que comience con día de la semana y toma la línea completa.
        fecha_line = re.search(f'^(?:Lunes|Martes|Mi[eé]rcoles|Jueves|Viernes|S[aá]bado|Domingo).+$', texto, re.IGNORECASE | re.MULTILINE)    
        fecha = normalizar_fecha(fecha_line.group(0))
        logger_mpDeteccionExtraccion.info(f'FECHA: {fecha}')
        
        # == Monto ==
        # Captura una línea que contenga solo el monto (con o sin $) y convierte a float.
        monto_line = re.search(r'^\s*\$?\s*([\d\.\,]+)\s*$', texto, re.MULTILINE)
        monto_line1 = monto_line.group(1).strip()
        monto = normalizar_monto(monto_line1) 
        logger_mpDeteccionExtraccion.info(f'MONTO: {monto}')
        
        # == Motivo ==
        # Toma el texto después de "Motivo:"
        motivo_line = re.search(r'Motivo:\s*(.+)', texto, re.IGNORECASE)
        motivo = motivo_line.group(1).strip()
        motivo = capitalizar_cada_palabra(motivo)
        logger_mpDeteccionExtraccion.info(f'MOTIVO: {motivo}')
        
        # == N° Transacción ==
        # Busca "Número de operación ..." y captura los dígitos que siguen.
        nro_transaccion_line = re.search(r'N[úu]mero\s+de\s+operaci[óo]n.*?(\d+)', texto, re.IGNORECASE | re.DOTALL)
        nro_transaccion = nro_transaccion_line.group(1).strip()
        logger_mpDeteccionExtraccion.info(f'N° TRANSACCIÓN: {nro_transaccion}')
        
        
        # ==== Bloque Info Remitente ====
        
        # == Nombre Remitente ==
        # Captura la línea inmediatamente posterior a "De"
        nombre_remitente_line = re.search(r'\bDe\b\s*\n([^\n]+)', texto, re.IGNORECASE)
        nombre_remitente = nombre_remitente_line.group(1).strip()
        nombre_remitente = capitalizar_cada_palabra(nombre_remitente)
        logger_mpDeteccionExtraccion.info(f'REMITENTE: {nombre_remitente}')
        
        # == CUIT Remitente ==
        cuit_remitente_line = re.search(r'CUIT/CUIL:\s*([\d\-]+)', texto, re.IGNORECASE)
        cuit_remitente = cuit_remitente_line.group(1).strip()
        logger_mpDeteccionExtraccion.info(f'CUIT REMITENTE: {cuit_remitente}')
        
        # == CVU Remitente ==
        # Toma todo lo que sigue a "De" y busca "CVU:" dentro de ese segmento.
        after_de = texto.split('De', 1)[1] if 'De' in texto else texto
        cvu_remitente_line = re.search(r'CVU:\s*(\d+)', after_de, re.IGNORECASE)
        cvu_remitente = cvu_remitente_line.group(1).strip()
        logger_mpDeteccionExtraccion.info(f'CVU REMITENTE: {cvu_remitente}')
        
        
        # ==== Bloque Info Destinatario ====
        
        # == Nombre Destinatario ==
        # Similar a “De”, pero con “Para”
        nombre_destinatario_line = re.search(r'\bPara\b\s*\n([^\n]+)', texto, re.IGNORECASE)
        nombre_destinatario = nombre_destinatario_line.group(1).strip()
        nombre_destinatario = capitalizar_cada_palabra(nombre_destinatario)
        logger_mpDeteccionExtraccion.info(f'DESTINATARIO {nombre_destinatario}')
        
        # == CUIT Destinatario ==
        # Busca CUIT dentro del segmento posterior a “Para”
        after_para = texto.split('Para', 1)[1] if 'Para' in texto else texto
        cuit_destinatario_line = re.search(r'CUIT/CUIL:\s*([\d\-]+)', after_para, re.IGNORECASE)
        cuit_destinatario = cuit_destinatario_line.group(1).strip()
        logger_mpDeteccionExtraccion.info(f'CUIT DESTINATARIO: {cuit_destinatario}')
        
        # == CVU Destinatario ==
        cvu_destinatario_line = re.search(r'CVU:\s*(\d+)', after_para, re.IGNORECASE)
        cvu_destinatario = cvu_destinatario_line.group(1).strip()
        logger_mpDeteccionExtraccion.info(f'CVU DESTINATARIO: {cvu_destinatario}')
        
        
        # ===== Asignación al diccionario global =====
        datos_comprobante['Fecha'] = fecha
        datos_comprobante['NroTransaccion'] = nro_transaccion
        datos_comprobante['Monto'] = monto
        datos_comprobante['Motivo'] = motivo
        datos_comprobante['NombreRemitente'] = nombre_remitente
        datos_comprobante['CuitRemitente'] = cuit_remitente
        datos_comprobante['CBU_Remitente'] = cvu_remitente
        datos_comprobante['NombreDestinatario'] = nombre_destinatario
        datos_comprobante['CuitDestinatario'] = cuit_destinatario
        datos_comprobante['CBU_Destinatario'] = cvu_destinatario
        
        return datos_comprobante

    except ExtraccionEntidadError: 
        raise
    except Exception as e:
        logger_mpDeteccionExtraccion.exception('Falló extracción datos Mercado Pago.')
        raise ExtraccionEntidadError(f'Mercado Pago: Falló extracción') from e



# ============================
# ====== MANEJO DE UALÁ ======
# ============================
# Detección de entidad en comprobantes UALÁ
def detectar_entidad_pdfUala(pdf_path, proporcion_alto=0.08, zoom=2.0):
    
    try:
        doc = fitz.open(pdf_path)
        page = doc.load_page(0)
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom))
        
        # 2) Convertir Pixmap -> ndarray RGB y luego a BGR
        img = np.frombuffer(pix.samples, dtype=np.uint8)
        # Forma segura de reshaping según canales (pix.n puede ser 1, 3 o 4)
        if pix.n == 1:
            img = img.reshape(pix.height, pix.width)
            image_bgr = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        elif pix.n == 3:
            img = img.reshape(pix.height, pix.width, 3)      # RGB
            image_bgr = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
        elif pix.n == 4:
            img = img.reshape(pix.height, pix.width, 4)      # RGBA
            image_bgr = cv2.cvtColor(img, cv2.COLOR_RGBA2BGR)
        else:
            raise ValueError(f"Formato de pixmap no soportado: pix.n={pix.n}")
        
        # 3) Calcular ROI del "título/encabezado"
        alto, ancho = image_bgr.shape[:2]
        y0 = int(alto * 0.09)
        y1 = int(alto * max(0.15, proporcion_alto))
        x0 = int(ancho * 0.05)
        x1 = int(ancho * 0.21)

        # Clamp a límites válidos
        y0, y1 = max(0, y0), min(alto, y1)
        x0, x1 = max(0, x0), min(ancho, x1)

        roi_titulo = image_bgr[y0:y1, x0:x1]

        # 4) Guardar imagen de depuración con el recuadro rojo
        base, _ = os.path.splitext(pdf_path)
        dbg = image_bgr.copy()
        cv2.rectangle(dbg, (x0, y0), (x1, y1), (0, 0, 255), 3)
        dbg_path = f"{base}_debug_roi.png"         # uso PNG para evitar compresión con pérdida
        cv2.imwrite(dbg_path, dbg)
        
        # Preproceso para OCR
        gray = cv2.cvtColor(roi_titulo, cv2.COLOR_BGR2GRAY)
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
        entidad = re.sub(r'\s+', ' ', texto).strip()
        entidad = capitalizar_cada_palabra(entidad)

        if entidad:
            return entidad

        else:
            return None

    except Exception:
        logger_ualaDeteccionExtraccion.debug('Error en detectar entidad Ualá', exc_info=True)
        return None
        


# Extraer datos de comprobante UALÁ
def ocr_pdf_Uala(pdf_path):
    
    try:
        # ==== Rasteriza página del "pdf" ====
        doc = fitz.open(pdf_path)
        page = doc.load_page(0)
        pix = page.get_pixmap(matrix=fitz.Matrix(2,2))
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)

        
        if pix.n == 1:
            imagen = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        elif pix.n == 3:
            imagen = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)    
        elif pix.n == 4:
            imagen = cv2.cvtColor(img, cv2.COLOR_RGBA2BGR)
        else:
            imagen = img
        
        alto, ancho = imagen.shape[:2]
        
        
        # ==== Config OCR y utilidades simples ====
        # General: preserva espacios, ignora símbolos raros
        cfg = "--oem 1 --psm 6 -c tessedit_char_blacklist=|~`' -c preserve_interword_spaces=1"
        
        # Monto: números y separadores
        cfg_num = '--oem 1 --psm 7 -c tessedit_char_whitelist=0123456789.,$'
        
        # Texto simple en una línea
        cfg_line = '--oem 1 --psm 7'
        
        
        # ==== FECHA Y HORA ====
        x0, y0 = int(ancho * 0.655), int(alto * 0.22)
        x1, y1 = int(ancho * 0.945), int(alto * 0.30)
        roi_fecha = imagen[y0:y1, x0:x1]

        # OCR: español y línea única
        cfg_fecha = "--oem 1 --psm 7 -c preserve_interword_spaces=1"
        fecha_ocr = pytesseract.image_to_string(roi_fecha, lang='spa', config=cfg_fecha).strip()
        # Limpiezas típicas OCR
        fecha_ocr = fecha_ocr.replace("\xa0", " ")
        fecha_ocr = re.sub(r"\s+", " ", fecha_ocr)
        fecha_ocr = re.sub(r"\balas\b", " a las ", fecha_ocr, flags=re.IGNORECASE)
        fecha = normalizar_fecha(fecha_ocr)
        logger_ualaDeteccionExtraccion.info(f'FECHA: {fecha}')
        

        # ==== MONTO ====
        x0, y0 = int(ancho * 0.655), int(alto * 0.31)
        x1, y1 = int(ancho * 0.945), int(alto * 0.39)
        roi_monto = imagen[y0:y1, x0:x1]
        monto = pytesseract.image_to_string(roi_monto, lang='eng', config=cfg).strip()
        monto = normalizar_monto(monto)
        logger_ualaDeteccionExtraccion.info(f'MONTO: {monto}')


        # ==== CUENTA DESTINO (DESTINATARIO) ====
        x0, y0 = int(ancho * 0.655), int(alto * 0.39)
        x1, y1 = int(ancho * 0.945), int(alto * 0.47)
        roi_destinatario = imagen[y0:y1, x0:x1]
        destinatario = pytesseract.image_to_string(roi_destinatario, lang="spa", config=cfg).strip()
        destinatario = capitalizar_cada_palabra(destinatario)
        logger_ualaDeteccionExtraccion.info(f'DESTINATARIO: {destinatario}')

        # ==== CBU DESTINO ====
        x0, y0 = int(ancho * 0.575), int(alto * 0.49)
        x1, y1 = int(ancho * 0.945), int(alto * 0.57)
        roi_cbuDestinatario = imagen[y0:y1, x0:x1]
        cbu_destinatario = pytesseract.image_to_string(roi_cbuDestinatario, lang="spa", config=cfg).strip()
        logger_ualaDeteccionExtraccion.info(f'CBU DESTINATARIO: {cbu_destinatario}')

        # ==== CUIT DESTINO ====
        x0, y0 = int(ancho * 0.655), int(alto * 0.59)
        x1, y1 = int(ancho * 0.945), int(alto * 0.67)
        roi_cuitDestinatario = imagen[y0:y1, x0:x1]
        cuit_destinatario = pytesseract.image_to_string(roi_cuitDestinatario, lang="spa", config=cfg).strip()
        logger_ualaDeteccionExtraccion.info(f'CUIT DESTINATARIO: {cuit_destinatario}')

        # ==== NOMBRE REMITENTE ====
        x0, y0 = int(ancho * 0.575), int(alto * 0.69)
        x1, y1 = int(ancho * 0.945), int(alto * 0.77)
        roi_nombreRemitente = imagen[y0:y1, x0:x1]
        nombre_remitente = pytesseract.image_to_string(roi_nombreRemitente, lang="spa", config=cfg).strip()
        nombre_remitente = capitalizar_cada_palabra(nombre_remitente)
        logger_ualaDeteccionExtraccion.info(f'REMITENTE: {nombre_remitente}')

        # ==== ID OPERACIÓN ====
        x0, y0 = int(ancho * 0.545), int(alto * 0.89)
        x1, y1 = int(ancho * 0.945), int(alto * 0.97)
        roi_idOperacion = imagen[y0:y1, x0:x1]
        id_operacion = pytesseract.image_to_string(roi_idOperacion, lang="spa", config=cfg).strip()
        logger_ualaDeteccionExtraccion.info(f'ID OPERACIÓN: {id_operacion}')

        # Guarda imagen de depuración con recuadro rojo del ROI
        # base, _ = os.path.splitext(pdf_path)
        # dbg = imagen.copy()
        # cv2.rectangle(dbg, (x0, y0), (x1, y1), (0, 0, 255), 3)
        # dbg_path = f"{base}_debug_roi.png"         # uso PNG para evitar compresión con pérdida
        # cv2.imwrite(dbg_path, dbg)


        # ==== MAPEO AL DICCIONARIO GLOBAL (campos finales para Sheets) ==== 
        datos_comprobante['Fecha'] = fecha
        datos_comprobante['Monto'] = monto
        datos_comprobante['NombreDestinatario'] = destinatario
        datos_comprobante['CBU_Destinatario'] = cbu_destinatario
        datos_comprobante['CuitDestinatario'] = cuit_destinatario
        datos_comprobante['NombreRemitente'] = nombre_remitente
        datos_comprobante['NroTransaccion'] = id_operacion

        return datos_comprobante

    except ExtraccionEntidadError:
        raise
    except Exception as e:
        logger_mpDeteccionExtraccion.exception('Falló extracción datos Ualá.')
        raise ExtraccionEntidadError(f'Ualá: Falló extracción') from e

        


# ==== FUNCIONES UTILIDADES ====
def normalizar_fecha(fecha: str) -> str:
    """
    Convierte a 'dd/mm/yyyy HH:MM' los formatos:
      - dd/mm/yyyy HH:MM[:SS] [hs]
      - dd/mm/yy [-|–|—] HH:MM [hs]
      - ... con 'alas' / 'a las' mezclado
      - 'lunes, 08 de septiembre de 2025 a las 16:17'
    """
    import re
    print(f'[NORM. FECHA] Fecha: {fecha}')

    if not fecha:
        raise ValueError('"normalizar_fecha" : texto vacío')

    # Normalización base
    s = fecha.replace("\xa0", " ").strip().lower()
    s = re.sub(r"\s+", " ", s)
    s = s.replace("–", "-").replace("—", "-")          # guiones largos → '-'
    s = re.sub(r"\balas\b", " a las ", s)              # 'alas' -> 'a las'
    s = re.sub(r"\s*-\s*", " ", s)                     # quitar '-' entre fecha y hora si aparece

    # 1) NUMÉRICO: dd/mm/yy(yy) HH:MM[:SS] [hs]
    #    También tolera 'a las' opcional.
    m_num = re.search(
        r'^\s*(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\s*(?:a\s*las\s*)?'
        r'(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(?:hs\.?)?\s*$',
        s, flags=re.IGNORECASE
    )
    if m_num:
        d_str, m_str, y_str, hh_str, mm_str, _ss = m_num.groups()
        d = int(d_str); m = int(m_str)
        # año 2 ó 4 dígitos
        if len(y_str) == 2:
            y = 2000 + int(y_str)   # regla simple: '25' -> 2025
        else:
            y = int(y_str)
        hh = int(hh_str); mm = int(mm_str)
        return f"{d:02d}/{m:02d}/{y} {hh:02d}:{mm:02d}"

    # 2) TEXTO: 'lunes, 08 de septiembre de 2025 a las 16:17'
    meses_dict = {
        "enero":"01","febrero":"02","marzo":"03","abril":"04","mayo":"05","junio":"06",
        "julio":"07","agosto":"08","septiembre":"09","setiembre":"09",
        "octubre":"10","noviembre":"11","diciembre":"12"
    }
    m_txt = re.search(
        r'(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo),?\s*'
        r'(\d{1,2})\s+de\s+([a-záéíóú]+)\s+de\s+(\d{4})\s+a\s+las\s+(\d{1,2}):(\d{2})',
        s, flags=re.IGNORECASE
    )
    if m_txt:
        dia_txt, mes_txt, anio_txt, hora_txt, minuto_txt = m_txt.groups()
        mes = meses_dict.get(mes_txt)
        if not mes:
            raise ValueError(f'normalizar_fecha: mes no reconocido "{mes_txt}" en OCR="{fecha}"')
        return f'{int(dia_txt):02d}/{mes}/{anio_txt} {int(hora_txt):02d}:{int(minuto_txt):02d}'

    # Si nada matchea, dar contexto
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



def renderizar_bgr(pdf_path, dpi:int = 200):
    """
    Abre el PDF y rasteriza la primera página a una imagen BGR (para OpenCV).
    - dpi: resolución de rasterización (impacta nitidez y tiempo).
    """
    with fitz.open(pdf_path) as pdf:
        page = pdf[0]                                 # toma la 1° página
        pix = page.get_pixmap(dpi=dpi, alpha=False)   # genera mapa de píxeles
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
        return cv2.cvtColor(img, cv2.COLOR_RGB2BGR)   # convierte RGB -> BGR (convención OpenCV)
    

def ocr_texto(img_bgr:np.ndarray):
    """
    Preprocesa la imagen y ejecuta OCR (pytesseract) devolviendo texto.
    - Escala si la imagen es chica (mejor OCR).
    - Reduce ruido y aplica umbral adaptativo en blanco/negro.
    """
    gray = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2GRAY)
    img_alto, img_ancho = gray.shape
    
    # Escalado mínimo a 1600px del lado mayor para “ayudar” a Tesseract
    if max(img_alto, img_ancho) < 1600:
        scale = 1600 / float(max(img_alto, img_ancho))
        gray = cv2.resize(gray, (int(img_ancho * scale), int(img_alto * scale)), interpolation=cv2.INTER_CUBIC)
        
    reducir_ruido = cv2.medianBlur(gray, 3)  # filtro mediana: limpia pequeños artefactos
    umbral_blancoNegoro = cv2.adaptiveThreshold(
        reducir_ruido, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 35, 11
    )  # binarización adaptativa
    
    cfg = r'--oem 3 --psm 6'                 # OCR en modo “bloques” (psm 6)
    texto = pytesseract.image_to_string(umbral_blancoNegoro, lang='spa', config=cfg)
    return texto


        
#ocr_pdf_Uala(r"C:\Users\dispe\OneDrive\Documentos\Automatizar\Proyecto Coop. San Pablo\Comprobantes\Uala.pdf")
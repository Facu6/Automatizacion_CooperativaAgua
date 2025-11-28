import numpy as np
import re, pdfplumber, fitz, cv2, pytesseract, traceback, os


# ====== Catálogo de "identidades" posibles detectables en el PDF ======
# Clave = nombre amigable; Valor = regex para buscar en el texto del PDF
entidades = {
    'Mercado Pago' : r'\bMercado\s+Pago\b',
    'BBVA' : r'\bBBVA\b',
    'Naranja X' : r'\bNaranja\s+X\b',
    'Galicia Más' : r'\bGalicia\s*M[áa]s\b',
    'Ualá' : r'\bUal[áa]\b'
}


# ====== Diccionario global donde se acumulan los datos extraídos ======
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




# ===== SI SE RECIBE UN PDF CON IMAGEN RASTERIZADA SE APLICAN LAS SIGUIENTE FUNCIONES =====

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

# ======================================================================================================


# ==== DETECTAR IDENTIDADES ====

def detectar_identidad_pdf(pdf_path, header_ratio:float=0.18):  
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
            print(f'TEXTO 1: {texto}')
        
        # Caso 1: PDF “con texto” → buscar entidad por regex en texto completo
        if texto:
            for entidad, patron in entidades.items():
                if re.search(patron, texto, flags=re.IGNORECASE):
                    print(entidad)
                    break
                    
        # Caso 2: PDF “sin texto” → tratar como imagen (OCR en zona de encabezado)
        else:
            img = renderizar_bgr(pdf_path)
            img_alto, img_ancho = img.shape[:2]
            header = img[0:int(img_alto*header_ratio), :]        # recorte superior (porción del alto)
            
            texto_header = ocr_texto(header)   
            print(f'TEXTO 2: {texto_header}') # OCR solo del header
            for entidad, patron in entidades.items():
                if re.search(patron, texto_header, flags=re.IGNORECASE):
                    print(f'ENTIDAD: {entidad}')
                    return entidad
                    break
                    
        # Si la entidad detectada es Mercado Pago, ejecutar su lector específico
        if entidad == 'Mercado Pago':
            datos_comprobante['Entidad'] = entidad
            datos_comprobanteFinal = leer_pdf_MP(pdf_path)
            print(datos_comprobanteFinal)
            return datos_comprobanteFinal
            
    except Exception as e:
        # Log de error con traza completa (útil para depurar formato inesperado)
        print(f'[COMPROBANTES PDF - "Detectar Identidad"] Error al detectar identidad de comprobante: {traceback.format_exc()} \n =====================')

# ======================================================================================================




def leer_pdf_MP(pdf_path):
    """
    Extrae campos de un comprobante de Mercado Pago en formato PDF.
    - Lee todas las páginas con pdfplumber y concatena su texto.
    - Usa regex para capturar cada dato (fecha, monto, motivo, etc.).
    - Asigna los resultados en el dict global `datos_comprobante`.
    """
    with pdfplumber.open(pdf_path) as pdf:
        texto = '\n'.join((p.extract_text()) for p in pdf.pages)  # concatena texto de todas las páginas
        
    # ===== CAPTURAS PRINCIPALES =====
    
    # == Fecha ==
    # Busca una línea que comience con día de la semana y toma la línea completa.
    fecha_line = re.search(f'^(?:Lunes|Martes|Mi[eé]rcoles|Jueves|Viernes|S[aá]bado|Domingo).+$', texto, re.IGNORECASE | re.MULTILINE)    
    fecha = normalizar_fecha(fecha_line.group(0))
    print(f'[Leer PDF] Retorna fecha ---> {fecha}')
    
    # == Monto ==
    # Captura una línea que contenga solo el monto (con o sin $) y convierte a float.
    monto_line = re.search(r'^\s*\$?\s*([\d\.\,]+)\s*$', texto, re.MULTILINE)
    monto_line1 = monto_line.group(1).strip()
    monto = normalizar_monto(monto_line1) 
    print(f'[Leer PDF] Retorna monto ---> {monto}')
    
    # == Motivo ==
    # Toma el texto después de "Motivo:"
    motivo_line = re.search(r'Motivo:\s*(.+)', texto, re.IGNORECASE)
    motivo = motivo_line.group(1).strip()
    print(f'[Leer PDF] Retorna motivo ---> {motivo}')
    
    # == N° Transacción ==
    # Busca "Número de operación ..." y captura los dígitos que siguen.
    nro_transaccion_line = re.search(r'N[úu]mero\s+de\s+operaci[óo]n.*?(\d+)', texto, re.IGNORECASE | re.DOTALL)
    nro_transaccion = nro_transaccion_line.group(1).strip()
    print(f'[Leer PDF] N° Transacción ---> {nro_transaccion}')
    
    
    # ==== Bloque Info Remitente ====
    
    # == Nombre Remitente ==
    # Captura la línea inmediatamente posterior a "De"
    nombre_remitente_line = re.search(r'\bDe\b\s*\n([^\n]+)', texto, re.IGNORECASE)
    nombre_remitente = nombre_remitente_line.group(1).strip()
    print(f'[Leer PDF] Retorna remitente ---> {nombre_remitente}')
    
    # == CUIT Remitente ==
    cuit_remitente_line = re.search(r'CUIT/CUIL:\s*([\d\-]+)', texto, re.IGNORECASE)
    cuit_remitente = cuit_remitente_line.group(1).strip()
    print(f'[Leer PDF] Retorna CUIT remitente ---> {cuit_remitente}')
    
    # == CVU Remitente ==
    # Toma todo lo que sigue a "De" y busca "CVU:" dentro de ese segmento.
    after_de = texto.split('De', 1)[1] if 'De' in texto else texto
    cvu_remitente_line = re.search(r'CVU:\s*(\d+)', after_de, re.IGNORECASE)
    cvu_remitente = cvu_remitente_line.group(1).strip()
    print(f'[Leer PDF] Retorna CVU remitente ---> {cvu_remitente}')
    
    
    # ==== Bloque Info Destinatario ====
    
    # == Nombre Destinatario ==
    # Similar a “De”, pero con “Para”
    nombre_destinatario_line = re.search(r'\bPara\b\s*\n([^\n]+)', texto, re.IGNORECASE)
    nombre_destinatario = nombre_destinatario_line.group(1).strip()
    print(f'[Leer PDF] Retorna destinatario ---> {nombre_destinatario}')
    
    # == CUIT Destinatario ==
    # Busca CUIT dentro del segmento posterior a “Para”
    after_para = texto.split('Para', 1)[1] if 'Para' in texto else texto
    cuit_destinatario_line = re.search(r'CUIT/CUIL:\s*([\d\-]+)', after_para, re.IGNORECASE)
    cuit_destinatario = cuit_destinatario_line.group(1).strip()
    print(f'[Leer PDF] Retorna CUIT destinatario ---> {cuit_destinatario}')
    
    # == CVU Destinatario ==
    cvu_destinatario_line = re.search(r'CVU:\s*(\d+)', after_para, re.IGNORECASE)
    cvu_destinatario = cvu_destinatario_line.group(1).strip()
    print(f'[Leer PDF] Retorna CVU destinatario ---> {cvu_destinatario}')
    
    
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



# =========================
# ====== MANEJO UALÁ ======
# =========================

def detectar_entidad_pdfUala(image_bgr, proporcion_alto=0.08):
    
    alto, ancho = image_bgr.shape[:2]
    texto_general = ocr_texto(image_bgr)
    
    # ROI "TÍTULO"
    y0, y1 = int(alto * 0.02), int(alto * max(0.02, proporcion_alto))
    x0, x1 = int(ancho * 0.21), int(ancho * 0.37)
    y0, y1 = max(0, y0), min(alto, y1)
    x0, x1 = max(0, x0), min(ancho, x1)
    roi_titulo = image_bgr[y0:y1, x0:x1]
    
    # Guarda imagen de depuración con recuadro rojo del ROI
    base, ext = os.path.splitext(image_bgr)
    dbg = image_bgr.copy()
    cv2.rectangle(dbg, (x0, y0), (x1, y1), (0, 0, 255), 3)
    cv2.imwrite(f'{base}_debug_roi{ext}', dbg)
    


def leer_pdf_Uala(pdf_path):
    
    bgr = renderizar_bgr(pdf_path)
    entidad = detectar_entidad_pdfUala(bgr)
    bw = ocr_texto(bgr)
    print(f'BW: {bw}')


def normalizar_fecha(fecha : str):
    """
    Convierte fechas estilo “lunes, 08 de septiembre de 2025 a las 16:17”
    al formato “dd/mm/yyyy HH:MM”.
    - Usa un diccionario de meses en español para mapear a números.
    """
    meses_dict = {
        "enero":"01","febrero":"02","marzo":"03","abril":"04","mayo":"05","junio":"06",
        "julio":"07","agosto":"08","septiembre":"09","setiembre":"09","octubre":"10","noviembre":"11","diciembre":"12"
        }
    
    fecha1 = re.search(
        r'(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo),?\s*(\d{1,2})\s+de\s+([a-záéíóú]+)\s+de\s+(\d{4})\s+a\s+las\s+(\d{1,2}):(\d{2})',
        fecha.strip().lower()
    )
    
    dia_txt, mes_txt, anio_txt, hora_txt, minuto_txt = fecha1.groups()
    mes = meses_dict.get(mes_txt)
    
    print('[Normalizar Fecha] Retorna fecha.')
    #return f'{anio_txt}-{mes}-{int(dia_txt):02d}T{int(hora_txt):02d}:{int(minuto_txt):02d}'
    return f'{int(dia_txt):02d}/{mes}/{anio_txt} {int(hora_txt):02d}:{int(minuto_txt):02d}'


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
    


#leer_pdf_MP("C:/Users/dispe/Downloads/Comprobante_123291904372.pdf")
#detectar_identidad_pdf("C:/Users/dispe/Downloads/Comprobante_123291904372.pdf") # == Detectado correctamente -> Mercado Pago
#detectar_identidad(r"C:\Users\dispe\OneDrive\Documentos\Automatizar\Proyecto Coop. San Pablo\Comprobantes\BBVA.pdf") # == Detectado correctamente -> BBVA
#detectar_identidad("C:/Users/dispe/OneDrive/Documentos/Automatizar/Proyecto Coop. San Pablo/Comprobantes/GaliciaMas.pdf") # == Detectado correctamente -> Galicia Más
#detectar_identidad(r"C:\Users\dispe\OneDrive\Documentos\Automatizar\Proyecto Coop. San Pablo\Comprobantes\NaranjaX.pdf") # == Detectado correctamente -> Naranja X
leer_pdf_Uala(r"C:\Users\dispe\OneDrive\Documentos\Automatizar\Proyecto Coop. San Pablo\Comprobantes\Uala.pdf")

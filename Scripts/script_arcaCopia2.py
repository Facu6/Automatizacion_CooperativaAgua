# -*- coding: utf-8 -*-
"""
Replica en Python lo que hace wsaa-cliente.ps1:
1) Genera el TRA (loginTicketRequest) con ventana -10/+10 minutos
2) Firma el TRA con OpenSSL -> CMS (DER, no-detached)
3) Codifica el CMS en Base64 y lo guarda
4) Invoca WSAA loginCms y guarda el loginTicketResponse.xml (o -ERROR.xml)
"""

import base64
import html
import subprocess
import xml.etree.ElementTree as ET
import requests
import os
import gspread
import logging
import re
import calendar
from decimal import Decimal, InvalidOperation
from dotenv import load_dotenv                                      
from typing import Dict, List, Optional, Any
from pathlib import Path
from datetime import datetime, timedelta, timezone
from google.oauth2 import service_account
from google.auth.transport.requests import AuthorizedSession



# =======================
# ======= LOGGING =======
# =======================
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s | %(levelname)s | %(message)s',
)



# =======================
# ==== PARÁMETROS =======
# =======================


# Carpeta de trabajo (la actual) ====== PARA VPS ======
#BASE_DIR = Path("/home/facu/Proyecto Coop. San Pablo/deploy/ARCA/tmp")
BASE_DIR = Path("/opt/project/ARCA/tmp")
BASE_DIR.mkdir(parents=True, exist_ok=True)

#TA_PATH  = Path("/home/facu/Proyecto Coop. San Pablo/deploy/ARCA/tmp/LoginTicketResponse.xml") 
TA_PATH  = Path("/opt/project/ARCA/tmp/LoginTicketResponse.xml") 

# CUIT = "27347712766"
CUIT = "30659213466"
PTO_VTA = 12
CBTE_TIPO = 1  # 1=A, 6=B, 11=C, etc.
MONEDA_ID = "PES"              # "PES", "USD", etc.
MONEDA_COTIZACION = 1.0 

# ====== PARA VPS ========
CERTIFICADO = "/opt/project/ARCA/tmp/Certificado.crt"              # equivalente a $Certificado
CLAVE_PRIVADA = "/opt/project/ARCA/tmp/MiClavePrivada.key"                # equivalente a $ClavePrivada
PASS_CLAVE = None                                              # ej: "mi_password" si tu .key tiene passphrase


#CERTIFICADO = "/home/facu/Proyecto Coop. San Pablo/deploy/ARCA/tmp/Certificado.crt"
#CLAVE_PRIVADA = "/home/facu/Proyecto Coop. San Pablo/deploy/ARCA/tmp/MiClavePrivada.key" 
#PASS_CLAVE = None

SERVICIO_ID = "wsfe"                            # equivalente a $ServicioId
OUT_XML = "LoginTicketRequest.xml"              # equivalente a $OutXml
OUT_CMS = BASE_DIR / "loginCms"         # equivalente a $OutCms


WSAA_WSDL_URL = "https://wsaahomo.afip.gov.ar/ws/services/LoginCms?WSDL"  # igual al PS
WSFE_URL = "https://wswhomo.afip.gov.ar/wsfev1/service.asmx"
NS = {
    "s": "http://schemas.xmlsoap.org/soap/envelope/",
    "ar": "http://ar.gov.afip.dif.FEV1/",
    "wsaa": "http://wsaa.view.sua.dvadac.desein.afip.gov"
    }

# Para el POST vamos a usar el endpoint (sin ?WSDL):
WSAA_URL = WSAA_WSDL_URL.split("?")[0]


# ===================================
# === CONFIGURACIÓN GOOGLE SHEETS ===
# ===================================

load_dotenv()
SPREADSHEETS_ID = '1ZA-i07dpe_6RpASUM1ZpsBkh7e84eNBccrMxMnMCXZw'
SHEET_NAME = 'Registros Pagos Comprobantes'
#PDF_SALIDA = 'ComprobanteUsuario.pdf'
CREDENTIALS_JSON = os.getenv('GOOGLE_CREDS')


# Scopes mínimos: Leer Sheets y Drive
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets.readonly",
    "https://www.googleapis.com/auth/drive.readonly",]


def create_sheets():
    
    # Credenciales
    cred_path = Path(CREDENTIALS_JSON)
    if not cred_path.exists():
        raise FileNotFoundError(f'No existe el JSON de credenciales: {cred_path}')
    
    creds = service_account.Credentials.from_service_account_file(str(cred_path), scopes=SCOPES)
    session = AuthorizedSession(creds)
    
    # Obtener gid de la hoja por nombre
    gc = gspread.authorize(creds)
    sh = gc.open_by_key(SPREADSHEETS_ID)
    ws = sh.worksheet(SHEET_NAME)
    gid = ws.id

    # TERMINAR DE CONFECCIONAR



# ==================================
# ======== UTILIDADES BASE =========
# ==================================

def construir_tra_estilo_ps(servicio: str) -> str:
    """
    TRA en UTC con zona horaria explícita:
    - generationTime = now_utc - 2 min
    - expirationTime = now_utc + 10 min
    - uniqueId = epoch seconds (int)
    """
    now_utc = datetime.now(timezone.utc)
    gen = now_utc - timedelta(minutes=2)
    exp = now_utc + timedelta(minutes=10)

    unique_id = int(now_utc.timestamp())  # entero, único y creciente
    gen_s = gen.isoformat(timespec="seconds")  # p.ej. 2025-11-07T23:15:00+00:00
    exp_s = exp.isoformat(timespec="seconds")

    tra = (
        '<loginTicketRequest version="1.0">'
        "<header>"
        f"<uniqueId>{unique_id}</uniqueId>"
        f"<generationTime>{gen_s}</generationTime>"
        f"<expirationTime>{exp_s}</expirationTime>"
        "</header>"
        f"<service>{servicio}</service>"
        "</loginTicketRequest>"
    )

    return tra


def firmar_con_openssl_a_der(tra_xml: str, ruta_crt: str, ruta_key: str, ruta_salida_der: Path, pass_clave: str | None):
    """
    Ejecuta: openssl cms -sign -in TRA.xml -signer CRT -inkey KEY -nodetach -outform der -out SALIDA
    Guarda el CMS DER en ruta_salida_der.
    """
    # Guardar el TRA XML en disco (como hace el PS)
    ruta_tra = ruta_salida_der.with_name("TMP-TRA.xml")
    ruta_tra.write_text(tra_xml, encoding="ascii")

    cmd = [
        "openssl", "cms", "-sign",
        "-in", str(ruta_tra),
        "-signer", ruta_crt,
        "-inkey", ruta_key,
        "-nodetach",
        "-outform", "der",
        "-out", str(ruta_salida_der),
    ]
    if pass_clave:
        cmd.extend(["-passin", f"pass:{pass_clave}"])

    # Ejecutar y mostrar errores claros si OpenSSL falla
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as e:
        raise RuntimeError(
            f"OpenSSL falló (code {e.returncode}).\nSTDERR:\n{e.stderr}\nSTDOUT:\n{e.stdout}"
        )


def guardar_base64_de_der(ruta_der: Path, ruta_b64: Path):
    """
    Emula 'openssl base64 -in ... -e -out ...' pero con Python.
    """
    der_bytes = ruta_der.read_bytes()
    b64 = base64.b64encode(der_bytes).decode()
    ruta_b64.write_text(b64, encoding="ascii")


def _ta_vigente(xml: str) -> bool:
    try:
        root = ET.fromstring(xml)
        exp = root.findtext("./header/expirationTime")
        if not exp:
            return False
        exp_dt = datetime.fromisoformat(exp.replace("Z", "+00:00"))
        # comparar SIEMPRE en UTC
        return datetime.now(timezone.utc) < exp_dt - timedelta(seconds=10)
    except Exception:
        return False


def llamar_wsaa_login_cms(cms_b64: str, ta_path: Path = TA_PATH, timeout: int = 30) -> str:
    
    AR_TZ = timezone(timedelta(hours=-3))

    # Reusar TA si existe y aún está vigente
    if os.path.exists(ta_path):
        try:
            tree = ET.parse(ta_path)
            root = tree.getroot()
            exp = root.findtext(".//expirationTime")
            if exp:
                exp_dt = datetime.fromisoformat(exp.replace("Z", "+00:00"))
                ahora = datetime.now(AR_TZ)
                if ahora < exp_dt - timedelta(minutes=2):
                    print(f"[WSAA] Reutilizando TA vigente (vence {exp_dt.isoformat()})")
                    return ET.tostring(root, encoding="unicode")
        except Exception as e:
            print(f"[WSAA] Error leyendo TA existente: {e}, se generará uno nuevo")

    print("[WSAA] Solicitando nuevo TA al servidor...")


    # Enviar loginCms
    envelope = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" '
        'xmlns:wsaa="http://wsaa.view.sua.dvadac.desein.afip.gov">'
        '<soapenv:Header/>'
        '<soapenv:Body>'
        '<wsaa:loginCms><wsaa:cms>' + cms_b64 + '</wsaa:cms></wsaa:loginCms>'
        '</soapenv:Body>'
        '</soapenv:Envelope>'
    )

    headers = {"Content-Type": "text/xml; charset=utf-8", "SOAPAction": '""'}
    resp = requests.post(WSAA_URL, data=envelope.encode("utf-8"), headers=headers, timeout=30)
    logging.info(f'[RESP] {resp.text}')


    # Manejo de HTTP != 200 (incluye alreadyAuthenticated)
    if resp.status_code != 200:
        if "alreadyAuthenticated" in resp.text:
            print("[WSAA] Ya hay un TA vigente, reutilizando el existente.")
            return ET.tostring(ET.parse(ta_path).getroot(), encoding="unicode")
        raise RuntimeError(f"HTTP {resp.status_code} en WSAA:\n{resp.text}")


    # Extraer <loginCmsReturn> de forma robusta (namespace + fallback + regex)
    root = ET.fromstring(resp.text)
    login_return_el = root.find('.//wsaa:loginCmsReturn', NS)
    
    if login_return_el is None:
        # Fallback por sufijo
        for el in root.iter():
            if isinstance(el.tag, str) and el.tag.endswith('loginCmsReturn'):
                login_return_el = el
                break
    
    
    if login_return_el is not None and login_return_el.text and login_return_el.text.strip():
        login_return_text = login_return_el.text.strip()
    
    else: 
        # último recurso: regex sobre el XML crudo
        m = re.search(r"<loginCmsReturn>(.*?)</loginCmsReturn>", resp.text, re.DOTALL | re.IGNORECASE)
        if not m:
            raise RuntimeError("No apareció <loginCmsReturn> en la respuesta WSAA.")
        login_return_text = m.group(1).strip()
        
    
    # El contenido viene ESCAPADO → desescapar a XML real del TA
    ltr_xml = html.unescape(login_return_text)
    
    
    if "<loginTicketResponse" not in ltr_xml:
        # En algunos entornos podría venir Base64; si pasa, acá podrías intentar base64.b64decode + decode
        raise RuntimeError("Respuesta WSAA inválida: no contiene <loginTicketResponse>.")

    # 6) Guardar TA en disco (crear carpeta si hace falta)
    try:
        ta_path.parent.mkdir(parents=True, exist_ok=True)
        ta_path.write_text(ltr_xml, encoding="utf-8")
        print(f"[WSAA] TA nuevo guardado en {ta_path}")
    except Exception as e:
        print(f"[WSAA] No se pudo guardar TA en {ta_path}: {e}")

    return ltr_xml
 

def enviar_soap_a_wsfe(soap_action: str, cuerpo_xml: str) -> ET.Element:
    """
    Envía un sobre SOAP (POST) a WSFEv1 con el SOAPAction indicado y retorna el XML parseado (ElementTree).
    - soap_action: nombre del método (p. ej. 'FECAESolicitar', 'FECompUltimoAutorizado', etc.)
    - cuerpo_xml: bloque XML del Body (sin el Envelope externo).
    """
    envelope = f"""<?xml version="1.0" encoding="UTF-8"?>
    <soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/" xmlns:ar="http://ar.gov.afip.dif.FEV1/">
    <soap:Header/>
    <soap:Body>
        {cuerpo_xml}
    </soap:Body>
    </soap:Envelope>"""
    

    headers = {
        "Content-Type": "text/xml; charset=utf-8",
        "SOAPAction": f"http://ar.gov.afip.dif.FEV1/{soap_action}",
    }
    
    resp = requests.post(WSFE_URL, data=envelope.encode("utf-8"), headers=headers, timeout=30)
    
    resp.raise_for_status()
    return ET.fromstring(resp.text)


def validar_totales(montos:Dict[str, Any]):
    """
    Verifica coherencia de importes:
      - ImpIVA  == suma(ivas.importe)
      - ImpTrib == suma(tributos.importe)
      - ImpTotal == ImpTotConc + ImpNeto + ImpOpEx + ImpIVA + ImpTrib
    Lanza ValueError si no cierra.
    """
    
    imp_totconc = float(montos.get('imp_tot_conc', 0) or 0)
    imp_neto = float(montos.get('imp_neto', 0) or 0)
    imp_opex = float(montos.get('imp_op_ex', 0) or 0)
    imp_iva = float(montos.get('imp_iva', 0) or 0)
    imp_trib = float(montos.get('imp_trib', 0) or 0)
    imp_total = float(montos.get('imp_total', 0) or 0)

    iva_sum = sum(float(i['importe']) for i in (montos.get('ivas') or []))
    trib_sum = sum(float(i['importe']) for i in (montos.get('tributos') or []))
    
    if round(imp_iva, 2) != round(iva_sum, 2):
        raise ValueError(f'ImpIVA ({imp_iva}) != suma IVAs ({iva_sum})')
    
    if round(imp_trib, 2) != round(trib_sum, 2):
        raise ValueError(f'ImpTrib ({imp_trib}) != suma Tributos ({trib_sum})')
    
    total_calc = imp_totconc + imp_neto + imp_opex + imp_iva + imp_trib
    if round(imp_total, 2) != round(total_calc, 2):
        raise ValueError(f'ImpTotal ({imp_total}) != suma ({total_calc})')
    

def txt(node):
    
    """
    Extrae el texto de un nodo XML, evitando errores si ese nodo no existe.
    """
    return node.text.strip() if (node is not None and node.text) else None


def parse_wsfe_response(xml_text:str):
    
    """
    Devuelve dict con lo clave de FECAESolicitar:
    - Resultado 'A'/'R'
    - cae, fch_vto_cae, cbte_num, cbte_desde, cbte_hasta
    - reproc: 'S'/'N' (opcional)
    - obs: lista de {'code', 'msg'}
    - errors: lista de {'code', 'msg'}
    """    
    
    root = ET.fromstring(xml_text)
    
    # Nodo detalle FECAEDetResponse
    det = root.find('.//ar:FECAEDetResponse', NS)
    
    if det is None:
        # Intentar obtener errores genéricos
        err_nodes = root.findall('.//ar:Err', NS)
        errors = [{'code': txt(e.find('ar:Code', NS)), 'msg': txt(e.find('ar:Msg', NS))} for e in err_nodes]
        raise RuntimeError(f'Respuesta WSFE sin FECAEDetResponse. Errores: {errors}')
    
    resultado = txt(det.find('ar:Resultado', NS))
    cae = txt(det.find('ar:CAE', NS))
    fch_vto_cae = txt(det.find('ar:CAEFchVto', NS))
    cbte_desde = txt(det.find('ar:CbteDesde', NS))
    cbte_hasta = txt(det.find('ar:CbteHasta', NS))
    cbte_fecha = txt(det.find('ar:CbteFch', NS))
    reproc = txt(det.find('ar:Reproceso', NS))
    
    
    # Observaciones
    obs_nodes = det.findall('ar:Observaciones/ar:Obs', NS)
    obs = [{'code': txt(o.find('ar:Code', NS)), 'msg': txt(o.find('ar:Msg', NS))} for o in obs_nodes]
    
    # Errores
    err_nodes = root.findall('.//ar:Errors/ar:Err', NS)
    errors = [{'code': txt(e.find('ar:Code', NS)), 'msg': txt(e.find('ar:Msg', NS))} for e in err_nodes]
    
    # Cbte aprobado suele venir en CabResp/FeCabResp tambien (opcional)
    cab = root.find('.//ar:FeCabResp', NS)
    pto_vta = txt(cab.find('ar:PtoVta', NS)) if cab is not None else None
    cbte_tipo = txt(cab.find('ar:CbteTipo', NS)) if cab is not None else None
    
    
    response_wsfe = {
        'resultado': resultado,
        'cae': cae, 
        'cae_vto': fch_vto_cae,
        'cbte_fecha': cbte_fecha,
        'cbte_desde': cbte_desde,
        'cbte_hasta': cbte_hasta,
        'pto_vta': pto_vta,
        'cbte_tipo': cbte_tipo,
        'reproceso': reproc,
        'obs': obs,
        'errors': errors,
        'raw': xml_text 
    }   
    
    return response_wsfe


def calcular_periodos(fecha_emisionArca: str):
    """
    Recibe la fecha de emisión de la factura en formato 'AAAAMMDD'
    (por ejemplo: '20251122') y devuelve:
        - periodo_desde (AAAAMMDD)
        - periodo_hasta (AAAAMMDD, último día del mes)
        - vto_pago      (AAAAMMDD, igual al último día del mes)
    Pensado para mapear a:
        fch_serv_desde, fch_serv_hasta, fch_vto_pago en WSFE.
    """

    # Parsear fecha de emisión en formato AAAAMMDD
    fecha = datetime.strptime(fecha_emisionArca, '%Y%m%d')

    # periodo_desde: mismo día de emisión
    periodo_desde_dt = fecha.replace(day=1)
    periodo_desde = periodo_desde_dt.strftime('%Y%m%d')

    # periodo_hasta: último día del mismo mes
    ultimo_dia = calendar.monthrange(fecha.year, fecha.month)[1]
    fecha_hasta = fecha.replace(day=ultimo_dia)
    periodo_hasta = fecha_hasta.strftime('%Y%m%d')

    # vto_pago: asumimos igual al último día del mes
    vto_pago = periodo_hasta

    return periodo_desde, periodo_hasta, vto_pago


def parse_monto_ar(monto_str: str) -> Decimal:
    """
    Convierte un monto en formato AR ($14.600,00) a Decimal 14600.00
    """
    s = str(monto_str).strip()
    s = s.replace('$', '').replace(' ', '')
    # primero saco el separador de miles
    s = s.replace('.', '')
    # luego convierto la coma decimal en punto
    s = s.replace(',', '.')
    try:
        return Decimal(s)
    except InvalidOperation:
        logging.error(f"No se pudo parsear monto: {monto_str} -> {s}")
        return Decimal("0")


# =========================
# ====== FUNCIONES WSFE ===
# =========================


def ultimo_autorizado(token, sign, cuit, pto_vta, cbte_tipo) -> int:
    
    body = f"""<ar:FECompUltimoAutorizado xmlns:ar="http://ar.gov.afip.dif.FEV1/">
        <ar:Auth>
            <ar:Token>{token}</ar:Token>
            <ar:Sign>{sign}</ar:Sign>
            <ar:Cuit>{cuit}</ar:Cuit>
        </ar:Auth>
        <ar:PtoVta>{pto_vta}</ar:PtoVta>
        <ar:CbteTipo>{cbte_tipo}</ar:CbteTipo>
    </ar:FECompUltimoAutorizado>"""

    env = f"""<?xml version="1.0" encoding="utf-8"?>
    <soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
        <soap:Body>{body}</soap:Body>
    </soap:Envelope>"""
    
    headers = {
        'Content-Type': 'text/xml; charset=utf-8',
        'SOAPAction': 'http://ar.gov.afip.dif.FEV1/FECompUltimoAutorizado',
    }
    r = requests.post(WSFE_URL, data=env.encode('utf-8'), headers=headers, timeout=30)
    
    r.raise_for_status()
    
    ns = {'ar': 'http://ar.gov.afip.dif.FEV1/'}
    
    root = ET.fromstring(r.text)
    
    nodo = root.find('.//ar:FECompUltimoAutorizadoResult/ar:CbteNro', ns) 
    
    
    return int(nodo.text if nodo is not None and nodo.text else '0')                     


def wsfe_solicitar_cae(token:str, sign:str, cuit:str, solicitud:Dict[str, Any], url:str, timeout:int=30) -> Dict[str, Any]:
    
    # Validaciones mínimas
    reque = ["pto_vta","cbte_tipo","cbte_num","fecha_emisionArca","concepto","doc_tipo","doc_nro",
           "imp_total","imp_tot_conc","imp_neto","imp_op_ex","imp_trib","imp_iva",
           "moneda","mon_cotiz", "condicion_iva_receptor_id", "ivas"]
    
    faltan = [k for k in reque if k not in solicitud]
    if faltan:
        raise ValueError(f'Faltan campos en "solicitud": {faltan}')
    
    if not (isinstance(solicitud['fecha_emisionArca'], str) and len(solicitud['fecha_emisionArca']) == 8 and solicitud['fecha_emisionArca'].isdigit()):
        raise ValueError('Fecha debe ser "AAAAMMDD" (8 dígitos)')
    
    validar_totales(solicitud)
    
    # Armado de bloques opcionales/simples
    xml_tributos = ''
    if solicitud.get('tributos'):
        tributos = []
        for t in solicitud['tributos']:
            desc = f"<ar:Desc>{t.get('desc', '')}</ar:Desc>" if t.get('desc') else ''
            tributos.append(
                f"<ar:Tributo>"
                f"<ar:Id>{t['id']}</ar:Id>{desc}"
                f"<ar:BaseImp>{t['base']}</ar:BaseImp>"
                f"<ar:Alic>{t['alic']}</ar:Alic>"
                f"<ar:Importe>{t['importe']}</ar:Importe>"
                "</ar:Tributo>"
            )
        xml_tributos = '<ar:Tributos>' + ''.join(tributos) + '</ar:Tributos>'
    
    ivas_xml = ''.join(
        f"<ar:AlicIva><ar:Id>{i['id']}</ar:Id><ar:BaseImp>{i['base']}</ar:BaseImp>"
        f"<ar:Importe>{i['importe']}</ar:Importe></ar:AlicIva>"
        for i in (solicitud.get('ivas') or [])
    )
    xml_iva = f'<ar:Iva>{ivas_xml}</ar:Iva>'
    
    # Obtenemos las fechas de "periodo_desde", "periodo_hasta" y "vto_pago"
    periodo_desde, periodo_hasta, vto_pago = calcular_periodos(solicitud['fecha_emisionArca'])
    
    # fecha_serv_desde = solicitud.get('fch_serv_desde', '')
    # fecha_serv_hasta = solicitud.get('fch_serv_hasta', '')
    # fecha_vto_pago = solicitud.get('fch_vto_pago', '')
    cond_iva_rec = solicitud.get('condicion_iva_receptor_id')
    xml_cond_rec = f'<ar:CondicionIVAReceptorId>{cond_iva_rec}</ar:CondicionIVAReceptorId>' if cond_iva_rec is not None else ''
    
    detalle = f"""
        <ar:FECAEDetRequest>
            <ar:Concepto>{solicitud['concepto']}</ar:Concepto>
            <ar:DocTipo>{solicitud['doc_tipo']}</ar:DocTipo>
            <ar:DocNro>{solicitud['doc_nro']}</ar:DocNro>
            <ar:CbteDesde>{solicitud['cbte_num']}</ar:CbteDesde>
            <ar:CbteHasta>{solicitud['cbte_num']}</ar:CbteHasta>
            <ar:CbteFch>{solicitud['fecha_emisionArca']}</ar:CbteFch>
            <ar:ImpTotal>{solicitud['imp_total']}</ar:ImpTotal>
            <ar:ImpTotConc>{solicitud['imp_tot_conc']}</ar:ImpTotConc>
            <ar:ImpNeto>{solicitud['imp_neto']}</ar:ImpNeto>
            <ar:ImpOpEx>{solicitud['imp_op_ex']}</ar:ImpOpEx>
            <ar:ImpTrib>{solicitud['imp_trib']}</ar:ImpTrib>
            <ar:ImpIVA>{solicitud['imp_iva']}</ar:ImpIVA>
            <ar:FchServDesde>{periodo_desde}</ar:FchServDesde>
            <ar:FchServHasta>{periodo_hasta}</ar:FchServHasta>
            <ar:FchVtoPago>{vto_pago}</ar:FchVtoPago>
            <ar:MonId>{solicitud['moneda']}</ar:MonId>
            <ar:MonCotiz>{solicitud['mon_cotiz']}</ar:MonCotiz>
            {xml_cond_rec}
            {xml_tributos}
            {xml_iva}
      </ar:FECAEDetRequest>
      """.strip()
    
    envelope = f"""<?xml version="1.0" encoding="utf-8"?>
    <soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/" xmlns:ar="http://ar.gov.afip.dif.FEV1/">
    <soapenv:Header/>
    <soapenv:Body>
        <ar:FECAESolicitar>
        <ar:Auth>
            <ar:Token>{token}</ar:Token>
            <ar:Sign>{sign}</ar:Sign>
            <ar:Cuit>{cuit}</ar:Cuit>
        </ar:Auth>
        <ar:FeCAEReq>
            <ar:FeCabReq>
            <ar:CantReg>1</ar:CantReg>
            <ar:PtoVta>{solicitud['pto_vta']}</ar:PtoVta>
            <ar:CbteTipo>{solicitud['cbte_tipo']}</ar:CbteTipo>
            </ar:FeCabReq>
            <ar:FeDetReq>
    {detalle}
            </ar:FeDetReq>
        </ar:FeCAEReq>
        </ar:FECAESolicitar>
    </soapenv:Body>
    </soapenv:Envelope>"""
    
    headers = {
        'Content-Type': 'text/xml; charset=utf-8',
        'SOAPAction': 'http://ar.gov.afip.dif.FEV1/FECAESolicitar',
    }
    
    resp = requests.post(url, data=envelope.encode('utf-8'), headers=headers, timeout=timeout)
    text = resp.text or ""
    if resp.status_code != 200:
        # buscá faultstring y array de errores (Err)
        fault = re.search(r"<faultstring>(.*?)</faultstring>", text, re.I|re.S)
        if fault:
            raise RuntimeError(f"WSFE Fault 500: {fault.group(1)}\nSOAP:\n{text[:1500]}")
        raise RuntimeError(f"HTTP {resp.status_code} en WSFE (sin faultstring):\n{text[:1500]}")

    # si es 200, devolvé la respuesta completa (arriba en tu code la parseás)
    return text
    
    root = ET.fromstring(raw)
    
    resultado = root.findtext('.//ar:FeCabResp/ar:Resultado', namespaces=NS) or ''
    cae = root.findtext('.//ar:FECAEDetResponse/ar:CAE', namespaces=NS)
    cae_vto = root.findtext('.//ar:FECAEDetResponse/ar:CAEFchVto', namespaces=NS)
    
    errores = [{
        'code': e.findtext('ar:Code', default='', namespaces=NS),
        'msg': e.findtext('ar:Msg', default='', namespaces=NS),
    } for e in root.findall('.//ar:Errors/ar:Err', namespaces=NS)]
    
    observaciones = [{
        'code': o.findtext('ar:Code', default='', namespaces=NS),
        'msg': o.findtext('ar:Msg', default='', namespaces=NS),
    } for o in root.findall('.//ar:FECAEDetResponse/ar:Observaciones/ar:Obs', namespaces=NS)]
    
    
    return {
        'resultado': resultado,
        'cae': cae,
        'cae_vto': cae_vto,
        'errores': errores,
        'observaciones': observaciones,
        'raw_xml': raw,
    }


def armar_solicitud_wsfe(payload: dict, proximo: int):
    
    """
    Arma la 'solicitud' para WSFE a partir del payload (A/B/C).
    Si no pasás discriminación de IVA explícita, calcula 21% a partir del total.
    """
    
    # Obtenemos la fecha actual para completra la fecha de emisión ARCA
    fecha_emisionArca = datetime.now(timezone(timedelta(hours=-3))).strftime('%Y%m%d')
    
    # Obtenemos los periodos correspondientes de facturación
    periodo_desde, periodo_hasta, vto_pago = calcular_periodos(fecha_emisionArca)
    
    cbte_tipo = int(payload['cbte_tipo'])
    pto_vta = int(payload['pto_vta'])
    doc_tipo = int(payload.get('doc_tipo'))
    doc_nro = payload.get('doc_nro')
    condicion_iva_receptor_id = payload.get('condIvaId')
    # Limpiamos formato de "monto"
    monto_raw = payload['monto']
    logging.info(f'[MONTO RAW] {monto_raw}')
    
    monto_dec = parse_monto_ar(monto_raw)
    logging.info(f'[MONTO DEC] {monto_dec}')
    
    total = float(monto_clean)
    logging.info(f'[TOTAL WSFE] {total}')

    # Inicializar componentes    
    imp_trib = 0.0
    imp_tot_conc = 0.0
    imp_op_ex = 0.0
    imp_iva = 0.0
    ivas = 0.0
    
    # Si pasan "neto + ivas" ya calculados, usarlos; si no, se calcula (21% por defecto)
    imp_neto_in = payload.get('imp_neto')   # Puede venir None
    ivas_in = payload.get('ivas')           # Puede venir None
    
    if imp_neto_in is not None and ivas_in is not None:
        imp_neto = float(imp_neto_in)
        # Validar y sumar el IVA informado en las líneas
        imp_iva = round(sum(float(x.get('importe', 0.0)) for x in ivas_in), 2)
        ivas = ivas_in
    
    else:
        # Asumir todo gravado al 21%
        if cbte_tipo in (1, 6):
            imp_neto = round(total / 1.21, 2)
            imp_iva = round(total - imp_neto, 2)
            ivas = [{'id': 5, 'base': imp_neto, 'importe': imp_iva}]
        
        elif cbte_tipo == 11:
            # Factura C (emisor monotributo o receptor exento): sin IVA
            imp_neto = total
            imp_iva = 0.0 
            ivas = []
        
        else:
            # Fallback: tratá como B
            imp_neto = round(total / 1.21, 2)
            imp_iva = round(total - imp_neto, 2)
            ivas = [{'id': 5, 'base': imp_neto, 'importe': imp_iva}]
            
    # Chequeo de cierre
    imp_total_calc = round(imp_neto + imp_iva + imp_trib + imp_op_ex + imp_tot_conc, 2)
    
    if abs(imp_total_calc - total) > 0.01:
        raise ValueError(
        f"Descuadre de totales: total={total} vs calc={imp_total_calc} "
        f"(neto={imp_neto}, iva={imp_iva}, trib={imp_trib}, ex={imp_op_ex}, noc={imp_tot_conc})"
    )

    
    solicitud = {
        'pto_vta': pto_vta,
        'cbte_tipo': cbte_tipo,
        'cbte_num': proximo,
        'fecha_emisionArca': fecha_emisionArca,
        'periodo_desde': periodo_desde,
        'periodo_hasta': periodo_hasta,
        'vto_pago': vto_pago,
        'concepto': 2, # ¿Es 1 o 2? (para servicios es 2)
        'doc_tipo': doc_tipo,
        'doc_nro': doc_nro,
        'imp_total': round(total + imp_iva + imp_trib + imp_op_ex + imp_tot_conc, 2),
        'imp_total': imp_total_calc,
        'imp_tot_conc': imp_tot_conc,
        'imp_neto': imp_neto,
        'imp_op_ex': imp_op_ex,
        'imp_trib': imp_trib,
        'imp_iva': imp_iva,
        'moneda': MONEDA_ID,
        'mon_cotiz': MONEDA_COTIZACION,
        'condicion_iva_receptor_id': condicion_iva_receptor_id,
        'tributos': [],     # Si necesito "tributos", pasarlos por "payload['tributos]"
        'ivas': ivas        
    }
    
    # Si viene "tributos" en payload
    if payload.get('tributos'):
        solicitud['tributos'] = payload['tributos']
        solicitud['imp_trib'] = round(sum(float(t['importe']) for t in payload['tributos']), 2)
        solicitud['imp_total'] = round(solicitud['imp_total'] + solicitud['imp_trib'], 2)
        
    
    logging.info(f'[SOLICITUD WSFE]\n {solicitud}')
    return solicitud
        


def process_pago(payload:dict):
    """
    Recibe datos de emisión (payload) y solicita CAE a AFIP (WSFE).
    Espera:
      - cbte_tipo (1/6/11), pto_vta, monto, doc_tipo, doc_nro
      - opcional: ivas[], imp_neto, tributos[]
    Devuelve:
      { ok: bool, msg: str, cae?, cae_vto?, cbte_tipo?, pto_vta?, cbte_num? }
    """
    try:
        
        # 1) TRA -> CMS DER + Base64
        tra_xml = construir_tra_estilo_ps(SERVICIO_ID)
        ruta_out_cms_der = Path(f'{OUT_CMS}-DER')
        ruta_out_cms_b64 = Path(f'{OUT_CMS}-DER-b64')
        
        firmar_con_openssl_a_der(tra_xml, CERTIFICADO, CLAVE_PRIVADA, ruta_out_cms_der, PASS_CLAVE)
        guardar_base64_de_der(ruta_out_cms_der, ruta_out_cms_b64)
        cms_b64 = ruta_out_cms_b64.read_text(encoding='ascii')
        
        
        if not ruta_out_cms_der.exists() or ruta_out_cms_der.stat().st_size == 0:
            raise RuntimeError("OpenSSL no generó el DER (loginCms-DER). Revisar firma.")
        if not ruta_out_cms_b64.exists() or ruta_out_cms_b64.stat().st_size == 0:
            raise RuntimeError("No se generó Base64 (loginCms-DER-b64).")
        
        
        # 2) LoginsCms -> TA
        ltr_xml = llamar_wsaa_login_cms(cms_b64, TA_PATH)
        root = ET.fromstring(ltr_xml)
        TOKEN = root.findtext('./credentials/token')
        SIGN = root.findtext('./credentials/sign')
        
        # 3) Último autorizado y próximo número
        pto_vta = int(payload['pto_vta'])
        cbte_tipo = int(payload['cbte_tipo'])  
        ultimo = ultimo_autorizado(TOKEN, SIGN, CUIT, pto_vta, cbte_tipo)
        proximo = ultimo + 1 
        
        # 4) Armar solicitud WSFE
        solicitud = armar_solicitud_wsfe(payload, proximo)
        print(f'[SOLICITUD] ========================== \n {solicitud}')
        
        # 5) Solicitar CAE
        resp_xml = wsfe_solicitar_cae(TOKEN, SIGN, CUIT, solicitud, WSFE_URL)
        print(f' =======================================================================================\n[RESP_XML]\n{resp_xml}')
        
        resp = parse_wsfe_response(resp_xml)
        
        
        if resp['resultado'] != 'A' or not resp['cae']:
            logging.error(f'[WSFE] Observaciones: {resp.get("obs")}')
            logging.error(f'[WSFE] Errores: {resp.get("errors")}')
            raise RuntimeError(f'Comprobante rechazado (resultado={resp["resultado"]})')
        
        
        out = {
            'ok': True,
            'msg': 'CAE otorgado',
            'cae': resp['cae'],
            'cae_vto': resp['cae_vto'],
            'cbte_tipo': cbte_tipo,
            'cbte_fecha': resp['cbte_fecha'],        
            'pto_vta': pto_vta,
            'cbte_num': proximo,
            'imp_total': solicitud['imp_total'],
            'imp_neto': solicitud['imp_neto'],
            'imp_iva': solicitud['imp_iva'],
            'periodo_desde': solicitud['periodo_desde'],
            'periodo_hasta': solicitud['periodo_hasta'],
            'vto_pago': solicitud['vto_pago']
        }
    
        return out

    except Exception as e:
        logging.exception(f"[ARCA] Error en process_pago: {e}")
        return {"ok": False, "msg": f"Error en process_pago: {e}"}

    

# =======================
# ======= MAIN ==========
# =======================

def main():
    # === Numerador de archivos estilo PowerShell ===
    # El PS usa: Get-Date -UFormat "%Y%m%d%H%S" (no incluye minuto).
    # Acá usaremos yyyymmddHHMMSS para evitar colisiones.
    #secuencia = datetime.now().strftime("%Y%m%d%H%M%S")

    ruta_out_xml      = BASE_DIR / f"{OUT_XML}"
    ruta_out_cms_der  = BASE_DIR / f"{OUT_CMS}-DER"
    ruta_out_cms_b64  = BASE_DIR / f"{OUT_CMS}-DER-b64"
    ruta_ltr_ok       = BASE_DIR / f"loginTicketResponse.xml"
    ruta_ltr_error    = BASE_DIR / f"loginTicketResponse-ERROR.xml"

    try:
        # PASO 1: TRA
        tra_xml = construir_tra_estilo_ps(SERVICIO_ID)
        ruta_out_xml.write_text(tra_xml, encoding="ascii")

        # PASO 2: Firmar a CMS (DER)
        firmar_con_openssl_a_der(
            tra_xml,
            CERTIFICADO,
            CLAVE_PRIVADA,
            ruta_out_cms_der,
            PASS_CLAVE,
        )

        # PASO 3: Base64 del CMS DER
        guardar_base64_de_der(ruta_out_cms_der, ruta_out_cms_b64)
        cms_b64 = ruta_out_cms_b64.read_text(encoding="ascii")

        # PASO 4: Invocar WSAA
        ltr_xml = llamar_wsaa_login_cms(cms_b64) # DESCOMENTAR PARA VOLVER A RENOVAR EL TA
        ruta_ltr_ok.write_text(ltr_xml, encoding="utf-8")
        
        # PASO 5: Obtener último comprobante emitido
        # Parseo del Token/Sign/Exp
        _root = ET.fromstring(ltr_xml)
        TOKEN = _root.findtext("./credentials/token")
        SIGN  = _root.findtext("./credentials/sign")
        EXP   = _root.findtext("./header/expirationTime")
        
        ultimo = ultimo_autorizado(TOKEN, SIGN, CUIT, PTO_VTA, CBTE_TIPO)
        proximo = ultimo + 1
        print("Último:", ultimo, "| Próximo:", proximo)
        
        # PASO 6: Obtener CAE
        fecha_argentina = datetime.now(timezone(timedelta(hours=-3)))
        fecha_argentina = fecha_argentina.strftime('%Y%m%d')
        

        # Datos requeridos para solicitud CAE
        solicitud = {
            "pto_vta": 12,
            "cbte_tipo": 1,
            "cbte_num": proximo,
            "fecha": fecha_argentina,      # AAAAMMDD
            "concepto": 1,
            "doc_tipo": 80,
            "doc_nro": "20111111112",
            "imp_total": 184.05,
            "imp_tot_conc": 0.0,
            "imp_neto": 150.0,
            "imp_op_ex": 0.0,
            "imp_trib": 7.8,
            "imp_iva": 26.25,
            "moneda": "PES",
            "mon_cotiz": 1.0,
            "condicion_iva_receptor_id": 1,
            "tributos": [
                {"id": 99, "desc": "Impuesto Municipal Matanza", "base": 150.0, "alic": 5.2, "importe": 7.8},
            ],
            "ivas": [
                {"id": 5, "base": 100.0, "importe": 21.0},
                {"id": 4, "base": 50.0,  "importe": 5.25},
            ],
        }


        respuesta = wsfe_solicitar_cae(TOKEN, SIGN, CUIT, solicitud, WSFE_URL)
        print(f'[RESPUESTA CAE] -> {respuesta}')
        
        
        # Datos para generar factura PDF
        datos_pdfFactura = {
            # Encabezado / emisor
            "tipo_cmp_letra": "C", "codigo_cmp": 11,
            "emisor_razon": "COOPERATIVA SAN PABLO",
            "emisor_dom_comercial": "Salvador Civit 1300 - Las Heras, Mendoza",
            "emisor_cuit": "30-65921346-6",
            "emisor_iibb": "0755774",
            "emisor_inicio_act": "02/02/2017",
            "pto_vta": 1, "nro_cmp": 194,
            "fecha_emision": "09/09/2025",

            # Receptor
            "receptor_nombre": "SIELI ANGIE NOELIA",
            "receptor_domicilio": "Bº Oha Mzna A Casa 3 - Luzuriaga, Mendoza",
            "receptor_iva": "Responsable Monotributo",

            # Operación
            "condicion_venta": "Otros medios de pago electrónico",
            "periodo_desde": "09/09/2025",
            "periodo_hasta": "09/09/2025",
            "vto_pago": "09/09/2025",

            # Detalle
            "items": [
                {"descripcion": "A cuenta honorarios profesionales",
                "cantidad": 1.00, "precio_unit": 490000.00, "bonif": 0.0, "subtotal": 490000.00}
            ],

            # Totales (para C no hay IVA discriminado; si usás A/B, sumá IVA/tributos aparte)
            "imp_subtotal": 490000.00,
            "imp_trib": 0.00,
            "imp_total": 490000.00,

            # Autorización
            "cae": "75386277453619",
            "cae_vto": "20251003",

            # Payload QR AFIP (¡ajustá con tus datos reales!)
            "qr_payload": {
                "ver": 1,
                "fecha": "20251003",
                "cuit": 27347712766,
                "ptoVta": 1,
                "tipoCmp": 11,        # 11 = Factura C
                "nroCmp": 194,
                "importe": 490000.00,
                "moneda": "PES",
                "ctz": 1,
                "tipoDocRec": 96,     # p.ej. 80=CUIT, 96=DNI (ajustá según tu caso)
                "nroDocRec": 30659213,  # ajustar
                "tipoCodAut": "E",
                "codAut": 75386277453619
            }
        }
        
        # Datos finales para generación de factura PDF
        
        
        

    except Exception as e:
        # Igual que el PS: guarda error en archivo y lo imprime
        ruta_ltr_error.write_text(str(e), encoding="utf-8")
        print(str(e))


if __name__ == "__main__":
    main()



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
import ssl

from urllib3 import poolmanager
from requests.adapters import HTTPAdapter
from decimal import Decimal, InvalidOperation
from dotenv import load_dotenv                                      
from typing import Dict, List, Optional, Any
from pathlib import Path
from datetime import datetime, timedelta, timezone
from google.oauth2 import service_account
from google.auth.transport.requests import AuthorizedSession
from xml.dom.minidom import parseString


CUIT = ""

BASE_DIR = Path("/home/facu/Proyecto Coop. San Pablo/deploy/ARCA/tmp/")
BASE_DIR.mkdir(parents=True, exist_ok=True)

SERVICIO_ID = "wsfe"  
OUT_CMS = BASE_DIR / "loginCms"

CERTIFICADO = "/home/facu/Proyecto Coop. San Pablo/deploy/ARCA/tmp/certificadoDigital_CoopSanPablo_5d46ee4b2f010bdd.crt"              # equivalente a $Certificado
CLAVE_PRIVADA = "/home/facu/Proyecto Coop. San Pablo/deploy/ARCA/tmp/MiClavePrivada_Prod.key"                # equivalente a $ClavePrivada
PASS_CLAVE = None   

TA_PATH  = Path("/home/facu/Proyecto Coop. San Pablo/deploy/ARCA/tmp/LoginTicketResponse.xml") 

# PRODUCCIÓN
WSAA_WSDL_URL = "https://wsaa.afip.gov.ar/ws/services/LoginCms?WSDL"
WSAA_URL      = "https://wsaa.afip.gov.ar/ws/services/LoginCms"

WSFE_WSDL_URL = "https://servicios1.afip.gov.ar/wsfev1/service.asmx?WSDL"
WSFE_URL      = "https://servicios1.afip.gov.ar/wsfev1/service.asmx"

NS = {
    "s": "http://schemas.xmlsoap.org/soap/envelope/",
    "ar": "http://ar.gov.afip.dif.FEV1/",
    "wsaa": "http://wsaa.view.sua.dvadac.desein.afip.gov"
    }


# Para el POST vamos a usar el endpoint (sin ?WSDL):
#WSAA_URL = WSFE_WSDL_URL.split("?")[0]


class SSLAdapter(HTTPAdapter):
    """
    Adapter de requests que fuerza SSLContext con SECLEVEL=1
    (para compatibilidad con AFIP WSFE/WSAA).
    """
    def init_poolmanager(self, connections, maxsize, block=False, **kwargs):
        ctx = ssl.create_default_context()
        # Bajamos el nivel de seguridad del contexto a 1
        # mediante la opción de OpenSSL
        ctx.set_ciphers('DEFAULT@SECLEVEL=1')
        self.poolmanager = poolmanager.PoolManager(
            num_pools=connections,
            maxsize=maxsize,
            block=block,
            ssl_context=ctx,
            **kwargs
        )


def pretty_xml(xml_str):
    dom = parseString(xml_str)
    return dom.toprettyxml(indent="  ")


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
    
    
def llamar_wsaa_login_cms(cms_b64: str, ta_path: Path = TA_PATH, timeout: int = 30) -> str:
    
    print(f'[WSAA LOGIN CMS] Ingresó a función.')
    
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

    # headers = {"Content-Type": "text/xml; charset=utf-8", "SOAPAction": '""'}
    # resp = requests.post(WSAA_URL, data=envelope.encode("utf-8"), headers=headers, timeout=30)
    # logging.info(f'[RESP] {resp.text}')
    
    
    session = requests.Session()
    session.mount('https://', SSLAdapter())
    
    resp = session.post(
        WSAA_URL,
        data=envelope.encode('utf-8'),
        headers={'Content-Type': 'text/xml; charset=utf-8', 'SOAPAction': '""'},
        timeout=30,
    )
    
    print(f'[RESP WSAA] {pretty_xml(resp.text)}')


    # Manejo de HTTP != 200 (incluye alreadyAuthenticated)
    if resp.status_code != 200:
        if "alreadyAuthenticated" in resp.text:
            print("[WSAA] Ya hay un TA vigente, reutilizando el existente.")
            return ET.tostring(ET.parse(ta_path).getroot(), encoding="unicode")
        raise RuntimeError(f"HTTP {resp.status_code} en WSAA:\n{pretty_xml(resp.text)}")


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


def obtener_ptos_vta(token, sign, cuit):
    
    print(f'[PUNTOS VENTA] Ingresó a función.')
    
    envelope = f"""
    <soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/"
                      xmlns:ar="http://ar.gov.afip.dif.FEV1/">
      <soapenv:Header/>
      <soapenv:Body>
        <ar:FEParamGetPtosVenta>
          <ar:Auth>
            <ar:Token>{token}</ar:Token>
            <ar:Sign>{sign}</ar:Sign>
            <ar:Cuit>{cuit}</ar:Cuit>
          </ar:Auth>
        </ar:FEParamGetPtosVenta>
      </soapenv:Body>
    </soapenv:Envelope>
    """

    session = requests.Session()
    session.mount('https://', SSLAdapter())
    
    r = session.post(
        WSFE_URL,
        data=envelope.encode('utf-8'),
        headers={'Content-Type': 'text/xml; charset=utf-8'},
        timeout=30,
    )

    print(f'====================== PUNTOS VENTA ====================== \n {r.text}')
    return r.text


def obtener_tipos_comprobantes(token, sign, cuit):
    envelope = f"""
    <soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/"
                      xmlns:ar="http://ar.gov.afip.dif.FEV1/">
      <soapenv:Header/>
      <soapenv:Body>
        <ar:FEParamGetTiposCbte>
          <ar:Auth>
            <ar:Token>{token}</ar:Token>
            <ar:Sign>{sign}</ar:Sign>
            <ar:Cuit>{cuit}</ar:Cuit>
          </ar:Auth>
        </ar:FEParamGetTiposCbte>
      </soapenv:Body>
    </soapenv:Envelope>
    """

    session = requests.Session()
    session.mount('https://', SSLAdapter())
    
    r = session.post(
        WSFE_URL,
        data=envelope.encode('utf-8'),
        headers={'Content-Type': 'text/xml; charset=utf-8'},
        timeout=30,
    )


    print(f'====================== TIPOS COMPROBANTES ====================== \n{pretty_xml(r.text)}')
    return r.text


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

    envelope = f"""<?xml version="1.0" encoding="utf-8"?>
    <soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/">
        <soap:Body>{body}</soap:Body>
    </soap:Envelope>"""
    
    headers = {
        'Content-Type': 'text/xml; charset=utf-8',
        'SOAPAction': 'http://ar.gov.afip.dif.FEV1/FECompUltimoAutorizado',
    }
    #r = requests.post(WSFE_URL, data=env.encode('utf-8'), headers=headers, timeout=30)
    
    session = requests.Session()
    session.mount('https://', SSLAdapter())
    
    r = session.post(
        WSFE_URL,
        data=envelope.encode('utf-8'),
        headers={'Content-Type': 'text/xml; charset=utf-8'},
        timeout=30,
    )
    
    print("===== RESP FECompUltimoAutorizado =====")
    print(pretty_xml(r.text))

    
    r.raise_for_status()
    
    ns = {'ar': 'http://ar.gov.afip.dif.FEV1/'}
    root = ET.fromstring(r.text)

    # Buscar nodo de resultado
    res = root.find('.//ar:FECompUltimoAutorizadoResult', ns)
    if res is None:
        raise RuntimeError("No se encontró FECompUltimoAutorizadoResult en la respuesta")

    nodo = res.find('ar:CbteNro', ns)
    if nodo is None or not nodo.text:
        # Podés inspeccionar errores
        err = res.find('.//ar:Err', ns)
        if err is not None:
            code = err.findtext('ar:Code', default='', namespaces=ns)
            msg = err.findtext('ar:Msg', default='', namespaces=ns)
            raise RuntimeError(f"WSFE devolvió error {code}: {msg}")
        return 0

    return int(nodo.text)
                    




def main():
    tra_xml = construir_tra_estilo_ps(SERVICIO_ID)
    ruta_out_cms_der = Path(f'{OUT_CMS}-DER')
    ruta_out_cms_b64 = Path(f'{OUT_CMS}-DER-b64')
    
    firmar_con_openssl_a_der(tra_xml, CERTIFICADO, CLAVE_PRIVADA, ruta_out_cms_der, PASS_CLAVE)
    guardar_base64_de_der(ruta_out_cms_der, ruta_out_cms_b64)
    cms_b64 = ruta_out_cms_b64.read_text(encoding='ascii')
        
    ltr_xml = llamar_wsaa_login_cms(cms_b64, TA_PATH)
    root = ET.fromstring(ltr_xml)
    TOKEN = root.findtext('./credentials/token')
    SIGN = root.findtext('./credentials/sign')
    
    
    # Obtener puntos de venta
    puntos_venta = obtener_ptos_vta(TOKEN, SIGN, CUIT)
    
    # Obtener tipos comprobante
    tipos_comprobante = obtener_tipos_comprobantes(TOKEN, SIGN, CUIT)
    
    
    # 3) Último autorizado y próximo número
    #ultimo = ultimo_autorizado(TOKEN, SIGN, CUIT, 3, 11)
    
    print (f'[ULTIMO] {ultimo}')

main()
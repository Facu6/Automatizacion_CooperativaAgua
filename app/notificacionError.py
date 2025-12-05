import os
import smtplib
import ssl
import logging

from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from dotenv import load_dotenv                                      



# ==================================
# ====== CONFIGURACIÓN LOGGER ======
# ==================================
logger = logging.getLogger(__name__)


# ==============================
# ====== IMPORTACIÓN .ENV ======
# ==============================
load_dotenv()

GMAIL_USER = os.getenv('GMAIL_USER')
GMAIL_APP_PASS = os.getenv('GMAIL_APP_PASS')
GMAIL_TO = os.getenv('GMAIL_TO')


# =======================
# ====== FUNCIONES ======
# =======================

def notificate_error(subject: str, body_html: str, to: str = GMAIL_TO):
    """
    Envía un correo electrónico HTML usando Gmail desde Python.
    Requiere GMAIL_USER y GMAIL_APP_PASS configurados en ".env".
    """
    
    # Si no posee "GMAI_USER" o "GMAIL_APP_PASS" larga error
    if not GMAIL_USER or not GMAIL_APP_PASS:
        logger.error('[NOTIFICACIÓN] "GMAIL_USER" o "GMAIL_APP_PASS" no configurados.')
        return
    
    msg = MIMEMultipart('alternative')
    msg['Subject'] = subject
    msg['From'] = GMAIL_USER
    msg['To'] = to
    
    mime_body = MIMEText(body_html, 'html')
    msg.attach(mime_body)
    
    context = ssl.create_default_context()
    
    try:
        with smtplib.SMTP_SSL('smtp.gmail.com', 465, context=context) as server:
            server.login(GMAIL_USER, GMAIL_APP_PASS)
            server.sendmail(GMAIL_USER, to, msg.as_string())
            
        logger.info(f'[NOTIFICACIÓN] Email enviado a {to}')

    except Exception as e:
        logger.exception(f'[NOTIFICACIÓN] Error enviando mail: {e}')



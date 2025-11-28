import subprocess
import shlex
import os
import sys


# Obtenemos la carpeta donde se encuentra el script "main_testeo" y la función "detect_changes_and_debounce_loop"
sys.path.append('/opt/project/app')

# Importamos la función 
from main_testeo import detect_changes_and_debounce_loop



def run_main_with_path(pdf_path: str, celularUsuario: str):
    """
    Llama a tu Scripts/main.py con la ruta del PDF.
    Si tu main.py usa otros flags (p.ej. --carpeta, --tipo), ajustalo acá.
    """
    
    # Definimos la ruta raíz del projecto
    project_root = "/opt/project"
    
    # Definimos la ruta donde se encuentra el script "main.py" correspondiente a la carpeta "Scripts" (el que maneja la lógica de comprobantes de pago)
    script_path = os.path.join(project_root, "Scripts", "main.py")
    
    # Definimos "celularUsuario"
    celularUsuario = str(celularUsuario).strip()
    
    # Definimos el cmd que se le pasará a "main.py"
    cmd = f"python3 {script_path} --pdf '{pdf_path}' --celularUsuario '{celularUsuario}'"
    
    subprocess.Popen(shlex.split(cmd))


def run_procesar_pago():
    """
    Llama a "app/main_testeo.py" para ejecutar el flujo de procesar el pago mediante la función "detect_changes_and_debounce_loop":
    - Corroborá que los datos extraídos del comprobante pago aportado por usuario sean correctos
    - Matchea datos de comprobante con Base de Datos para obtener datos del "Titular" y "Usuario"
    - Emite la factura en ARCA
    - Crea el PDF de la factura
    - Carga el PDF en Drive
    """
    detect_changes_and_debounce_loop()
    
    
    
    
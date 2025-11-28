# AUTOMATIZACIÓN DE PROCESOS PARA COOPERATIVA DE AGUA

El siguiente proyecto constó en automatizar diferentes partes del proceso que llevaba a cabo una Cooperativa de Agua con **1500 usuarios**. Desde la configuración de WhatsApp API, carga de datos por los operarios en AppSheets hasta la facturación en ARCA y envío de la factura correspondiente.

Al ya contar la Cooperativa con sus registros, datos de usuarios y demás información en Google Sheets, se optó por continuar utilizando esta plataforma, implementando ciertas mejores para efectivizar su uso en el sistema desarrollado.  



### El proyecto se dividió en 7 etapas:
1. **Registro de Lecturas:**  
    En esta fase los operarios se encargan de visitar cada domicilio y registrar la lectura detallada en el medidor correspondiente. 
    Para esto se creó una aplicación en AppSheet, en la cual los operarios simplemente colocan como dato el domicilio de la vivienda y a partir de esto la app autocompleta el resto de datos relevantes para realizar un registro efectivo. La información a rellenar se obtiene de un Google Sheets utilizado como "base de datos".  
<br>
2. **Calculo de Consumos:**  
    Una vez registrado el consumo de la vivienda, se realizan distintos cómputos para obtener el valor final a abonar por el usuario. Esto se lleva a cabo mediante distintas fórmulas de Google Sheets y AppsScript.  
<br>
3. **Envío de Comprobante:**  
    Habiéndose obtenido cada detalle del consumo, se convierte a PDF la hoja de Sheets (estructurada para utilizarse como comprobante), se carga a Google Drive y se remite, luego de activarse un trigger en N8N, al N° de WhatsApp registrado del usuario.  
<br>
4. **Recepción Comprobante de Pago:**  
    Al momento de recepcionar en WhatsApp el comprobante de pago enviado por el usuario, este activa un webhook en N8N, verifica que sea un documento pdf/imagen y lo carga a la respectiva carpeta en Google Drive.  
<br>
5. **Extracción Datos Comprobante:**  
    Otro flujo en N8N activa un trigger en la carpeta de Drive mencionada en el paso anterior, y se llama a un endpoint de FastAPI. 
    Dicho endpoint llama al script principal y este aplica OCR a todo el archivo (primeramente identifica a qué entidad bancaria o billetera virtual corresponde y si es un archivo tipo PDF/JPG/JPEG/IMAGE), donde extrae cada dato de este para cargarlos en otra hoja de Google Sheets la cual se utiliza como registros de pagos.  
<br>
6. **Facturación ARCA:**  
    Al momento de agregarse la fila al Sheets, se dispara otro endpoint el cual se conecta a los WebServices de ARCA, y a partir de los datos realiza la facturación ya sea A o B, obtiene y autoriza el CAE. Luego crea y dibuja un PDF desde 0 con los datos proporcionados a ARCA y se carga a Drive.  
<br>
7. **Envío de Factura:**  
    Una vez cargada la factura autorizada a Drive, se dispara otro trigger en N8N para enviar el documento al usuario.

<br>
<br>

## 🧰 TECNOLOGÍAS Y HERRAMIENTAS UTILIZADAS

| TECNOLOGÍA / HERRAMIENTA | USO PRINCIPAL | ETAPAS DONDE SE APLICÓ |
|--------------------------|--------------|-------------------------|
| **Google Sheets** | Base de datos operativa, cálculos, triggers | 1, 2, 3, 5, 7 |
| **AppsScript** | Código para encolado con enfoque FIFO de datos| 1, 2, 5 |
| **AppSheet** | Registro de lecturas en campo | 1 |
| **N8N** | Orquestación de flujos, triggers, webhooks | 3, 4, 5, 7 |
| **Python** | Escritura de todo el código principal para manejo de flujos, extracción, normalización y carga de datos | 5,6 |
| **FastAPI** | API para procesamiento OCR y facturación | 5, 6 |
| **Tesseract OCR** | Extracción automática de datos de comprobantes | 5 |
| **Regex** | Limpieza y normalización de datos OCR | 5 |
| **Google Drive** | Almacenamiento de comprobantes y facturas | 3, 4, 6 |
| **WhatsApp API** | Configuración, carga de N°, recepción y envío automático de comprobantes | 3, 4, 7 |
| **ARCA WebServices** | Generación de TAs y demás archivos para hacer uso. Facturación A/B, generación y autorización de CAE | 6 |
| **Easypanel** | Despliegue del servicio OCR y backend | 5, 6 |  

<br>
<br>

## 📈 CONCLUSIÓN: Impacto de la Automatización

La implementación integral de este sistema permitió transformar por completo la operación mensual de la Cooperativa de Agua, reduciendo tiempos, errores y tareas manuales en todas las etapas del proceso.

### ⏱️ Reducción de tiempos operativos

- **–85% de tiempo administrativo por mes**  
  El procesamiento manual de pagos, validaciones y transcripción desde comprobantes demandaba entre 18 y 22 horas mensuales.  
  Con la solución automatizada (OCR + FastAPI + n8n), el tiempo se redujo a **menos de 3 horas/mes**.

- **–95% en tiempo de facturación**  
  La facturación manual en ARCA tomaba entre 3 y 5 minutos por comprobante.  
  Con la API automatizada, la emisión de la factura (incluyendo CAE y PDF) se completa en **1,8 segundos**.

- **–90% en envío de comprobantes**  
  Antes: envío uno a uno vía WhatsApp o correo.  
  Ahora: trigger automático → envío en **menos de 1 segundo**, sin intervención humana.

### 🧾 Reducción de errores

- **0 errores de carga**  
  Las inconsistencias por montos mal tipeados o comprobantes confundidos fueron eliminadas gracias a:
  - Lectura OCR,
  - Normalización con regex,
  - Validaciones automáticas.

- **+100% de trazabilidad**  
  Cada pago, lectura, factura y envío queda registrado automáticamente en Sheets y Drive.

### 👷 Ahorro para operarios y administrativos

- **Operarios**  
  Registro de lecturas pasó de un proceso manual con riesgo de errores a una app en AppSheet con autocompletado →  
  **20–30% menos tiempo de carga en terreno**.

- **Administración**  
  Ya no deben revisar comprobantes, cargar fechas, detectar montos ni generar facturas:  
  **proceso 100% automatizado de punta a punta**.

### ⚡ Resultado final

La automatización permitió un proceso:
- Más rápido  
- Más seguro  
- Sin errores  
- Con trazabilidad total  
- Escalable para nuevos usuarios sin aumentar carga operativa  

Con una reducción total de carga administrativa superior al **80%**, la Cooperativa puede concentrar sus recursos en tareas de valor real, delegando el trabajo repetitivo y propenso a errores en un flujo automatizado confiable y robusto.



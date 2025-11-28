FROM python:3.11-slim

# Instalar dependencias del sistema necesarias para cv2, tesseract, etc.
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        libgl1 \
        tesseract-ocr \
        tesseract-ocr-spa \
    && rm -rf /var/lib/apt/lists/*

# todo el proyecto vivirá aquí:
WORKDIR /opt/project

# (opcional pero más eficiente) copiar primero requirements e instalarlos
COPY requirements.txt /opt/project/requirements.txt
RUN pip install --no-cache-dir -r /opt/project/requirements.txt

# luego copiar el resto del código
COPY . /opt/project/

# carpeta para PDFs y logs persistentes
RUN mkdir -p /data
VOLUME ["/data"]

EXPOSE 5000

CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","5000","--proxy-headers","--forwarded-allow-ips=*"]





# DOCKERFILE TOTALMENTE FUNCIONAL (SALVO LIBRERIAS CV2, TESSERACT) 
# HASTA 27/11

# FROM python:3.11-slim

# # todo el proyecto vivirá aquí:
# WORKDIR /opt/project

# # copia TODO lo del ZIP al contenedor
# # (app/ con FastAPI y Scripts/ con tu procesador)
# COPY . /opt/project/

# # instala dependencias (las de tu API y/o las que use Scripts/)
# COPY requirements.txt /opt/project/requirements.txt
# RUN pip install --no-cache-dir -r /opt/project/requirements.txt

# # carpeta para PDFs y logs persistentes
# RUN mkdir -p /data
# VOLUME ["/data"]

# EXPOSE 5000
# CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","5000","--proxy-headers","--forwarded-allow-ips=*"]

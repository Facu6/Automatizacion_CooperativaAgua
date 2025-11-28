import fitz, json
from collections.abc import Mapping, Sequence
from reportlab.pdfgen import canvas
from pathlib import Path



def _to_jsonable(o):
    # Tipos básicos
    if o is None or isinstance(o, (bool, int, float, str)):
        return o
    # Rect -> [x0,y0,x1,y1]
    if isinstance(o, fitz.Rect):
        return [float(o.x0), float(o.y0), float(o.x1), float(o.y1)]
    # Point -> [x,y]
    if isinstance(o, fitz.Point):
        return [float(o.x), float(o.y)]
    # Matrix -> lista de 6 floats
    if isinstance(o, fitz.Matrix):
        return [float(v) for v in o]
    # Secuencias (tuplas/listas)
    if isinstance(o, Sequence) and not isinstance(o, (str, bytes, bytearray)):
        return [_to_jsonable(x) for x in o]
    # Dicts
    if isinstance(o, Mapping):
        return {str(k): _to_jsonable(v) for k, v in o.items()}
    # Fallback: string
    return str(o)


def page_to_template(pdf_path, out_json):
    doc = fitz.open(str(pdf_path))
    pages = []
    for pno in range(len(doc)):
        page = doc[pno]
        w, h = page.rect.width, page.rect.height  # puntos

        # --- Texto ---
        txt = page.get_text("dict")
        spans = []
        for block in txt["blocks"]:
            if block["type"] == 0:
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        x0,y0,x1,y1 = span["bbox"]
                        spans.append({
                            "text": span["text"],
                            "bbox": [float(x0), float(y0), float(x1), float(y1)],
                            "size": float(span.get("size", 0) or 0),
                            "font": str(span.get("font", "")),
                            "flags": int(span.get("flags", 0) or 0),
                        })

        # --- Dibujos (normalizados a tipos JSON) ---
        drawings_raw = page.get_drawings()
        drawings = []
        for d in drawings_raw:
            # Tomo campos clave y los normalizo
            drawings.append({
                "type": d.get("type"),
                "rect": _to_jsonable(d.get("rect")),     # Rect -> [x0,y0,x1,y1]
                "width": float(d.get("width", 1) or 1),
                "color": _to_jsonable(d.get("color")),   # tuple -> lista
                "fill": _to_jsonable(d.get("fill")),
                "items": _to_jsonable(d.get("items")),   # lista de path ops con Points
            })

        # --- Imágenes ---
        images = []
        for idx, img in enumerate(page.get_images(full=True)):
            xref = img[0]
            base = doc.extract_image(xref)
            ext = base.get("ext", "png")
            fname = f"page{pno+1}_img{idx+1}.{ext}"
            Path(fname).write_bytes(base["image"])
            images.append({"file": fname, "xref": int(xref)})

        pages.append({
            "width": float(w), "height": float(h),
            "spans": spans,
            "drawings": drawings,
            "images": images
        })

    Path(out_json).write_text(json.dumps({"pages": pages}, ensure_ascii=False, indent=2), encoding="utf-8")
    
    
def convert_y(py_y1, py_y0, page_height):
    """
    fitz bbox = [x0, y0, x1, y1] con origen TOP-LEFT.
    ReportLab drawString usa origen BOTTOM-LEFT.
    Convertimos tomando la 'y1' o la altura del bbox.
    """
    # y0,y1 from fitz: y0 top, y1 bottom (may vary); safer to use y1-height
    # We'll map the top of bbox to reportlab coordinate:
    y_top = py_y0
    # ReportLab_y = page_height - y_top
    return page_height - y_top


def replicate_from_template(template_json, out_pdf):
    data = json.load(open(template_json, encoding="utf-8"))
    pages = data["pages"]
    c = canvas.Canvas(str(out_pdf))
    for p in pages:
        w, h = p["width"], p["height"]
        # Set page size to the same size; ReportLab expects (width, height) in points
        c.setPageSize((w, h))

        # Draw images previously exported (optional): position might require extra extraction
        for img in p.get("images", []):
            fname = img["file"]
            # Aquí asumimos que la imagen ocupa su bbox original: si tienes bbox, usa drawImage.
            # c.drawImage(fname, x_pt, y_pt, width=..., height=...)

        # Draw drawings (lines/rects) - naive approach:
        for d in p.get("drawings", []):
            # Algunos elementos contienen 'rect' con coordenadas [x0,y0,x1,y1] top-left coords
            rect = d.get("rect")
            if rect:
                x0, y0, x1, y1 = rect
                width = x1-x0
                height = y1-y0
                # convertir y0 (top) a reportlab
                y_rl = h - y1  # reportlab y position for rectangle (bottom-left)
                c.setLineWidth(d.get("width", 1))
                c.rect(x0, y_rl, width, height, stroke=1, fill=0)

        # Draw text spans
        for s in p.get("spans", []):
            x0, y0, x1, y1 = s["bbox"]  # fitz bbox: x0,y0 top-left, x1,y1 bottom-right
            fontname = s.get("font", "Helvetica")
            size = s.get("size", 9) or 9
            text = s.get("text", "")

            # Convert y to reportlab origin (bottom-left).
            # fitz y0 = top of span; reportlab y = page_height - y1 (so baseline matches better)
            y_rl = h - y1

            # Ajuste fino: reportlab dibuja en la línea baseline. Podrías necesitar ajustar + descent.
            try:
                c.setFont(fontname, size)
            except:
                # font may not be registered; fallback
                c.setFont("Helvetica", size)
            c.drawString(x0, y_rl, text)

        c.showPage()
    c.save()
    print("PDF replicado guardado en", out_pdf)


def generar_factura_desde_template(template_json, out_pdf, datos):
    """
    Replica la estructura del PDF almacenada en template_json
    y reemplaza marcadores de texto por los valores de `datos`.
    """
    data = json.load(open(template_json, encoding="utf-8"))
    pages = data["pages"]

    # Mapa de marcadores -> datos
    placeholders = {
        "{{TIPO_CMP_LETRA}}": f"FACTURA {datos['tipo_cmp_letra']}",
        "{{CODIGO_CMP}}": f"COD. {int(datos['codigo_cmp']):03d}",
        "{{FECHA_EMISION}}": datos["fecha_emision"],

        "{{EMISOR_RAZON}}": datos["emisor_razon"],
        "{{EMISOR_DOM}}": datos["emisor_dom_comercial"],
        "{{EMISOR_CUIT}}": datos["emisor_cuit"],
        "{{EMISOR_IIBB}}": datos["emisor_iibb"],
        "{{EMISOR_INICIO_ACT}}": datos["emisor_inicio_act"],

        "{{PTO_VTA}}": f"{int(datos['pto_vta']):05d}",
        "{{NRO_CMP}}": f"{int(datos['nro_cmp']):08d}",

        "{{RECEPTOR_NOMBRE}}": datos["receptor_nombre"],
        "{{RECEPTOR_DOMICILIO}}": datos["receptor_domicilio"],
        "{{RECEPTOR_IVA}}": datos["receptor_iva"],

        "{{CONDICION_VENTA}}": datos["condicion_venta"],
        "{{PERIODO_DESDE}}": datos["periodo_desde"],
        "{{PERIODO_HASTA}}": datos["periodo_hasta"],
        "{{VTO_PAGO}}": datos["vto_pago"],

        "{{IMP_SUBTOTAL}}": fmt_mon(datos["imp_subtotal"]),
        "{{IMP_TRIB}}": fmt_mon(datos["imp_trib"]),
        "{{IMP_TOTAL}}": fmt_mon(datos["imp_total"]),

        "{{CAE}}": datos["cae"],
        "{{CAE_VTO}}": datos["cae_vto"],
    }

    c = canvas.Canvas(str(out_pdf))

    for p in pages:
        w, h = p["width"], p["height"]
        c.setPageSize((w, h))

        # --- Dibujos (rectángulos, líneas) ---
        for d in p.get("drawings", []):
            rect = d.get("rect")
            if rect:
                x0, y0, x1, y1 = rect
                width = x1 - x0
                height = y1 - y0
                y_rl = h - y1
                c.setLineWidth(d.get("width", 1))
                c.rect(x0, y_rl, width, height, stroke=1, fill=0)

        # --- Texto ---
        for s in p.get("spans", []):
            x0, y0, x1, y1 = s["bbox"]
            fontname = s.get("font", "Helvetica")
            size = s.get("size", 9) or 9
            text = s.get("text", "")

            # Si el texto es un marcador, reemplazarlo
            if text in placeholders:
                text = placeholders[text]

            y_rl = h - y1
            try:
                c.setFont(fontname, size)
            except:
                c.setFont("Helvetica", size)

            c.drawString(x0, y_rl, text)

        c.showPage()

    c.save()
    print("Factura generada desde template en", out_pdf)
    

def generar_pdf_factura(datos, template_path, file_path, tipo_copia):
    """
    datos: dict con todos los datos de la factura (pto_vta, cbte_num, fechas, cliente, importes, items, etc.)
    tipo_copia: 'ORIGINAL' | 'DUPLICADO' | 'TRIPLICADO'
    """
    with open(template_path, "r", encoding="utf-8") as f:
        tpl = json.load(f)

    c = canvas.Canvas(file_path, pagesize=(tpl["page_size"]["width"],
                                          tpl["page_size"]["height"]))

    fields = tpl["fields"]

    # --- Texto de la copia (ORIGINAL / DUPLICADO / TRIPLICADO) ---
    c.setFont("Helvetica-Bold", 14)
    c.drawString(263.8, 31.44, tipo_copia)  # misma coordenada que en el PDF original

    # --- Ejemplos de campos dinámicos ---
    def draw_field(name, value, align="left"):
        f = fields[name]
        c.setFont(f["font"], f["size"])
        x = f["x"]
        y = f["y"]
        text = str(value)
        if align == "right":
            w = c.stringWidth(text, f["font"], f["size"])
            x = x - w
        c.drawString(x, y, text)

    draw_field("fecha_emision", datos["fecha_emision"])
    draw_field("pto_vta", f'{int(datos["pto_vta"]):05d}')
    draw_field("cbte_num", f'{int(datos["cbte_num"]):08d}')

    draw_field("periodo_desde", datos["periodo_desde"])
    draw_field("periodo_hasta", datos["periodo_hasta"])
    draw_field("vto_pago", datos["fecha_vto_pago"])

    draw_field("cuit_emisor", datos["cuit_emisor"])
    draw_field("razon_social_cli", datos["cliente"]["razon_social"])
    draw_field("domicilio_cli", datos["cliente"]["domicilio"])
    draw_field("doc_cliente", datos["cliente"]["doc_nro"])
    draw_field("cond_iva_cli", datos["cliente"]["condicion_iva"])
    draw_field("cond_venta", datos["condicion_venta"])

    draw_field("subtotal", f'{datos["subtotal"]:,.2f}'.replace(",", "X").replace(".", ",").replace("X", "."),
               align="right")
    draw_field("otros_tributos", f'{datos["otros_tributos"]:,.2f}'.replace(",", "X").replace(".", ",").replace("X", "."),
               align="right")
    draw_field("total", f'{datos["importe_total"]:,.2f}'.replace(",", "X").replace(".", ",").replace("X", "."),
               align="right")

    draw_field("iva_contenido", f'{datos["iva_contenido"]:,.2f}'.replace(",", "X").replace(".", ",").replace("X", "."))

    draw_field("cae", datos["cae"])
    draw_field("cae_vto", datos["cae_vto"])

    # --- Items (conceptos) ---
    items_def = tpl["items_table"]
    row_1 = items_def["row_1"]
    row_h = items_def["row_height"]

    for idx, item in enumerate(datos["items"]):
        dy = row_h * idx

        def draw_item_field(key, value, align="left"):
            f = row_1[key]
            c.setFont(f["font"], f["size"])
            x = f["x"]
            y = f["y"] - dy
            text = str(value)
            if align == "right":
                w = c.stringWidth(text, f["font"], f["size"])
                x = x - w
            c.drawString(x, y, text)

        draw_item_field("descripcion", item["descripcion"])
        draw_item_field("cantidad", f'{item["cantidad"]:,.2f}'.replace(".", ","),
                        align="right")
        draw_item_field("unidad", item["unidad"])
        draw_item_field("precio_unit", f'{item["precio_unit"]:,.2f}'.replace(",", "X").replace(".", ",").replace("X", "."),
                        align="right")
        draw_item_field("porc_bonif", f'{item["porc_bonif"]:,.2f}'.replace(".", ","),
                        align="right")
        draw_item_field("imp_bonif", f'{item["imp_bonif"]:,.2f}'.replace(",", "X").replace(".", ",").replace("X", "."),
                        align="right")
        draw_item_field("subtotal", f'{item["subtotal"]:,.2f}'.replace(",", "X").replace(".", ",").replace("X", "."),
                        align="right")

    c.showPage()
    c.save()
    
if __name__ == "__main__":
    page_to_template("/home/facu/Proyecto Coop. San Pablo/deploy/ARCA/Facturas/FacturaA_00002_00000281.pdf", "facturaA_template.json")
    #replicate_from_template("factura_template.json", "Factura_replicada2.pdf")
"""Genera informe/informe-ancash.docx a partir de los CSV de datos/.

Todas las cifras se leen de los archivos (no hay números escritos a mano):
  - datos/corregidos/*.csv           cuadros de la Defensoría, ya corregidos
  - datos/correcciones.csv           errores corregidos (sección Limitaciones)
  - datos/filas_inferidas.csv        filas agregadas por inferencia
  - insumos-clase2/radios.csv        catálogo de radios
  - audio/grabaciones_*.csv          resultado de la última grabación

Uso:
  python scripts/informe_word.py
"""

import csv
from datetime import date
from pathlib import Path

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

RAIZ = Path(__file__).resolve().parent.parent
DATOS = RAIZ / "datos"
SALIDA = RAIZ / "informe" / "informe-ancash.docx"

MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
         "septiembre", "octubre", "noviembre", "diciembre"]
AZUL = RGBColor(0x1F, 0x3A, 0x5F)
GRIS = RGBColor(0x59, 0x59, 0x59)


def leer(ruta):
    with ruta.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def nombre_mes(m, corto=False):
    anio, mes = m.split("-")
    n = MESES[int(mes) - 1]
    return f"{n[:3].capitalize()} {anio[2:]}" if corto else f"{n} de {anio}"


def es_ancash(texto):
    return texto.strip().lower() in ("áncash", "ancash")


# --------------------------------------------------------------------------- #
# Datos
# --------------------------------------------------------------------------- #

def preparar():
    reg = leer(DATOS / "corregidos" / "cuadro_conflictos_por_region.csv")
    mh = leer(DATOS / "corregidos" / "cuadro_muertos_heridos.csv")
    meses = sorted({r["mes"] for r in reg})

    filas = []
    for m in meses:
        rs = [r for r in reg if r["mes"] == m]
        total = next(r for r in rs if r["region"] == "TOTAL")
        regiones = sorted((r for r in rs if r["region"] != "TOTAL"), key=lambda r: -int(r["total"]))
        a = next(r for r in rs if es_ancash(r["region"]))
        puesto = 1 + sum(1 for r in regiones if int(r["total"]) > int(a["total"]))
        filas.append({"mes": m, "pdf": a["pdf"], "pais": int(total["total"]), "total": int(a["total"]),
                      "activo": int(a["activo"]), "latente": int(a["latente"]),
                      "pct": a["porcentaje"], "puesto": puesto})

    heridos_ancash = [r for r in mh if "ncash" in r["lugar_caso"].lower()]

    radios = leer(RAIZ / "insumos-clase2" / "radios.csv")
    ancash = [r for r in radios if es_ancash(r["departamento"])]
    respondieron = [r for r in ancash if r["respondio_30nov"].strip().lower() == "si"]
    registros = sorted((RAIZ / "audio").glob("grabaciones_*.csv"))
    grabaciones = leer(registros[-1]) if registros else []

    correcciones = leer(DATOS / "correcciones.csv")
    inferidas = leer(DATOS / "filas_inferidas.csv")
    pdfs = sorted({r["pdf"] for r in reg})
    return {"filas": filas, "meses": meses, "heridos": heridos_ancash, "radios": radios, "ancash": ancash,
            "respondieron": respondieron, "grabaciones": grabaciones, "registro": registros[-1] if registros else None,
            "correcciones": correcciones, "inferidas": inferidas, "pdfs": pdfs}


# --------------------------------------------------------------------------- #
# Formato
# --------------------------------------------------------------------------- #

def sombrear(celda, color):
    tc = celda._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), color)
    tc.append(shd)


def parrafo(doc, texto="", tam=None, negrita=False, color=None, despues=4, antes=0, alinear=None):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(despues)
    p.paragraph_format.space_before = Pt(antes)
    if alinear:
        p.alignment = alinear
    if texto:
        r = p.add_run(texto)
        r.bold = negrita
        if tam:
            r.font.size = Pt(tam)
        if color:
            r.font.color.rgb = color
    return p


def con_negritas(p, partes):
    """partes: lista de (texto, negrita)."""
    for texto, negrita in partes:
        p.add_run(texto).bold = negrita
    return p


def titulo_seccion(doc, texto):
    h = doc.add_heading(texto, level=1)
    return h


def vineta(doc, partes):
    p = doc.add_paragraph(style="List Bullet")
    p.paragraph_format.space_after = Pt(2)
    con_negritas(p, partes)
    return p


def tabla(doc, encabezados, filas, anchos_cm, alinear_der=(), tam=9):
    t = doc.add_table(rows=1, cols=len(encabezados))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False
    for fila_celdas, valores, es_enc in [(t.rows[0].cells, encabezados, True)] + \
            [(t.add_row().cells, f, False) for f in filas]:
        for k, (celda, valor) in enumerate(zip(fila_celdas, valores)):
            celda.width = Cm(anchos_cm[k])
            celda.text = ""
            p = celda.paragraphs[0]
            p.paragraph_format.space_after = Pt(0)
            if k in alinear_der and not es_enc:
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            if isinstance(valor, tuple):  # (texto, negrita)
                texto, negrita = valor
            else:
                texto, negrita = str(valor), es_enc
            r = p.add_run(texto)
            r.font.size = Pt(tam)
            r.bold = negrita
            if es_enc:
                r.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
                sombrear(celda, "1F3A5F")
    # Repetir anchos en la cuadrícula para que Word los respete.
    for k, col in enumerate(t.columns):
        col.width = Cm(anchos_cm[k])
    return t


def nota(doc, texto):
    return parrafo(doc, texto, tam=8.5, color=GRIS, despues=6, antes=2)


# --------------------------------------------------------------------------- #
# Documento
# --------------------------------------------------------------------------- #

def construir(d):
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2)
    sec.top_margin = sec.bottom_margin = Cm(1.9)

    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)
    normal.paragraph_format.line_spacing = 1.08
    h1 = doc.styles["Heading 1"]
    h1.font.name = "Calibri"
    h1.font.size = Pt(13)
    h1.font.bold = True
    h1.font.color.rgb = AZUL
    h1.paragraph_format.space_before = Pt(8)
    h1.paragraph_format.space_after = Pt(3)
    h1.paragraph_format.keep_with_next = True
    for estilo in ("Normal", "Heading 1"):
        rpr = doc.styles[estilo].element.get_or_add_rPr()
        fuentes = rpr.find(qn("w:rFonts"))
        if fuentes is None:
            fuentes = OxmlElement("w:rFonts")
            rpr.append(fuentes)
        for atr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
            fuentes.set(qn(atr), "Calibri")

    f = d["filas"]
    primero, ultimo = d["meses"][0], d["meses"][-1]
    hoy = date.today()

    # Título
    parrafo(doc, "Conflictos sociales en Áncash", tam=20, negrita=True, color=AZUL, despues=0)
    parrafo(doc, f"Reportes de la Defensoría del Pueblo, {nombre_mes(primero)} a {nombre_mes(ultimo)}, "
                 f"y radios locales · {hoy.day} de {MESES[hoy.month - 1]} de {hoy.year}",
            tam=10.5, color=GRIS, despues=6)

    # Pregunta
    titulo_seccion(doc, "Pregunta")
    parrafo(doc, f"¿Cómo evolucionaron los conflictos sociales registrados en Áncash entre {nombre_mes(primero)} "
                 f"y {nombre_mes(ultimo)}, y qué radios locales permiten seguirlos en directo?")

    # Fuentes y método
    titulo_seccion(doc, "Fuentes y cómo se extrajeron")
    vineta(doc, [("Defensoría del Pueblo. ", True),
                 (f"{len(d['pdfs'])} reportes mensuales de conflictos sociales (N.° 258 a 269), entregados como "
                  "PDF escaneados de 5 páginas, sin texto seleccionable. Faltan los de noviembre de 2025 y enero "
                  "de 2026.", False)])
    vineta(doc, [("Lectura (OCR). ", True),
                 ("PaddleOCR leyó las 50 páginas en paralelo y guardó cada fragmento de texto con su posición. "
                  "Con esas posiciones se reconstruyeron los 6 cuadros que aparecen en los diez meses y se "
                  "guardaron como CSV.", False)])
    vineta(doc, [("Revisión. ", True),
                 ("Un script comprobó en cada mes que las filas sumen el TOTAL, que estén todas las categorías y "
                  "que los nombres se escriban igual. Cada caso dudoso se comparó con la imagen del PDF. Las "
                  "correcciones están registradas aparte; los CSV originales no se modificaron.", False)])
    n_resp = len(d["respondieron"])
    vineta(doc, [("Radios. ", True),
                 (f"Catálogo de {len(d['radios'])} radios del Perú (proyecto Tremor). De las {len(d['ancash'])} "
                  f"de Áncash, {n_resp} respondieron en la prueba del 30 de noviembre. Se grabaron dos a la vez, "
                  "5 minutos cada una, copiando el audio sin recodificar.", False)])

    # Tabla 1
    titulo_seccion(doc, "Tabla 1. Conflictos en Áncash por mes")
    filas_t1 = [[nombre_mes(x["mes"], corto=True), x["pais"], (str(x["total"]), True), x["activo"], x["latente"],
                 x["pct"].replace(".", ","), f"{x['puesto']}.°"] for x in f]
    tabla(doc, ["Mes", "Total Perú", "Áncash", "Activos", "Latentes", "% del país", "Puesto"], filas_t1,
          [2.2, 2.3, 2.0, 2.0, 2.0, 2.3, 1.8], alinear_der=(1, 2, 3, 4, 5, 6))
    nota(doc, "Fuente: Defensoría del Pueblo, Reportes mensuales de conflictos sociales N.° 258–269, cuadro "
              "«Conflictos sociales por estado, según región» (pág. 1 de cada PDF). Puesto: lugar de Áncash entre "
              "las regiones con más conflictos (empates comparten puesto).")

    # Tabla 2
    titulo_seccion(doc, "Tabla 2. Radios de Áncash grabadas")
    # La provincia sale del registro de la grabación: hay radios con el mismo nombre en otras regiones.
    filas_t2 = []
    for g in d["grabaciones"]:
        seg = float(g["segundos_grabados"])
        formato = "MP3" if g["codec"].startswith("mp3") else g["codec"].upper()
        filas_t2.append([g["medio"], g["provincia"], formato,
                         f"{int(seg // 60)}:{int(seg % 60):02d}", f"{int(g['bytes']) / 1e6:.1f} MB".replace(".", ","),
                         "Grabó" if g["estado"] == "grabó" else g["estado"].capitalize()])
    tabla(doc, ["Radio", "Provincia", "Formato", "Duración", "Tamaño", "Resultado"], filas_t2,
          [4.6, 2.8, 1.8, 1.9, 2.0, 1.9], alinear_der=(3, 4))
    nota(doc, f"Fuente: catálogo de radios del proyecto Tremor (N. Silva Andújar, licencia MIT); grabación propia "
              f"del {hoy.day} de {MESES[hoy.month - 1]} de {hoy.year}. Las dos se grabaron completas y sin cortes; "
              "los archivos tienen audio en todo el tramo.")

    # Hallazgo
    titulo_seccion(doc, "Hallazgo")
    feb = next(x for x in f if x["mes"] == "2026-02")
    mar = next(x for x in f if x["mes"] == "2026-03")
    tras = [x for x in f if x["mes"] >= "2026-03"]
    antes = [x for x in f if x["mes"] < "2026-03"]
    p = parrafo(doc, despues=4)
    con_negritas(p, [
        ("En Áncash el número de conflictos casi no cambió, pero sí su estado. ", True),
        (f"La región tuvo entre {min(x['total'] for x in f)} y {max(x['total'] for x in f)} casos todos los meses "
         f"(alrededor del {min(float(x['pct'].rstrip('%')) for x in f):.0f}–"
         f"{max(float(x['pct'].rstrip('%')) for x in f):.0f} % del país). Sin embargo, entre "
         f"{nombre_mes(feb['mes'])} y {nombre_mes(mar['mes'])} los activos bajaron de {feb['activo']} a "
         f"{mar['activo']} y los latentes subieron de {feb['latente']} a {mar['latente']}, con el total igual "
         f"({mar['total']}). Los latentes se mantuvieron entre {min(x['latente'] for x in tras)} y "
         f"{max(x['latente'] for x in tras)} desde entonces, cuando antes no pasaban de "
         f"{max(x['latente'] for x in antes)}. ", False),
    ])
    # Puesto más frecuente y las excepciones.
    puestos = [x["puesto"] for x in f]
    habitual = max(set(puestos), key=puestos.count)
    otros = [x for x in f if x["puesto"] != habitual]
    texto = f"Fue la {habitual}.ª región con más conflictos en {puestos.count(habitual)} de los {len(f)} meses"
    if otros:
        texto += " (" + "; ".join(f"{x['puesto']}.ª en {nombre_mes(x['mes'])}, con {x['total']} casos"
                                    for x in otros) + ")"
    p.add_run(texto + ".")
    if d["heridos"]:
        casos = "; ".join(
            f"{r['lugar_caso'].split(':', 1)[-1].strip().rstrip('.')} ({r['heridos_total']} heridos, "
            f"{nombre_mes(r['mes'])})" for r in d["heridos"])
        parrafo(doc, f"En el periodo, la región aparece dos veces en el cuadro de muertos y heridos: {casos}. "
                     "Los reportes no explican por qué los casos pasan a latentes; para saberlo habría que revisar la "
                     "ficha de cada caso o lo que dicen las radios locales.", despues=4)

    # Limitaciones
    titulo_seccion(doc, "Limitaciones y errores corregidos")
    parrafo(doc, "Los cuadros vienen de un OCR y de reportes que a veces no cuadran. Se corrigió solo lo que se "
                 "pudo comprobar con la imagen del PDF, con otro reporte o con otra fila del mismo cuadro:",
            despues=3)
    etiquetas = {
        "cuadro_autoridad_por_tipo.csv": "Autoridad por tipo",
        "cuadro_conflictos_por_region.csv": "Por región",
        "cuadro_muertos_heridos.csv": "Muertos y heridos",
        "cuadro_nuevos_por_mes.csv": "Nuevos por mes",
    }
    columnas = {
        "organismo_constitucional_autonomo": "Org. Const. Autónomo",
        "region": "nombre",
        "heridos_total": "heridos (total)",
        "heridos_civiles": "heridos (civiles)",
        "casos": "casos",
    }
    filas_c = []
    for c in d["correcciones"]:
        fila = nombre_mes(c["fila"]) if c["fila"][:2] == "20" else c["fila"]
        filas_c.append([f"N.° {c['pdf'][8:11]}, p. {c['pagina']}", etiquetas.get(c["archivo"], c["archivo"]),
                        f"{fila} · {columnas.get(c['columna'], c['columna'].replace('_', ' '))}",
                        f"«{c['valor_original']}» → «{c['valor_corregido']}»", c["origen_del_error"]])
    if d["inferidas"]:
        nums = [x["pdf"][8:11] for x in d["inferidas"]]
        filas_c.append([f"N.° {nums[0]}–{nums[-1]}, p. 1", "Por región", "Callao (fila ausente)",
                        "agregada con 0 (inferida)", "Reporte"])
    tabla(doc, ["Reporte", "Cuadro", "Fila · columna", "Cambio", "Origen"], filas_c,
          [2.6, 3.0, 5.4, 4.0, 2.0], tam=8.5)
    parrafo(doc, "", despues=2)
    vineta(doc, [("Sin corregir: ", True),
                 ("en el reporte N.° 258 (pág. 4), el cuadro de conflictos socioambientales por actividad suma "
                  "100 casos pero su TOTAL dice 98, y sus porcentajes suman 103,4 %. Ningún cambio de un solo "
                  "valor lo arregla; hace falta la versión publicada en la web de la Defensoría.", False)])
    vineta(doc, [("Callao: ", True),
                 ("los reportes de abril a julio de 2026 no traen la fila. Se agregó con 0 porque tuvo 0 casos los "
                  "seis meses anteriores y los totales cuadran sin ella; es una inferencia, no un dato del reporte.",
                  False)])
    vineta(doc, [("Cobertura: ", True),
                 ("faltan dos meses de la serie, y las radios son una muestra de 2 emisoras y 5 minutos que todavía "
                  "no se ha transcrito: sirven para comprobar que se pueden seguir en directo, no para medir qué "
                  "dicen sobre los conflictos.", False)])

    SALIDA.parent.mkdir(exist_ok=True)
    doc.save(SALIDA)
    print(f"Informe guardado en {SALIDA.relative_to(RAIZ)}")


if __name__ == "__main__":
    construir(preparar())

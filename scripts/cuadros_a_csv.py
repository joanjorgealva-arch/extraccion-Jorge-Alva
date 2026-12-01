"""Arma un CSV por cada cuadro que se repite en los diez reportes mensuales.

Lee los .json que dejó scripts/ocr_pdfs.py (texto + posición de cada fragmento)
y escribe en datos/:

  cuadro_conflictos_por_region.csv       Conflictos por estado, según región
  cuadro_autoridad_por_tipo.csv          Conflictos por autoridad competente, según tipo
  cuadro_nuevos_por_mes.csv              Conflictos nuevos registrados, por mes (serie de 13 meses)
  cuadro_conflictos_por_tipo.csv         Conflictos sociales, según tipo
  cuadro_socioambientales_por_actividad.csv  Conflictos socioambientales, según actividad
  cuadro_muertos_heridos.csv             Muertos y/o heridos en conflictos sociales

Los cuadros se reconocen por su título, no por su número (la numeración cambia
entre meses). Los valores se guardan tal como los leyó el OCR (no se corrige
nada). Cuando una fila no encaja con las columnas esperadas, se deja anotado en
la columna "observacion".

Uso:
  python scripts/cuadros_a_csv.py
"""

import csv
import json
import re
import statistics
import unicodedata
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
OCR = RAIZ / "datos" / "ocr"
SALIDA = RAIZ / "datos"

MESES_ABREV = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "set", "oct", "nov", "dic"]

# Un valor de celda: número, porcentaje o guion (sin dato).
RE_VALOR = re.compile(r"^(-|–|\d+(?:[.,]\d+)?%?)$")


def normalizar(texto):
    """Mayúsculas y sin tildes, para comparar títulos."""
    t = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in t if not unicodedata.combining(c)).upper()


# --------------------------------------------------------------------------- #
# Lectura de una página: fragmentos -> fichas (palabras con posición) -> renglones
# --------------------------------------------------------------------------- #

def fichas_de_fragmento(frag):
    """Parte un fragmento en palabras y estima la posición horizontal de cada una."""
    texto = frag["texto"]
    x0, y0, x1, y1 = frag["caja"]
    n = max(len(texto), 1)
    fichas = []
    for m in re.finditer(r"\S+", texto):
        a = x0 + (x1 - x0) * m.start() / n
        b = x0 + (x1 - x0) * m.end() / n
        fichas.append({"t": m.group(), "x0": a, "x1": b, "xc": (a + b) / 2, "y0": y0, "y1": y1})
    return fichas


def renglones_de_pagina(datos):
    """Agrupa los fragmentos de la página en renglones (misma lógica que ocr_pdfs.py)."""
    frags = []
    for f in datos["fragmentos"]:
        if not f["texto"].strip():
            continue
        x0, y0, x1, y1 = f["caja"]
        frags.append({**f, "yc": (y0 + y1) / 2, "alto": y1 - y0})
    frags.sort(key=lambda f: f["yc"])

    renglones = []
    for f in frags:
        if renglones:
            r = renglones[-1]
            if abs(f["yc"] - r["yc"]) < 0.5 * min(f["alto"], r["alto"]):
                r["frags"].append(f)
                n = len(r["frags"])
                r["yc"] = (r["yc"] * (n - 1) + f["yc"]) / n
                continue
        renglones.append({"yc": f["yc"], "alto": f["alto"], "frags": [f]})

    salida = []
    for r in renglones:
        fichas = []
        for f in sorted(r["frags"], key=lambda f: f["caja"][0]):
            fichas.extend(fichas_de_fragmento(f))
        fichas.sort(key=lambda t: t["x0"])
        salida.append({"texto": " ".join(t["t"] for t in fichas), "fichas": fichas, "yc": r["yc"]})
    return salida


def ubicar_cuadro(renglones, patron_titulo):
    """Devuelve (número de cuadro, renglones entre el título y la 'Fuente')."""
    for i, r in enumerate(renglones):
        m = re.match(r"\s*Cuadro\s*N\.?\s*°?\s*(\d+)", r["texto"], re.I)
        if not m:
            continue
        titulo = next((renglones[j]["texto"] for j in range(i + 1, min(i + 3, len(renglones)))), "")
        if re.search(patron_titulo, normalizar(titulo)):
            fin = next(
                (j for j in range(i + 1, len(renglones)) if normalizar(renglones[j]["texto"]).startswith("FUENTE")),
                len(renglones),
            )
            return m.group(1), titulo, renglones[i + 2 : fin]
    return None, None, None


def separar_etiqueta_y_valores(fichas):
    """Etiqueta = palabras antes del primer valor; valores = todo lo que sigue.

    Si entre los valores aparece algo que no es un número (p. ej. una "O" que el
    OCR leyó en lugar de un 0), se conserva tal cual y se marca después.
    """
    primero = next((k for k, t in enumerate(fichas) if RE_VALOR.match(t["t"])), len(fichas))
    etiqueta = " ".join(t["t"] for t in fichas[:primero])
    valores = fichas[primero:]
    return etiqueta, valores


def asignar_columnas(valores, centros):
    """Asigna cada valor a la columna de centro más cercano. Devuelve (celdas, observación)."""
    celdas = [""] * len(centros)
    obs = []
    if len(valores) == len(centros):
        return [v["t"] for v in valores], ""
    for v in valores:
        k = min(range(len(centros)), key=lambda c: abs(v["xc"] - centros[c]))
        if celdas[k]:
            obs.append(f"dos valores en la columna {k + 1} ({celdas[k]} y {v['t']})")
            celdas[k] += " " + v["t"]
        else:
            celdas[k] = v["t"]
    vacias = [str(k + 1) for k, c in enumerate(celdas) if not c]
    if vacias:
        obs.insert(0, f"{len(valores)} de {len(centros)} valores leídos; vacías: col. {', '.join(vacias)}")
    return celdas, "; ".join(obs)


# --------------------------------------------------------------------------- #
# Cuadros de filas simples: etiqueta + N columnas numéricas
# --------------------------------------------------------------------------- #

def extraer_cuadro_simple(renglones, n_cols):
    """Filas desde TOTAL hasta la Fuente. Los centros de columna salen de las filas completas."""
    filas = []
    empezado = False
    for r in renglones:
        etiqueta, valores = separar_etiqueta_y_valores(r["fichas"])
        if not empezado:
            if normalizar(etiqueta).startswith("TOTAL"):
                empezado = True
            else:
                continue
        if not etiqueta and filas:
            # Valores sueltos en un renglón aparte: pertenecen a la fila anterior.
            filas[-1]["valores"].extend(valores)
            continue
        filas.append({"etiqueta": etiqueta, "valores": valores})

    completas = [f["valores"] for f in filas if len(f["valores"]) == n_cols]
    if completas:
        centros = [statistics.median(v[k]["xc"] for v in completas) for k in range(n_cols)]
    else:
        centros = None

    salida = []
    for f in filas:
        if centros:
            celdas, obs = asignar_columnas(f["valores"], centros)
        else:
            celdas = [v["t"] for v in f["valores"]][:n_cols] + [""] * (n_cols - len(f["valores"]))
            obs = "sin filas completas para ubicar columnas"
        if not f["valores"]:
            obs = "fila sin valores"
        raros = [v["t"] for v in f["valores"] if not RE_VALOR.match(v["t"])]
        if raros:
            obs = "; ".join(x for x in [obs, f"valor no numérico leído por el OCR: {', '.join(raros)}"] if x)
        salida.append([f["etiqueta"]] + celdas + [obs])
    return salida


# --------------------------------------------------------------------------- #
# Serie mensual (conflictos nuevos por mes): fila de meses + fila de valores
# --------------------------------------------------------------------------- #

def extraer_serie(renglones, anio, mes):
    fila_meses = None
    for k, r in enumerate(renglones):
        meses = [t for t in r["fichas"] if t["t"].lower()[:3] in MESES_ABREV]
        if len(meses) >= 10:
            fila_meses = (k, meses)
            break
    if not fila_meses:
        return [["", "", "", "no se encontró la fila de meses"]]
    k, meses = fila_meses
    valores = []
    for r in renglones[k + 1 :]:
        vs = [t for t in r["fichas"] if RE_VALOR.match(t["t"])]
        if vs:
            valores = vs
            break
    centros = [t["xc"] for t in meses]
    celdas, obs = asignar_columnas(valores, centros)

    # El último mes de la serie es el mes del reporte; se cuenta hacia atrás.
    salida = []
    n = len(meses)
    for i, (m, v) in enumerate(zip(meses, celdas)):
        atras = n - 1 - i
        a, mm = anio, mes - atras
        while mm <= 0:
            mm += 12
            a -= 1
        salida.append([f"{a}-{mm:02d}", m["t"], v, obs if i == 0 else ""])
    return salida


# --------------------------------------------------------------------------- #
# Muertos y/o heridos: columnas ubicadas por los encabezados, casos en varias líneas
# --------------------------------------------------------------------------- #

def extraer_muertos_heridos(renglones):
    # Encabezados antes de la fila TOTAL.
    enc = []
    for r in renglones:
        if re.match(r"\s*TOTAL\b", r["texto"]):
            break
        enc.extend(r["fichas"])
    totales = sorted(t["xc"] for t in enc if t["t"] == "Total")
    civiles = sorted(t["xc"] for t in enc if t["t"].startswith("Civil"))
    pnp = sorted(t["xc"] for t in enc if t["t"].startswith(("PNP", "FFAA")))
    if len(totales) != 2 or len(civiles) != 2 or not pnp:
        return [["", "", "", "", "", "", "", "no se pudieron ubicar los encabezados"]]
    # "PNP/ FFAA" de muertos queda antes del segundo "Total"; el de heridos, después.
    corte = totales[1]
    pnp_m = [x for x in pnp if x < corte]
    pnp_h = [x for x in pnp if x >= corte]
    centros = [totales[0], civiles[0], statistics.mean(pnp_m) if pnp_m else (civiles[0] + totales[1]) / 2,
               totales[1], civiles[1], statistics.mean(pnp_h) if pnp_h else civiles[1] + (civiles[1] - totales[1])]
    limite_etiqueta = centros[0] - 0.6 * (centros[1] - centros[0])

    filas = []
    empezado = False
    for r in renglones:
        etiqueta_f = [t for t in r["fichas"] if t["xc"] < limite_etiqueta]
        valores = [t for t in r["fichas"] if t["xc"] >= limite_etiqueta and RE_VALOR.match(t["t"])]
        etiqueta = " ".join(t["t"] for t in etiqueta_f)
        nueva = re.match(r"\s*(TOTAL|CASO)\b", normalizar(etiqueta))
        if not empezado:
            if nueva:
                empezado = True
            else:
                continue
        if nueva or not filas:
            filas.append({"etiqueta": etiqueta, "valores": valores})
        else:
            # Continuación del nombre del caso o valores en un renglón aparte.
            if etiqueta and etiqueta not in (":", "-", "."):
                filas[-1]["etiqueta"] += " " + etiqueta
            filas[-1]["valores"].extend(valores)

    salida = []
    for f in filas:
        f["valores"].sort(key=lambda t: t["xc"])
        celdas = [""] * 6
        obs = []
        for v in f["valores"]:
            k = min(range(6), key=lambda c: abs(v["xc"] - centros[c]))
            if celdas[k]:
                obs.append(f"dos valores en la columna {k + 1} ({celdas[k]} y {v['t']})")
                celdas[k] += " " + v["t"]
            else:
                celdas[k] = v["t"]
        salida.append([f["etiqueta"]] + celdas + ["; ".join(obs)])
    return salida


# --------------------------------------------------------------------------- #

CUADROS = [
    {
        "archivo": "cuadro_conflictos_por_region.csv",
        "titulo": r"POR ESTADO, SEGUN REGION",
        "columnas": ["region", "total", "porcentaje", "activo", "latente"],
        "tipo": "simple",
    },
    {
        "archivo": "cuadro_autoridad_por_tipo.csv",
        "titulo": r"POR AUTORIDAD COMPETENTE",
        "columnas": ["tipo", "total", "porcentaje", "gobierno_nacional", "gobierno_regional", "gobierno_local",
                     "poder_judicial", "organismo_constitucional_autonomo", "poder_legislativo"],
        "tipo": "simple",
    },
    {
        "archivo": "cuadro_nuevos_por_mes.csv",
        "titulo": r"SOCIALES NUEVOS REGISTRADOS, POR MES",
        "columnas": ["mes_serie", "etiqueta_mes", "casos"],
        "tipo": "serie",
    },
    {
        "archivo": "cuadro_conflictos_por_tipo.csv",
        "titulo": r"^PERU: CONFLICTOS SOCIALES, SEGUN TIPO",
        "columnas": ["tipo", "casos", "porcentaje"],
        "tipo": "simple",
    },
    {
        "archivo": "cuadro_socioambientales_por_actividad.csv",
        "titulo": r"SOCIOAMBIENTALES, SEGUN ACTIVIDAD",
        "columnas": ["actividad", "casos", "porcentaje"],
        "tipo": "simple",
    },
    {
        "archivo": "cuadro_muertos_heridos.csv",
        "titulo": r"MUERTOS Y/O HERIDOS",
        "columnas": ["lugar_caso", "muertos_total", "muertos_civiles", "muertos_pnp_ffaa",
                     "heridos_total", "heridos_civiles", "heridos_pnp_ffaa"],
        "tipo": "muertos",
    },
]


def main():
    carpetas = sorted(p for p in OCR.iterdir() if p.is_dir())
    paginas = {}
    for c in carpetas:
        m = re.match(r"reporte-(\d+)-(\d{4})-(\d{2})", c.name)
        anio, mes = int(m.group(2)), int(m.group(3))
        for j in sorted(c.glob("pagina-*.json")):
            datos = json.loads(j.read_text(encoding="utf-8"))
            paginas.setdefault(c.name, []).append((anio, mes, datos, renglones_de_pagina(datos)))

    resumen = {}
    for cfg in CUADROS:
        filas_csv = []
        for nombre, lista in paginas.items():
            encontrado = False
            for anio, mes, datos, renglones in lista:
                num, titulo, cuerpo = ubicar_cuadro(renglones, cfg["titulo"])
                if cuerpo is None:
                    continue
                encontrado = True
                n_vals = len(cfg["columnas"]) - 1
                if cfg["tipo"] == "simple":
                    filas = extraer_cuadro_simple(cuerpo, n_vals)
                elif cfg["tipo"] == "serie":
                    filas = extraer_serie(cuerpo, anio, mes)
                else:
                    filas = extraer_muertos_heridos(cuerpo)
                for f in filas:
                    filas_csv.append([f"{anio}-{mes:02d}", datos["pdf"], datos["pagina"], num] + f)
                resumen.setdefault(cfg["archivo"], {})[f"{anio}-{mes:02d}"] = len(filas)
                break
            if not encontrado:
                resumen.setdefault(cfg["archivo"], {})[nombre[12:19]] = 0

        ruta = SALIDA / cfg["archivo"]
        with ruta.open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["mes", "pdf", "pagina", "cuadro_n"] + cfg["columnas"] + ["observacion"])
            w.writerows(filas_csv)

    meses = sorted({m for r in resumen.values() for m in r})
    print("filas por mes".ljust(42) + " ".join(m[2:] for m in meses))
    for archivo, por_mes in resumen.items():
        print(archivo.ljust(42) + " ".join(str(por_mes.get(m, 0)).rjust(5) for m in meses))


if __name__ == "__main__":
    main()

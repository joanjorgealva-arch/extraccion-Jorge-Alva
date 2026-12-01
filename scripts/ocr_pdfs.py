"""Lee con PaddleOCR los PDFs escaneados y guarda el texto de cada página.

Por cada página genera, en datos/ocr/<nombre-del-pdf>/:
  - pagina-NN.txt   el texto, renglón por renglón (de arriba abajo, de izquierda a derecha).
                    Cuando dos fragmentos del mismo renglón están muy separados
                    (por ejemplo, columnas de un cuadro) se unen con " | ".
  - pagina-NN.json  cada fragmento detectado con su texto, confianza y caja,
                    para poder reconstruir los cuadros más adelante.

El trabajo se reparte por páginas entre varios procesos (uno por grupo de núcleos).

Uso:
  python scripts/ocr_pdfs.py                       # todos los PDFs
  python scripts/ocr_pdfs.py --pdf reporte-258     # solo los que contengan ese texto
  python scripts/ocr_pdfs.py --procesos 3 --rehacer
"""

import argparse
import json
import multiprocessing as mp
import os
import time
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
ENTRADA = RAIZ / "insumos-clase2" / "pdfs-escaneados"
SALIDA = RAIZ / "datos" / "ocr"

# Escala de renderizado: las páginas son A4 (595x842 pt) con imágenes de ~1180x1650 px,
# así que 2.0 reproduce la resolución original del escaneo.
ESCALA = 2.0

_ocr = None  # un motor de OCR por proceso


def iniciar_proceso(hilos: int) -> None:
    """Se ejecuta una vez en cada proceso: carga los modelos de PaddleOCR."""
    global _ocr
    os.environ["OMP_NUM_THREADS"] = str(hilos)
    os.environ.setdefault("DISABLE_MODEL_SOURCE_CHECK", "True")
    from paddleocr import PaddleOCR

    _ocr = PaddleOCR(
        # Modelos ligeros: caben varios procesos en 8 GB de RAM.
        text_detection_model_name="PP-OCRv5_mobile_det",
        # Modelo de alfabeto latino: reconoce tildes, ñ, ¿, ¡.
        text_recognition_model_name="latin_PP-OCRv5_mobile_rec",
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        device="cpu",
        cpu_threads=hilos,
        # PaddlePaddle 3.3 falla con oneDNN en estos modelos
        # ("ConvertPirAttribute2RuntimeAttribute not support"), así que se desactiva.
        enable_mkldnn=False,
    )


def agrupar_renglones(cajas, textos):
    """Agrupa los fragmentos que comparten altura en renglones y los ordena."""
    piezas = []
    for caja, texto in zip(cajas, textos):
        if not texto.strip():
            continue
        x0, y0, x1, y1 = (float(v) for v in caja)
        piezas.append({"x0": x0, "x1": x1, "y0": y0, "y1": y1, "yc": (y0 + y1) / 2, "texto": texto.strip()})
    piezas.sort(key=lambda p: p["yc"])

    renglones = []
    for p in piezas:
        alto = p["y1"] - p["y0"]
        if renglones:
            r = renglones[-1]
            # Mismo renglón si su centro cae dentro de la franja vertical del renglón actual.
            if abs(p["yc"] - r["yc"]) < 0.5 * min(alto, r["alto"]):
                r["piezas"].append(p)
                n = len(r["piezas"])
                r["yc"] = (r["yc"] * (n - 1) + p["yc"]) / n
                continue
        renglones.append({"yc": p["yc"], "alto": alto, "piezas": [p]})

    lineas = []
    for r in renglones:
        ps = sorted(r["piezas"], key=lambda p: p["x0"])
        linea = ps[0]["texto"]
        for prev, act in zip(ps, ps[1:]):
            hueco = act["x0"] - prev["x1"]
            # Un hueco mayor que ~1,5 veces la altura de la letra indica otra columna.
            linea += (" | " if hueco > 1.5 * r["alto"] else " ") + act["texto"]
        lineas.append(linea)
    return lineas


def procesar_pagina(tarea):
    """Renderiza una página, la pasa por OCR y escribe sus archivos."""
    import numpy as np
    import pypdfium2 as pdfium

    ruta_pdf, indice, carpeta = tarea
    inicio = time.time()
    pdf = pdfium.PdfDocument(ruta_pdf)
    imagen = pdf[indice].render(scale=ESCALA).to_numpy()  # BGRA/BGR según versión
    pdf.close()
    if imagen.shape[2] == 4:
        imagen = imagen[:, :, :3]
    imagen = np.ascontiguousarray(imagen)

    resultado = _ocr.predict(imagen)[0]
    textos = list(resultado["rec_texts"])
    confianzas = [float(s) for s in resultado["rec_scores"]]
    cajas = [[int(v) for v in caja] for caja in resultado["rec_boxes"]]

    lineas = agrupar_renglones(cajas, textos)
    base = Path(carpeta) / f"pagina-{indice + 1:02d}"
    base.with_suffix(".txt").write_text("\n".join(lineas) + "\n", encoding="utf-8")
    base.with_suffix(".json").write_text(
        json.dumps(
            {
                "pdf": Path(ruta_pdf).name,
                "pagina": indice + 1,
                "ancho": int(imagen.shape[1]),
                "alto": int(imagen.shape[0]),
                "fragmentos": [
                    {"texto": t, "confianza": round(c, 4), "caja": b}
                    for t, c, b in zip(textos, confianzas, cajas)
                ],
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    conf_media = sum(confianzas) / len(confianzas) if confianzas else 0.0
    return Path(ruta_pdf).name, indice + 1, len(lineas), conf_media, time.time() - inicio


def main():
    import pypdfium2 as pdfium

    nucleos = os.cpu_count() or 4
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pdf", nargs="*", help="procesar solo los PDFs cuyo nombre contenga este texto")
    ap.add_argument("--procesos", type=int, default=3, help="procesos en paralelo (cada uno carga sus modelos, ~0,6 GB de RAM)")
    ap.add_argument("--rehacer", action="store_true", help="volver a procesar páginas que ya tienen resultado")
    args = ap.parse_args()

    pdfs = sorted(ENTRADA.glob("*.pdf"))
    if args.pdf:
        pdfs = [p for p in pdfs if any(f in p.name for f in args.pdf)]
    if not pdfs:
        raise SystemExit("No se encontraron PDFs que coincidan.")

    tareas = []
    for ruta in pdfs:
        carpeta = SALIDA / ruta.stem
        carpeta.mkdir(parents=True, exist_ok=True)
        n = len(pdfium.PdfDocument(ruta))
        for i in range(n):
            if args.rehacer or not (carpeta / f"pagina-{i + 1:02d}.txt").exists():
                tareas.append((str(ruta), i, str(carpeta)))

    if not tareas:
        print("Nada que hacer: todas las páginas ya tienen resultado (usa --rehacer para repetir).")
        return

    procesos = max(1, min(args.procesos, len(tareas)))
    hilos = max(1, nucleos // procesos)
    print(f"{len(pdfs)} PDF(s), {len(tareas)} página(s) | {procesos} procesos x {hilos} hilos ({nucleos} hilos de CPU)")

    inicio = time.time()
    with mp.get_context("spawn").Pool(procesos, initializer=iniciar_proceso, initargs=(hilos,)) as pool:
        for k, (nombre, pag, n_lineas, conf, seg) in enumerate(pool.imap_unordered(procesar_pagina, tareas), 1):
            print(f"[{k}/{len(tareas)}] {nombre} p.{pag}: {n_lineas} renglones, confianza media {conf:.3f}, {seg:.1f} s")
    print(f"Terminado en {time.time() - inicio:.1f} s. Resultados en {SALIDA.relative_to(RAIZ)}")


if __name__ == "__main__":
    main()

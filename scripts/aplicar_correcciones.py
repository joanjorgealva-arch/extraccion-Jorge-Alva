"""Aplica datos/correcciones.csv a los CSV de cuadros y escribe datos/corregidos/.

Los CSV de datos/ quedan tal como salieron del OCR. Cada corrección indica el
archivo, el mes, la fila (etiqueta de la fila o mes de la serie), la columna,
el valor original y el corregido. Si el valor original no coincide con lo que
hay en el CSV, el script se detiene en vez de corregir a ciegas.

Además agrega las filas de datos/filas_inferidas.csv: filas que el reporte no
trae y que se deducen de otros meses (por ejemplo, Callao con 0 casos). Cada
una se inserta al final de su mes y se marca como inferida.

En la versión corregida, la columna "observacion" de cada fila tocada o
agregada dice qué se hizo.

Uso:
  python scripts/aplicar_correcciones.py
"""

import csv
from collections import defaultdict
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DATOS = RAIZ / "datos"
SALIDA = DATOS / "corregidos"

# Columna que identifica la fila en cada CSV.
COLUMNA_FILA = {
    "cuadro_conflictos_por_region.csv": "region",
    "cuadro_autoridad_por_tipo.csv": "tipo",
    "cuadro_nuevos_por_mes.csv": "mes_serie",
    "cuadro_conflictos_por_tipo.csv": "tipo",
    "cuadro_socioambientales_por_actividad.csv": "actividad",
    "cuadro_muertos_heridos.csv": "lugar_caso",
}


def main():
    with (DATOS / "correcciones.csv").open(encoding="utf-8") as f:
        correcciones = list(csv.DictReader(f))
    por_archivo = defaultdict(list)
    for c in correcciones:
        por_archivo[c["archivo"]].append(c)

    with (DATOS / "filas_inferidas.csv").open(encoding="utf-8") as f:
        inferidas = list(csv.DictReader(f))
    inferidas_por_archivo = defaultdict(list)
    for fi in inferidas:
        inferidas_por_archivo[fi["archivo"]].append(fi)

    SALIDA.mkdir(exist_ok=True)
    aplicadas = 0
    agregadas = 0
    for archivo, col_fila in COLUMNA_FILA.items():
        with (DATOS / archivo).open(encoding="utf-8") as f:
            lector = csv.DictReader(f)
            campos = lector.fieldnames
            filas = list(lector)

        for c in por_archivo.get(archivo, []):
            objetivo = [r for r in filas if r["mes"] == c["mes"] and r[col_fila] == c["fila"]]
            if len(objetivo) != 1:
                raise SystemExit(f"{archivo} {c['mes']} «{c['fila']}»: se esperaba 1 fila y hay {len(objetivo)}")
            r = objetivo[0]
            if r[c["columna"]] != c["valor_original"]:
                raise SystemExit(
                    f"{archivo} {c['mes']} «{c['fila']}» {c['columna']}: el CSV dice «{r[c['columna']]}», "
                    f"no «{c['valor_original']}». Revisa correcciones.csv."
                )
            r[c["columna"]] = c["valor_corregido"]
            nota = f"corregido {c['columna']}: «{c['valor_original']}» → «{c['valor_corregido']}» ({c['origen_del_error']})"
            r["observacion"] = "; ".join(x for x in [r["observacion"], nota] if x)
            aplicadas += 1

        for fi in inferidas_por_archivo.get(archivo, []):
            if any(r["mes"] == fi["mes"] and r[col_fila] == fi["etiqueta"] for r in filas):
                raise SystemExit(f"{archivo} {fi['mes']}: «{fi['etiqueta']}» ya existe; no se agrega una fila inferida.")
            # Columnas del cuadro: después de mes, pdf, pagina, cuadro_n y la etiqueta, hasta observacion.
            cols_valor = campos[5:-1]
            valores = fi["valores"].split("|")
            if len(valores) != len(cols_valor):
                raise SystemExit(f"{archivo} {fi['mes']}: se esperaban {len(cols_valor)} valores y hay {len(valores)}")
            nueva = {"mes": fi["mes"], "pdf": fi["pdf"], "pagina": fi["pagina"], "cuadro_n": fi["cuadro_n"],
                     col_fila: fi["etiqueta"], **dict(zip(cols_valor, valores)),
                     "observacion": "fila inferida (no está en el reporte); ver datos/filas_inferidas.csv"}
            ultima = max(i for i, r in enumerate(filas) if r["mes"] == fi["mes"])
            filas.insert(ultima + 1, nueva)
            agregadas += 1

        with (SALIDA / archivo).open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=campos)
            w.writeheader()
            w.writerows(filas)

    print(f"{aplicadas} de {len(correcciones)} correcciones aplicadas, {agregadas} de {len(inferidas)} filas inferidas "
          f"agregadas. CSV corregidos en {SALIDA.relative_to(RAIZ)}")


if __name__ == "__main__":
    main()

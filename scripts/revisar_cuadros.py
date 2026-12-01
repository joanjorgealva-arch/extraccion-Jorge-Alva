"""Revisa los CSV de cuadros en datos/ sin modificarlos.

Para cada cuadro y cada mes comprueba:
  1. Sumas: que las filas sumen la fila TOTAL en cada columna, que el total de
     cada fila sea la suma de sus partes y que los porcentajes cuadren.
  2. Categorías: que en cada mes estén todas las categorías que aparecen en
     algún mes.
  3. Nombres: que cada categoría se escriba igual en todos los meses.

Además compara el TOTAL entre cuadros del mismo mes y los valores repetidos de
la serie de conflictos nuevos entre reportes.

Solo lee; imprime la lista de lo que no cuadra con su PDF y página.

Uso:
  python scripts/revisar_cuadros.py                    # revisa datos/
  python scripts/revisar_cuadros.py datos/corregidos   # revisa otra carpeta
"""

import csv
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
DATOS = RAIZ / "datos"

hallazgos = []  # (cuadro, mes, pdf, pagina, tipo, detalle)


def anotar(cuadro, fila_o_mes, tipo, detalle):
    if isinstance(fila_o_mes, dict):
        mes, pdf, pag = fila_o_mes["mes"], fila_o_mes["pdf"], fila_o_mes["pagina"]
    else:
        mes, pdf, pag = fila_o_mes
    hallazgos.append((cuadro, mes, pdf, pag, tipo, detalle))


def leer(nombre):
    with (DATOS / nombre).open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def por_mes(filas):
    d = defaultdict(list)
    for f in filas:
        d[f["mes"]].append(f)
    return dict(sorted(d.items()))


def numero(valor):
    """'12' -> 12, '7.1%' -> 7.1, '-' o '' -> 0. Devuelve None si no es un número."""
    v = valor.strip()
    if v in ("", "-", "–"):
        return 0.0
    v = v.rstrip("%").replace(",", ".")
    try:
        return float(v)
    except ValueError:
        return None


def clave(nombre):
    t = unicodedata.normalize("NFKD", nombre)
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", t).strip().lower()


def fmt(x):
    return str(int(x)) if x == int(x) else f"{x:.1f}"


# --------------------------------------------------------------------------- #
# 1. Sumas
# --------------------------------------------------------------------------- #

def revisar_sumas(cuadro, filas, col_etiqueta, cols_conteo, col_total=None, partes=None, col_pct=None):
    """
    cols_conteo: columnas que deben sumar el valor de la fila TOTAL.
    col_total + partes: en cada fila, col_total debe ser la suma de las partes.
    col_pct: porcentaje de cada fila respecto del TOTAL.
    """
    for mes, fs in por_mes(filas).items():
        total = [f for f in fs if clave(f[col_etiqueta]) == "total"]
        resto = [f for f in fs if clave(f[col_etiqueta]) != "total"]
        if len(total) != 1:
            anotar(cuadro, fs[0], "suma", f"se esperaba una fila TOTAL y hay {len(total)}")
            continue
        t = total[0]

        # Valores ilegibles: se reportan y se excluyen de las sumas.
        ilegibles = set()
        for f in fs:
            for c in cols_conteo + ([col_pct] if col_pct else []):
                if numero(f[c]) is None:
                    ilegibles.add(c)
                    anotar(cuadro, f, "valor ilegible",
                           f"«{f[col_etiqueta]}», columna {c}: «{f[c]}» no es un número; esa columna no se pudo sumar")

        for c in cols_conteo:
            if c in ilegibles:
                continue
            suma = sum(numero(f[c]) for f in resto)
            esperado = numero(t[c])
            if abs(suma - esperado) > 1e-9:
                anotar(cuadro, t, "suma",
                       f"columna {c}: las filas suman {fmt(suma)} y el TOTAL dice {fmt(esperado)} "
                       f"(diferencia {fmt(suma - esperado)})")

        if col_total and partes:
            for f in fs:
                vals = [numero(f[p]) for p in partes]
                tot = numero(f[col_total])
                if tot is None or any(v is None for v in vals):
                    continue
                if abs(sum(vals) - tot) > 1e-9:
                    detalle = " + ".join(fmt(v) for v in vals)
                    anotar(cuadro, f, "suma de la fila",
                           f"«{f[col_etiqueta]}»: {col_total} = {fmt(tot)}, pero {detalle} = {fmt(sum(vals))}")

        if col_pct and col_pct not in ilegibles:
            base = numero(t[col_total or cols_conteo[0]])
            suma_pct = sum(numero(f[col_pct]) for f in resto)
            if abs(suma_pct - 100) > 0.5:
                anotar(cuadro, t, "porcentaje", f"los porcentajes suman {suma_pct:.1f}% (no 100%)")
            for f in resto:
                n = numero(f[col_total or cols_conteo[0]])
                p = numero(f[col_pct])
                if n is None or not base:
                    continue
                calculado = 100 * n / base
                if abs(calculado - p) > 0.15:
                    anotar(cuadro, f, "porcentaje",
                           f"«{f[col_etiqueta]}»: dice {f[col_pct]}, pero {fmt(n)} de {fmt(base)} es {calculado:.1f}%")


# --------------------------------------------------------------------------- #
# 2 y 3. Categorías y nombres
# --------------------------------------------------------------------------- #

def distancia(a, b):
    """Distancia de edición (letras que hay que cambiar, quitar o poner)."""
    previo = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        actual = [i]
        for j, cb in enumerate(b, 1):
            actual.append(min(previo[j] + 1, actual[j - 1] + 1, previo[j - 1] + (ca != cb)))
        previo = actual
    return previo[-1]


def agrupar_nombres(filas, col):
    """Agrupa las formas escritas que son el mismo nombre (tildes, mayúsculas, errores de OCR)."""
    formas = defaultdict(list)  # forma exacta -> filas
    for f in filas:
        formas[f[col].strip()].append(f)

    grupos = []  # cada grupo: lista de formas
    for forma in sorted(formas, key=lambda x: -len(formas[x])):
        k = clave(forma)
        for g in grupos:
            k2 = clave(g[0])
            # Mismo nombre si solo cambian tildes/mayúsculas o una letra cada ~10
            # ("Multiregional" / "Multirregional"), pero no "Pasco" / "Cusco" ni
            # "gobierno nacional" / "gobierno regional".
            if k == k2 or distancia(k, k2) <= max(1, min(len(k), len(k2)) // 10):
                g.append(forma)
                break
        else:
            grupos.append([forma])
    return grupos, formas


def revisar_categorias_y_nombres(cuadro, filas, col):
    meses = por_mes(filas)
    grupos, formas = agrupar_nombres(filas, col)

    for g in grupos:
        filas_g = [f for forma in g for f in formas[forma]]
        nombre = max(g, key=lambda x: len(formas[x]))  # la forma más usada

        presentes = {f["mes"] for f in filas_g}
        for mes, fs in meses.items():
            if mes not in presentes:
                anotar(cuadro, (mes, fs[0]["pdf"], fs[0]["pagina"]), "categoría faltante",
                       f"no aparece «{nombre}» (sí aparece en {len(presentes)} de {len(meses)} meses)")

        repetidas = defaultdict(int)
        for f in filas_g:
            repetidas[f["mes"]] += 1
        for mes, n in repetidas.items():
            if n > 1:
                fs = meses[mes]
                anotar(cuadro, (mes, fs[0]["pdf"], fs[0]["pagina"]), "categoría repetida",
                       f"«{nombre}» aparece {n} veces")

        if len(g) > 1:
            for forma in g:
                if forma == nombre:
                    continue
                for f in formas[forma]:
                    anotar(cuadro, f, "nombre distinto",
                           f"escrito «{forma}»; en los demás meses es «{nombre}»")


# --------------------------------------------------------------------------- #
# Comprobaciones entre cuadros y de la serie mensual
# --------------------------------------------------------------------------- #

def revisar_totales_entre_cuadros(region, autoridad, tipo, actividad):
    def total_de(filas, col_et, col_val):
        return {f["mes"]: (numero(f[col_val]), f) for f in filas if clave(f[col_et]) == "total"}

    t_reg = total_de(region, "region", "total")
    t_aut = total_de(autoridad, "tipo", "total")
    t_tip = total_de(tipo, "tipo", "casos")
    socio = {f["mes"]: (numero(f["casos"]), f) for f in tipo if clave(f["tipo"]) == "socioambiental"}
    t_act = total_de(actividad, "actividad", "casos")

    for mes in sorted(t_reg):
        base, f_reg = t_reg[mes]
        for nombre, d in [("autoridad por tipo", t_aut), ("conflictos por tipo", t_tip)]:
            if mes in d and d[mes][0] != base:
                anotar("entre cuadros", d[mes][1], "total distinto",
                       f"TOTAL de «{nombre}» = {fmt(d[mes][0])}, pero el de «por región» "
                       f"(p. {f_reg['pagina']}) = {fmt(base)}")
        if mes in socio and mes in t_act and socio[mes][0] != t_act[mes][0]:
            anotar("entre cuadros", t_act[mes][1], "total distinto",
                   f"TOTAL de «socioambientales por actividad» = {fmt(t_act[mes][0])}, pero en «conflictos por tipo» "
                   f"(p. {socio[mes][1]['pagina']}) Socioambiental = {fmt(socio[mes][0])}")


def revisar_serie(filas):
    cuadro = "nuevos por mes"
    abrev = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "set", "oct", "nov", "dic"]
    for mes, fs in por_mes(filas).items():
        if len(fs) != 13:
            anotar(cuadro, fs[0], "categoría faltante", f"la serie tiene {len(fs)} meses, no 13")
        for f in fs:
            esperado = abrev[int(f["mes_serie"][5:]) - 1]
            if f["etiqueta_mes"].lower()[:3] != esperado:
                anotar(cuadro, f, "nombre distinto",
                       f"el mes {f['mes_serie']} aparece rotulado «{f['etiqueta_mes']}» (se esperaba «{esperado.capitalize()}»)")
            if numero(f["casos"]) is None:
                anotar(cuadro, f, "valor ilegible", f"{f['mes_serie']}: «{f['casos']}» no es un número")

    # Un mismo mes aparece en varios reportes: el valor debería coincidir.
    valores = defaultdict(list)
    for f in filas:
        valores[f["mes_serie"]].append(f)
    for ms, fs in sorted(valores.items()):
        distintos = {f["casos"] for f in fs}
        if len(distintos) > 1:
            comun = max(distintos, key=lambda v: sum(f["casos"] == v for f in fs))
            for f in fs:
                if f["casos"] != comun:
                    anotar(cuadro, f, "valor distinto entre reportes",
                           f"para {ms} este reporte dice {f['casos']}; los otros {sum(x['casos'] == comun for x in fs)} "
                           f"reportes que traen ese mes dicen {comun}")


# --------------------------------------------------------------------------- #

def main():
    global DATOS
    if len(sys.argv) > 1:
        DATOS = (RAIZ / sys.argv[1]).resolve()
    region = leer("cuadro_conflictos_por_region.csv")
    autoridad = leer("cuadro_autoridad_por_tipo.csv")
    nuevos = leer("cuadro_nuevos_por_mes.csv")
    tipo = leer("cuadro_conflictos_por_tipo.csv")
    actividad = leer("cuadro_socioambientales_por_actividad.csv")
    muertos = leer("cuadro_muertos_heridos.csv")

    revisar_sumas("por región", region, "region", ["total", "activo", "latente"],
                  col_total="total", partes=["activo", "latente"], col_pct="porcentaje")
    partes_aut = ["gobierno_nacional", "gobierno_regional", "gobierno_local",
                  "poder_judicial", "organismo_constitucional_autonomo", "poder_legislativo"]
    revisar_sumas("autoridad por tipo", autoridad, "tipo", ["total"] + partes_aut,
                  col_total="total", partes=partes_aut, col_pct="porcentaje")
    revisar_sumas("conflictos por tipo", tipo, "tipo", ["casos"], col_pct="porcentaje")
    revisar_sumas("socioambientales por actividad", actividad, "actividad", ["casos"], col_pct="porcentaje")

    revisar_sumas("muertos y heridos", muertos, "lugar_caso",
                  ["muertos_total", "muertos_civiles", "muertos_pnp_ffaa",
                   "heridos_total", "heridos_civiles", "heridos_pnp_ffaa"])
    for f in muertos:
        for grupo in ("muertos", "heridos"):
            tot, civ, pnp = (numero(f[f"{grupo}_{c}"]) for c in ("total", "civiles", "pnp_ffaa"))
            if None not in (tot, civ, pnp) and abs(civ + pnp - tot) > 1e-9:
                anotar("muertos y heridos", f, "suma de la fila",
                       f"«{f['lugar_caso']}»: {grupo} total = {fmt(tot)}, pero civiles + PNP/FFAA = "
                       f"{fmt(civ)} + {fmt(pnp)} = {fmt(civ + pnp)}")

    revisar_categorias_y_nombres("por región", region, "region")
    revisar_categorias_y_nombres("autoridad por tipo", autoridad, "tipo")
    revisar_categorias_y_nombres("conflictos por tipo", tipo, "tipo")
    revisar_categorias_y_nombres("socioambientales por actividad", actividad, "actividad")
    # En muertos y heridos los casos cambian cada mes: solo se revisa que esté la fila TOTAL (ver sumas).

    revisar_serie(nuevos)
    revisar_totales_entre_cuadros(region, autoridad, tipo, actividad)

    orden = {"suma": 0, "suma de la fila": 1, "porcentaje": 2, "valor ilegible": 3, "total distinto": 4,
             "valor distinto entre reportes": 5, "categoría faltante": 6, "categoría repetida": 7, "nombre distinto": 8}
    hallazgos.sort(key=lambda h: (orden.get(h[4], 9), h[0], h[1]))
    print(f"{len(hallazgos)} cosas no cuadran\n")
    actual = None
    for cuadro, mes, pdf, pag, tipo_h, detalle in hallazgos:
        if tipo_h != actual:
            print(f"\n## {tipo_h}")
            actual = tipo_h
        print(f"- [{cuadro}] {mes} | {pdf} p.{pag} | {detalle}")


if __name__ == "__main__":
    main()

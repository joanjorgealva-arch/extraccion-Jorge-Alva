"""Graba al mismo tiempo varias radios del catálogo insumos-clase2/radios.csv.

Cada radio se graba en su propio hilo, copiando el audio tal como lo emite la
radio (sin recodificar), durante los segundos indicados. Los archivos quedan en
audio/ con el nombre <AAAAMMDD-HHMM>_<departamento>_<medio>.<ext>, y al final
se escribe audio/grabaciones_<AAAAMMDD-HHMM>.csv con el resultado de cada radio.

Si la conexión se corta, se reintenta hasta completar la duración o agotar el
tiempo límite (duración + 2 minutos).

Uso:
  python scripts/grabar_radios.py --medios "Alegria Radio" "Radio La Voz Del Pueblo"
  python scripts/grabar_radios.py --departamento Ancash --max 2 --segundos 300
"""

import argparse
import csv
import re
import threading
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import av

RAIZ = Path(__file__).resolve().parent.parent
CATALOGO = RAIZ / "insumos-clase2" / "radios.csv"
SALIDA = RAIZ / "audio"

# Extensión según el códec que emite la radio (se copia sin recodificar).
FORMATOS = {"mp3": ("mp3", "mp3"), "mp3float": ("mp3", "mp3"), "aac": ("aac", "adts"), "opus": ("ogg", "ogg"), "vorbis": ("ogg", "ogg")}

OPCIONES_RED = {
    "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "timeout": "15000000",  # 15 s sin datos = conexión caída (microsegundos)
    "rw_timeout": "15000000",
}

impresion = threading.Lock()


def avisar(texto):
    with impresion:
        print(f"[{datetime.now():%H:%M:%S}] {texto}", flush=True)


def simple(texto):
    t = unicodedata.normalize("NFKD", texto)
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    return re.sub(r"[^a-z0-9]+", "-", t).strip("-")


def grabar(radio, segundos, marca):
    """Graba una radio. Devuelve un dict con el resultado."""
    nombre = radio["medio"]
    base = SALIDA / f"{marca}_{simple(radio['departamento'])}_{simple(nombre)}"
    res = {"medio": nombre, "departamento": radio["departamento"], "provincia": radio["provincia"],
           "stream": radio["stream"], "archivo": "", "codec": "", "segundos_grabados": 0.0,
           "bytes": 0, "reconexiones": 0, "estado": "", "error": ""}
    limite = time.monotonic() + segundos + 120
    grabado = 0.0
    salida = None
    salida_stream = None
    intentos = 0

    while grabado < segundos and time.monotonic() < limite:
        intentos += 1
        try:
            entrada = av.open(radio["stream"], options=OPCIONES_RED, timeout=(15, 15))
        except Exception as e:  # noqa: BLE001 - se informa cualquier fallo de conexión
            res["error"] = f"{type(e).__name__}: {e}"[:200]
            avisar(f"{nombre}: no se pudo conectar (intento {intentos}): {res['error']}")
            if salida is None and intentos >= 3:
                break
            time.sleep(3)
            continue

        try:
            audio = next((s for s in entrada.streams if s.type == "audio"), None)
            if audio is None:
                res["error"] = "el stream no tiene audio"
                entrada.close()
                break
            codec = audio.codec_context.name
            if salida is None:
                ext, formato = FORMATOS.get(codec, ("mka", "matroska"))
                res["archivo"] = base.with_suffix("." + ext).name
                res["codec"] = codec
                salida = av.open(str(base.with_suffix("." + ext)), "w", format=formato)
                salida_stream = salida.add_stream_from_template(audio)
                avisar(f"{nombre}: conectado ({codec}, {audio.codec_context.sample_rate} Hz) -> {res['archivo']}")
            else:
                res["reconexiones"] += 1
                avisar(f"{nombre}: reconectado ({res['reconexiones']})")

            inicio_pts = None
            ya_grabado = grabado
            for paquete in entrada.demux(audio):
                if paquete.dts is None or paquete.size == 0:
                    continue
                if inicio_pts is None:
                    inicio_pts = paquete.pts if paquete.pts is not None else paquete.dts
                transcurrido = float((paquete.pts - inicio_pts) * audio.time_base) if paquete.pts is not None else 0.0
                grabado = ya_grabado + transcurrido
                # Las marcas de tiempo se reescriben para que el archivo sea continuo tras una reconexión.
                nuevo = int(round(grabado / float(audio.time_base)))
                paquete.pts = paquete.dts = nuevo
                paquete.stream = salida_stream
                salida.mux(paquete)
                res["bytes"] += paquete.size
                if grabado >= segundos or time.monotonic() >= limite:
                    break
        except Exception as e:  # noqa: BLE001
            res["error"] = f"{type(e).__name__}: {e}"[:200]
            avisar(f"{nombre}: se cortó a los {grabado:.0f} s: {res['error']}")
        finally:
            entrada.close()

    if salida is not None:
        salida.close()
    res["segundos_grabados"] = round(grabado, 1)
    if grabado >= segundos * 0.98:
        res["estado"] = "grabó"
    elif grabado > 0:
        res["estado"] = "incompleta"
    else:
        res["estado"] = "no grabó"
        if res["archivo"] and (SALIDA / res["archivo"]).exists() and res["bytes"] == 0:
            (SALIDA / res["archivo"]).unlink()
            res["archivo"] = ""
    avisar(f"{nombre}: {res['estado']} ({res['segundos_grabados']} s, {res['bytes'] / 1e6:.1f} MB)")
    return res


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--medios", nargs="*", help="nombres exactos de las radios (columna 'medio')")
    ap.add_argument("--departamento", help="si no se dan medios, elegir de este departamento")
    ap.add_argument("--max", type=int, default=2, help="máximo de radios a grabar (por defecto 2)")
    ap.add_argument("--segundos", type=int, default=300, help="duración de cada grabación (por defecto 300 = 5 min)")
    args = ap.parse_args()

    with CATALOGO.open(encoding="utf-8") as f:
        catalogo = list(csv.DictReader(f))
    respondieron = [r for r in catalogo if r["respondio_30nov"].strip().lower() == "si"]

    if args.medios:
        radios = [r for r in catalogo if r["medio"] in args.medios]
        faltan = set(args.medios) - {r["medio"] for r in radios}
        if faltan:
            raise SystemExit(f"No están en el catálogo: {', '.join(sorted(faltan))}")
    elif args.departamento:
        radios = [r for r in respondieron if simple(r["departamento"]) == simple(args.departamento)]
    else:
        raise SystemExit("Indica --medios o --departamento.")
    radios = radios[: args.max]

    SALIDA.mkdir(exist_ok=True)
    marca = datetime.now().strftime("%Y%m%d-%H%M")
    avisar(f"Grabando {len(radios)} radio(s) a la vez durante {args.segundos} s: "
           + ", ".join(r["medio"] for r in radios))
    with ThreadPoolExecutor(max_workers=len(radios)) as pool:
        resultados = list(pool.map(lambda r: grabar(r, args.segundos, marca), radios))

    registro = SALIDA / f"grabaciones_{marca}.csv"
    with registro.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(resultados[0].keys()))
        w.writeheader()
        w.writerows(resultados)

    print("\nResultado:")
    for r in resultados:
        print(f"  {r['estado']:<11} {r['medio']} ({r['provincia']}): {r['segundos_grabados']} s, "
              f"{r['bytes'] / 1e6:.1f} MB, {r['codec'] or '-'} {r['archivo']} {r['error'] if r['estado'] != 'grabó' else ''}")
    print(f"Registro en {registro.relative_to(RAIZ)}")


if __name__ == "__main__":
    main()

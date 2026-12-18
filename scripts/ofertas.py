#!/usr/bin/env python3
"""Registro de ofertas: alta, control de duplicados, cambios de estado y resumen.

Uso (desde cualquier carpeta):
  python scripts/ofertas.py check URL [--empresa X --puesto Y]
  python scripts/ofertas.py add url=... empresa=... puesto=... [campo=valor ...]
  python scripts/ofertas.py import archivo.json
  python scripts/ofertas.py set URL estado=aplicada [campo=valor ...]
  python scripts/ofertas.py list [--estado nueva] [--ajuste alto]
  python scripts/ofertas.py validate
  python scripts/ofertas.py resumen

Un duplicado es la misma URL normalizada o la misma combinación empresa + puesto
(la misma oferta suele aparecer en un agregador y en el sitio original).
Códigos de salida: 0 ok, 1 duplicado o datos inválidos.
"""
import argparse
import collections
import csv
import datetime as dt
import json
import pathlib
import re
import sys
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

CAMPOS = [
    "fecha", "fuente", "empresa", "puesto", "ubicacion", "modalidad", "url",
    "estado", "contacto", "notas", "requisitos", "ajuste", "verificacion",
    "fecha_publicacion", "proximo_paso", "motivo_descarte", "postulada_el",
    "ultima_actualizacion", "presupuesto", "propuestas",
]
# Pipeline freelance: nueva → propuesta_enviada → conversacion → presupuesto_enviado → ganado / perdido.
# Los estados del flujo de empleo siguen valiendo para no romper un ofertas.csv viejo.
ESTADOS = {"nueva", "propuesta_enviada", "conversacion", "presupuesto_enviado", "ganado", "perdido",
           "aplicada", "respondida", "entrevista", "oferta", "rechazada", "descartada"}
AJUSTES = {"", "alto", "medio", "bajo"}
VERIFICACION = {"", "verificada", "parcial", "sin_verificar"}
PARAMS_DE_RASTREO = re.compile(
    r"^(utm_.*|gh_src|gh_jid_src|ref|refid|source|src|lever-source|lever-origin|embed|widget|trk|trackingid|fbclid|gclid)$",
    re.I,
)
CSV_DEFECTO = (pathlib.Path(sys.executable).parent if getattr(sys, "frozen", False)  # junto al ejecutable
               else pathlib.Path(__file__).resolve().parent.parent) / "ofertas.csv"


def hoy():
    return dt.date.today().isoformat()


def normalizar_url(url):
    partes = urlsplit(url.strip())
    host = partes.netloc.lower().removeprefix("www.")
    if host == "boards.greenhouse.io":
        host = "job-boards.greenhouse.io"
    ruta = partes.path.rstrip("/")
    ruta = re.sub(r"/(apply|application)$", "", ruta, flags=re.I)
    query = sorted((k, v) for k, v in parse_qsl(partes.query) if not PARAMS_DE_RASTREO.match(k))
    return urlunsplit(("https", host, ruta, urlencode(query), ""))


def normalizar_texto(texto):
    sin_tildes = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", " ", sin_tildes.lower()).strip()


def clave_oferta(fila):
    empresa, puesto = normalizar_texto(fila.get("empresa")), normalizar_texto(fila.get("puesto"))
    return (empresa, puesto) if empresa and puesto else None


def leer(ruta):
    if not ruta.exists():
        return []
    with ruta.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f, restval=""))


def escribir(ruta, filas):
    temporal = ruta.with_suffix(".tmp")
    with temporal.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CAMPOS, extrasaction="raise")
        w.writeheader()
        for fila in filas:
            w.writerow({c: fila.get(c, "") for c in CAMPOS})
    temporal.replace(ruta)


def buscar_duplicado(filas, url=None, empresa=None, puesto=None):
    if url:
        destino = normalizar_url(url)
        for fila in filas:
            url_guardada = fila.get("url")
            if url_guardada and normalizar_url(url_guardada) == destino:
                return fila, "misma URL"
    clave = clave_oferta({"empresa": empresa, "puesto": puesto})
    if clave:
        for fila in filas:
            if clave_oferta(fila) == clave:
                return fila, "misma empresa y puesto"
    return None, None


def errores_de(fila):
    errores = []
    if not fila.get("url", "").startswith("http"):
        errores.append("url inválida o faltante")
    if not fila.get("empresa"):
        errores.append("falta empresa")
    if not fila.get("puesto"):
        errores.append("falta puesto")
    if fila.get("estado") not in ESTADOS:
        errores.append(f"estado inválido: {fila.get('estado')!r}")
    if fila.get("ajuste", "") not in AJUSTES:
        errores.append(f"ajuste inválido: {fila.get('ajuste')!r}")
    if fila.get("verificacion", "") not in VERIFICACION:
        errores.append(f"verificacion inválida: {fila.get('verificacion')!r}")
    if fila.get("estado") == "descartada" and not fila.get("motivo_descarte"):
        errores.append("una oferta descartada necesita motivo_descarte")
    return errores


def parsear_pares(pares):
    datos = {}
    for par in pares:
        if "=" not in par:
            sys.exit(f"Se esperaba campo=valor y llegó: {par}")
        campo, valor = par.split("=", 1)
        if campo not in CAMPOS:
            sys.exit(f"Campo desconocido: {campo}. Campos válidos: {', '.join(CAMPOS)}")
        datos[campo] = valor
    return datos


def agregar(filas, datos):
    """Devuelve (estado, detalle), donde estado es 'agregada', 'duplicada' o 'invalida'."""
    fila = {c: "" for c in CAMPOS}
    fila.update(datos)
    fila["fecha"] = fila["fecha"] or hoy()
    fila["estado"] = fila["estado"] or "nueva"
    fila["ultima_actualizacion"] = fila["ultima_actualizacion"] or hoy()
    errores = errores_de(fila)
    if errores:
        return "invalida", "; ".join(errores)
    existente, motivo = buscar_duplicado(filas, fila["url"], fila["empresa"], fila["puesto"])
    if existente:
        return "duplicada", f"{motivo}: {existente['empresa']} | {existente['puesto']} | {existente['estado']}"
    filas.append(fila)
    return "agregada", f"{fila['empresa']} | {fila['puesto']}"


def cmd_check(args, ruta):
    existente, motivo = buscar_duplicado(leer(ruta), args.url, args.empresa, args.puesto)
    if existente:
        print(f"DUPLICADA ({motivo}): {existente['empresa']} | {existente['puesto']} | estado={existente['estado']}")
        return 1
    print("NUEVA: no está registrada")
    return 0


def cmd_add(args, ruta):
    filas = leer(ruta)
    resultado, detalle = agregar(filas, parsear_pares(args.pares))
    print(f"{resultado.upper()}: {detalle}")
    if resultado != "agregada":
        return 1
    escribir(ruta, filas)
    return 0


def cmd_import(args, ruta):
    filas = leer(ruta)
    registros = json.loads(pathlib.Path(args.archivo).read_text(encoding="utf-8"))
    conteo = collections.Counter()
    for registro in registros:
        resultado, detalle = agregar(filas, registro)
        conteo[resultado] += 1
        if resultado != "agregada":
            print(f"{resultado.upper()}: {registro.get('url')} -> {detalle}")
    escribir(ruta, filas)
    print(f"agregadas={conteo['agregada']} duplicadas={conteo['duplicada']} invalidas={conteo['invalida']} total={len(filas)}")
    return 1 if conteo["invalida"] else 0


def cmd_set(args, ruta):
    filas = leer(ruta)
    existente, _ = buscar_duplicado(filas, args.url)
    if not existente:
        print("No existe una oferta con esa URL")
        return 1
    candidata = {**existente, **parsear_pares(args.pares)}
    errores = errores_de(candidata)
    if errores:
        print("INVALIDA: " + "; ".join(errores))
        return 1
    if candidata["estado"] == "aplicada" and not candidata["postulada_el"]:
        candidata["postulada_el"] = hoy()
    candidata["ultima_actualizacion"] = hoy()
    existente.update(candidata)
    escribir(ruta, filas)
    print(f"ACTUALIZADA: {existente['empresa']} | {existente['puesto']} | estado={existente['estado']}")
    return 0


def cmd_list(args, ruta):
    for fila in leer(ruta):
        if args.estado and fila["estado"] != args.estado:
            continue
        if args.ajuste and fila["ajuste"] != args.ajuste:
            continue
        print(f"[{fila['estado']}/{fila['ajuste'] or '-'}] {fila['empresa']} | {fila['puesto']} | {fila['url']}")
    return 0


def cmd_validate(args, ruta):
    filas = leer(ruta)
    problemas = 0
    urls, claves = {}, {}
    for numero, fila in enumerate(filas, start=2):
        for error in errores_de(fila):
            print(f"Línea {numero}: {error}")
            problemas += 1
        url = normalizar_url(fila.get("url", ""))
        if url in urls:
            print(f"Línea {numero}: URL duplicada de la línea {urls[url]}")
            problemas += 1
        urls.setdefault(url, numero)
        clave = clave_oferta(fila)
        if clave and clave in claves:
            print(f"Línea {numero}: empresa y puesto duplicados de la línea {claves[clave]}")
            problemas += 1
        if clave:
            claves.setdefault(clave, numero)
    print(f"{len(filas)} ofertas, {problemas} problemas")
    return 1 if problemas else 0


def cmd_resumen(args, ruta):
    filas = leer(ruta)
    print(f"Total: {len(filas)}")
    for estado, cantidad in collections.Counter(f["estado"] for f in filas).most_common():
        print(f"  {estado}: {cantidad}")
    return 0


def main():
    for flujo in (sys.stdout, sys.stderr):
        flujo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--csv", type=pathlib.Path, default=CSV_DEFECTO, help="ruta del CSV (por defecto, ofertas.csv)")
    sub = parser.add_subparsers(dest="comando", required=True)

    p = sub.add_parser("check")
    p.add_argument("url")
    p.add_argument("--empresa")
    p.add_argument("--puesto")
    p.set_defaults(fn=cmd_check)

    p = sub.add_parser("add")
    p.add_argument("pares", nargs="+")
    p.set_defaults(fn=cmd_add)

    p = sub.add_parser("import")
    p.add_argument("archivo")
    p.set_defaults(fn=cmd_import)

    p = sub.add_parser("set")
    p.add_argument("url")
    p.add_argument("pares", nargs="+")
    p.set_defaults(fn=cmd_set)

    p = sub.add_parser("list")
    p.add_argument("--estado")
    p.add_argument("--ajuste")
    p.set_defaults(fn=cmd_list)

    sub.add_parser("validate").set_defaults(fn=cmd_validate)
    sub.add_parser("resumen").set_defaults(fn=cmd_resumen)

    args = parser.parse_args()
    return args.fn(args, args.csv)


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Agente de postulación: lee una oferta, la compara con perfil.md y redacta la postulación.

Uso:
  python agente.py URL                     # una oferta puntual
  python agente.py --cola 5                # las N pendientes de mejor ajuste
  python agente.py --cola 5 --sin-bajar    # solo con el texto ya guardado en el CSV
  python agente.py --test

Usa stack, brechas, proyectos y textos de config.json.
Deja un .md por oferta en postulaciones/<fecha>/ y marca la fila en ofertas.csv.
No envía nada: la revisás y la enviás vos.
"""
import argparse
import datetime as dt
import json
import pathlib
import re
import sys
import unicodedata

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import ofertas  # noqa: E402
from buscar import json_de, limpiar, obtener  # noqa: E402
from config import CONFIG  # noqa: E402

RAIZ = pathlib.Path(__file__).resolve().parent.parent
POSTULACIONES = RAIZ / "postulaciones"

AG = CONFIG["agente"]
PERFIL = CONFIG["perfil"]
CV = {k: RAIZ / v for k, v in CONFIG["cv"].items()}
# Tu stack real (config.json). Nada que no puedas respaldar.
STACK = [tuple(x) for x in AG["stack"]]
# Lo que las ofertas piden y vos no tenés: se muestra como brecha, no se inventa.
BRECHA = [tuple(x) for x in AG["brecha"]]
# (nombre largo para el análisis, disparadores, nombre corto para el mensaje de 200 caracteres)
PROYECTOS = [tuple(x) for x in AG["proyectos"]]

SEMI = re.compile(r"\b(semi[ -]?senior|semi[ -]?sr|ssr|mid[ -]?level|mid[ -]?senior)\b", re.I)
SENIOR = re.compile(r"\b(?<!semi[ -])(senior|sr\.?)\b|\b(lead|staff|principal|arquitecto|architect)\b", re.I)
JUNIOR = re.compile(r"\b(junior|jr\.?|trainee|entry[ -]?level|sin experiencia)\b", re.I)
ANOS = re.compile(r"(\d{1,2})\s*\+?\s*(?:-\s*\d{1,2}\s*)?(?:years|year|yrs|años|anos)", re.I)
ES = re.compile(r"\b(experiencia|desarrollador|requisitos|buscamos|conocimientos|empresa)\b", re.I)


def en_idioma(valor, idioma):
    """Un texto de la config puede ser un string o {"es": ..., "en": ...}."""
    return valor.get(idioma) or next(iter(valor.values())) if isinstance(valor, dict) else valor


def analizar(texto):
    """Devuelve qué pide la oferta y cómo encaja el perfil. Solo reglas, sin inventar nada."""
    texto = limpiar(texto)
    hallado = [nombre for nombre, patron in STACK if re.search(patron, texto, re.I)]
    brechas = [nombre for nombre, patron in BRECHA if re.search(patron, texto, re.I)]
    proyectos = [(nombre, corto) for nombre, patron, corto in PROYECTOS if re.search(patron, texto, re.I)]
    anios = [int(a) for a in ANOS.findall(texto)]
    return {
        "hallado": hallado,
        "brechas": brechas,
        "proyectos": proyectos[:3],
        "nivel": "semi senior" if SEMI.search(texto) else "senior" if SENIOR.search(texto)
                 else "junior" if JUNIOR.search(texto) else "sin definir",
        "anios_pedidos": max(anios) if anios else 0,
        "idioma": "es" if len(ES.findall(texto)) >= 2 else "en",
        "largo": len(texto),
    }


def redactar(empresa, puesto, a):
    """Arma el texto de la postulación con lo que la oferta pide de verdad."""
    stack = ", ".join(a["hallado"][:4]) or en_idioma(AG["stack_defecto"], a["idioma"])
    proyecto = en_idioma(a["proyectos"][0][0], a["idioma"]) if a["proyectos"] else en_idioma(AG["proyecto_defecto"], a["idioma"])
    corto = en_idioma(a["proyectos"][0][1], a["idioma"]) if a["proyectos"] else en_idioma(AG["proyecto_defecto"], a["idioma"])
    # LinkedIn corta la nota de invitación a 200 caracteres: el mensaje tiene que entrar ahí.
    breve = puesto if len(puesto) <= 32 else puesto[:30].rstrip(" -(") + "…"
    idioma = a["idioma"]
    datos = {**PERFIL, "empresa": empresa, "stack": stack, "proyecto": proyecto, "corto": corto}
    pitch = AG[f"pitch_{idioma}"].format(**{**datos, "puesto": puesto})
    mensaje = AG[f"mensaje_{idioma}"].format(**{**datos, "puesto": breve})
    if len(mensaje) > 200:
        mensaje = mensaje.split(". Portfolio:")[0] + "."
    if len(mensaje) > 200:
        mensaje = mensaje[:197].rstrip() + "…"
    return pitch, mensaje


def documento(empresa, puesto, url, a, pitch, mensaje, cv, sin_texto=False):
    lineas = [
        f"# {empresa} — {puesto}",
        "",
    ]
    if sin_texto:
        lineas += ["> AVISO: no se pudo leer la descripción, el texto se armó con el título.",
                   "> Abrí el link y ajustá el párrafo antes de enviar.", ""]
    lineas += [
        f"- Oferta: {url}",
        f"- Leída: {dt.date.today().isoformat()}",
        f"- Nivel en el aviso: **{a['nivel']}** | años pedidos: {a['anios_pedidos'] or 'no dice'}",
        f"- Idioma del aviso: {'español' if a['idioma'] == 'es' else 'inglés'}",
        "",
        "## Encaje",
        f"- Coincide con tu stack: {', '.join(a['hallado']) or 'nada reconocible, revisar a mano'}",
        f"- Piden y no tenés: {', '.join(a['brechas']) or 'nada de la lista'}",
        "",
        "## Propuesta (para pegar en la plataforma o responder el mail)",
        pitch,
        "",
        "## Mensaje corto (chat de la plataforma, DM o primer contacto)",
        mensaje,
        "",
        "## Dónde enviarla",
        "- Workana, Freelancer.com o Upwork: desde el link, con el botón de enviar propuesta.",
        "- HN o Reddit: respondé por mail o mensaje directo a quien publicó (no en un comentario público).",
        "- Bolsas y empresas (contrato): aplicá en el link y, si hay mail de contacto, mandá la propuesta ahí.",
        "",
        "## Adjunto / portfolio",
        f"`{cv.relative_to(RAIZ) if cv.is_relative_to(RAIZ) else cv}` (o el link a tu portfolio)",
        "",
        "## Antes de enviar",
        "- [ ] Abrir el link: confirmar que el proyecto sigue abierto y cuántas propuestas tiene",
        "- [ ] Confirmar que el cliente tiene pago verificado (en las plataformas)",
        "- [ ] Personalizar la primera línea con un detalle concreto del pedido",
        "- [ ] Si es precio fijo: convertir tu tarifa a un total por entregable antes de mandar",
        "- [ ] No prometer lo que aparece en brechas",
    ]
    if a["brechas"]:
        lineas.append(f"- [ ] Si piden {', '.join(a['brechas'])}, no postularse por eso: aplicar solo si el resto encaja")
    return "\n".join(lineas) + "\n"


BLOQUEAN = ("himalayas.app", "remoterocketship.com")


def texto_guardado(url):
    """El texto que bajó el buscador y que las páginas que bloquean no nos dejan releer."""
    for archivo in sorted(POSTULACIONES.glob("*/textos.json"), reverse=True):
        try:
            datos = json.loads(archivo.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if datos.get(url):
            return datos[url]
    return ""


def texto_himalayas(url, puesto):
    """La página de Himalayas bloquea la descarga, pero su API pública devuelve la descripción."""
    encontrado = re.search(r"/companies/([^/]+)/", url)
    if not encontrado:
        return ""
    consulta = encontrado.group(1).replace("-", " ")
    buscado = re.sub(r"\W+", " ", puesto.lower())
    for pagina in (1, 2):
        datos = json_de(f"https://himalayas.app/jobs/api/search?q={consulta.replace(' ', '%20')}"
                        f"&page={pagina}", "himalayas-api", [])
        for j in (datos or {}).get("jobs", []):
            if re.sub(r"\W+", " ", (j.get("title") or "").lower()).strip() == buscado.strip():
                return limpiar(j.get("description"))
    return ""


def nombre_archivo(empresa, puesto):
    base = unicodedata.normalize("NFKD", f"{empresa}-{puesto}").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")[:70] or "oferta"


def procesar(filas, empresa, puesto, url, texto):
    a = analizar(texto)
    pitch, mensaje = redactar(empresa, puesto, a)
    cv = CV.get(a["idioma"], CV["en"])
    carpeta = POSTULACIONES / dt.date.today().isoformat()
    carpeta.mkdir(parents=True, exist_ok=True)
    ruta = carpeta / f"{nombre_archivo(empresa, puesto)}.md"
    ruta.write_text(documento(empresa, puesto, url, a, pitch, mensaje, cv, a["largo"] < 400), encoding="utf-8")
    fila, _ = ofertas.buscar_duplicado(filas, url)
    if fila:
        fila.update(proximo_paso=f"Postulación lista: {ruta.relative_to(RAIZ)}",
                    ultima_actualizacion=dt.date.today().isoformat())
    print(f"{ruta.relative_to(RAIZ)}  [{a['nivel']}, {len(a['hallado'])} coincidencias]")
    return ruta


def texto_de(url, respaldo):
    respuesta = obtener(url)
    if respuesta is None or getattr(respuesta, "status", 0) != 200:
        print(f"  no se pudo descargar, uso el texto guardado ({len(respaldo)} caracteres)")
        return respaldo
    return limpiar(getattr(respuesta, "html_content", "") or "")[:8000] or respaldo


def autocomprobacion():
    a = analizar("Buscamos Backend Developer Junior con Node.js, PostgreSQL, Docker, Java, Spring Boot y .NET. "
                 "Requisitos: 2 años de experiencia. Es un equipo de producto, experiencia comprobable.")
    assert a["hallado"], a  # algo del stack configurado, sea el de ejemplo o uno propio
    assert a["nivel"] == "junior", a
    assert a["anios_pedidos"] == 2, a
    assert a["idioma"] == "es", a
    b = analizar("Senior Angular Engineer, 5+ years. You will build dashboards.")
    assert b["nivel"] == "senior" and b["idioma"] == "en", b
    pitch, mensaje = redactar("Acme", "Backend Developer", a)
    assert "Backend Developer" in pitch, (pitch, mensaje)  # la propuesta nombra el pedido del cliente
    assert len(mensaje) <= 200, (len(mensaje), mensaje)
    c = analizar("We are looking for a backend engineer with Node.js and a real-time API.")
    pitch_en, mensaje_en = redactar("Acme", "Backend Engineer", c)
    assert c["idioma"] == "en" and not re.search(r"\b(una|mi|un)\b", pitch_en + mensaje_en), (pitch_en, mensaje_en)
    pitch_b, largo = redactar("Empresa con un nombre bastante largo SA", "Full Stack Developer Sr", b)
    assert not re.search(r"\by\b", pitch_b + largo), (pitch_b, largo)  # sin stack hallado: default en inglés
    assert len(largo) <= 200, (len(largo), largo)
    print("ok")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("url", nargs="?", help="URL de la oferta")
    parser.add_argument("--cola", type=int, default=0, help="generar para las N pendientes de mejor ajuste")
    parser.add_argument("--sin-bajar", action="store_true", help="usar el texto ya guardado en ofertas.csv")
    parser.add_argument("--rehacer", action="store_true", help="volver a generar las que ya tienen postulación")
    parser.add_argument("--test", action="store_true")
    args = parser.parse_args()
    if args.test:
        return autocomprobacion()

    filas = ofertas.leer(ofertas.CSV_DEFECTO)
    if args.cola:
        orden = {"alto": 0, "medio": 1, "bajo": 2, "": 3}
        pendientes = [f for f in filas if f["estado"] == "nueva" and f["url"]
                      and (args.rehacer or not f.get("proximo_paso", "").startswith("Postulación"))]
        pendientes.sort(key=lambda f: orden.get(f["ajuste"], 3))
        objetivo = pendientes[:args.cola]
    else:
        fila, _ = ofertas.buscar_duplicado(filas, args.url) if args.url else (None, "")
        objetivo = [fila] if fila else [{"empresa": "", "puesto": "", "url": args.url, "notas": ""}]
    if not objetivo:
        print("No hay pendientes para procesar.")
        return 0

    for fila in objetivo:
        url = fila["url"]
        empresa = fila["empresa"] or url.split("/")[2]
        puesto = fila["puesto"] or "el puesto"
        guardado = texto_guardado(url) or fila.get("notas", "")
        bloqueada = any(dominio in url for dominio in BLOQUEAN)
        if args.sin_bajar or bloqueada:
            print(f"  {empresa}: la página no se deja leer, busco el aviso por otro lado")
            texto = texto_himalayas(url, puesto) if "himalayas.app" in url else guardado
            texto = texto or guardado
        else:
            texto = texto_de(url, guardado)
        texto = f"{puesto}. {empresa}. {texto}"
        if len(texto) < 60:
            print(f"  {empresa}: sin texto ({len(texto)} caracteres), se saltea")
            continue
        procesar(filas, empresa, puesto, url, texto)
    ofertas.escribir(ofertas.CSV_DEFECTO, filas)
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Ciclo diario: busca ofertas, las registra en ofertas.csv y prepara postulaciones.

Uso (desde cualquier carpeta):
  python scripts/diario.py
  python scripts/diario.py --enviar --max 8
  python scripts/diario.py --palabras backend --dias 7 --anos-min 2   (filtros: ver buscar.py)
  python scripts/diario.py --test

Sin --enviar solo deja borradores .eml en postulaciones/<fecha>/ y un reporte.
Con --enviar manda por Gmail los mails de ofertas con ajuste alto o medio, hasta --max,
y marca la oferta como aplicada. Necesita EMAIL_USER y EMAIL_APP_PASSWORD en .env.

Reglas: registra ANTES de enviar, respeta duplicados, no toca LinkedIn/Indeed/Computrabajo,
y no manda nada a direcciones que no sean de contacto humano.
"""
import argparse
import datetime as dt
import json
import os
import pathlib
import re
import smtplib
import ssl
import subprocess
import sys
import tempfile
from email.message import EmailMessage
from urllib.parse import urlsplit

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import ofertas  # noqa: E402
from config import CONFIG, RAIZ, agregar_filtros, argumentos_de_filtro, cargar_env, comando_script  # noqa: E402

POSTULACIONES = RAIZ / "postulaciones"
CV = {k: RAIZ / v for k, v in CONFIG["cv"].items()}
PERFIL = CONFIG["perfil"]
AJUSTE = CONFIG["ajuste"]
STACK = re.compile(rf"(?<!\w)({AJUSTE['stack']})(?!\w)", re.I)
PRIORIDAD = re.compile(AJUSTE["prioridad"], re.I) if AJUSTE.get("prioridad") else None
ES = re.compile(r"\b(de|la|el|los|las|que|para|con|buscamos|experiencia|conocimientos|requisitos|postul|sueldo)\b", re.I)
EN = re.compile(r"\b(the|and|you|we|with|experience|requirements|looking|apply|team|role)\b", re.I)
MAIL_NO = re.compile(r"^(no-?reply|donotreply|do-not-reply|privacy|legal|abuse|postmaster|webmaster|unsubscribe|news)@", re.I)
# Los agregadores publican su propio mail de soporte en el aviso: mandarles el CV no sirve.
AGREGADORES = ("remoterocketship.com", "remoteok.com", "himalayas.app", "remotive.com", "getonbrd.com",
               "greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "manatal.com", "careers-page.com")


def ajuste_de(extracto, puesto=""):
    texto = f"{puesto} {extracto}"
    encontrados = {m.lower() for m in STACK.findall(texto)}
    # Tu especialidad (p. ej. Amazon Connect) nombrada en el aviso vale más que contar tecnologías sueltas.
    nicho = bool(PRIORIDAD and PRIORIDAD.search(texto))
    # Si tu especialidad está en el título, es alto aunque el aviso sea corto.
    if len(encontrados) >= AJUSTE["alto_desde"] or (nicho and len(encontrados) >= 2) or (PRIORIDAD and PRIORIDAD.search(puesto)):
        return "alto"
    if len(encontrados) >= AJUSTE["medio_desde"] or nicho:
        return "medio"
    return "bajo"


def idioma_de(texto):
    return "es" if len(ES.findall(texto)) > len(EN.findall(texto)) else "en"


def mails_utiles(lista, url=""):
    host = re.sub(r"^www\.", "", urlsplit(url or "").netloc.lower())
    utiles = []
    for mail in lista:
        dominio = mail.split("@", 1)[1].lower()
        if MAIL_NO.match(mail) or any(dominio == a or dominio.endswith("." + a) for a in AGREGADORES):
            continue
        if host and (dominio == host or dominio.endswith("." + host)):
            continue
        utiles.append(mail)
    return utiles


def construir_mail(destino, oferta):
    idioma = idioma_de(f"{oferta['puesto']} {oferta['extracto']}")
    datos = {**PERFIL, "puesto": oferta["puesto"], "empresa": oferta["empresa"]}
    asunto = CONFIG["mail"][f"asunto_{idioma}"].format(**datos)
    cuerpo = CONFIG["mail"][f"cuerpo_{idioma}"].format(**datos)
    mail = EmailMessage()
    mail["From"] = PERFIL["email"]
    mail["To"] = destino
    mail["Subject"] = asunto
    mail.set_content(cuerpo)
    cv = CV[idioma]
    if cv.exists():
        mail.add_attachment(cv.read_bytes(), maintype="application", subtype="pdf", filename=cv.name)
    return mail


def guardar_borrador(carpeta, oferta, destino):
    mail = construir_mail(destino, oferta)
    nombre = re.sub(r"[^A-Za-z0-9]+", "_", f"{oferta['empresa']}_{oferta['puesto']}")[:60].strip("_")
    ruta = carpeta / f"{nombre or 'postulacion'}.eml"
    ruta.write_bytes(bytes(mail))
    return ruta, mail


def enviar(mail, usuario, clave):
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context(), timeout=30) as s:
        s.login(usuario, clave)
        s.send_message(mail)


def buscar(detalle=False, extra=()):
    comando = comando_script("buscar") + (["--detalle"] if detalle else []) + list(extra)
    if detalle:
        salida = subprocess.run(comando, text=True, encoding="utf-8")
    else:
        salida = subprocess.run(comando, capture_output=True, text=True, encoding="utf-8")
        for linea in salida.stdout.splitlines():
            if linea.startswith("Revisadas"):
                print(linea)
        if salida.returncode != 0:
            print(salida.stderr[-1500:])
    salida.check_returncode()
    ruta = RAIZ / "candidatos.json"
    return ofertas.json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else []


def main():
    for flujo in (sys.stdout, sys.stderr):
        flujo.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--enviar", action="store_true", help="manda los mails además de dejar borradores")
    parser.add_argument("--max", type=int, default=8, help="máximo de mails por corrida (por defecto 8)")
    parser.add_argument("--test", action="store_true", help="comprobación rápida sin buscar ni enviar")
    parser.add_argument("--detalle", action="store_true", help="muestra en vivo cada fuente que consulta la búsqueda")
    parser.add_argument("--sin-buscar", action="store_true", help="no busca; solo rearma el reporte y la cola desde ofertas.csv")
    agregar_filtros(parser)
    args = parser.parse_args()
    if args.test:
        return autocomprobacion()

    cargar_env()
    hoy = dt.date.today().isoformat()
    carpeta = POSTULACIONES / hoy
    try:
        candidatos = [] if args.sin_buscar else buscar(args.detalle, argumentos_de_filtro(args))
    except subprocess.CalledProcessError as error:
        print(f"La búsqueda falló (código {error.returncode}).", file=sys.stderr)
        return error.returncode
    print(f"Candidatas de buscar.py: {len(candidatos)}")

    filas = ofertas.leer(ofertas.CSV_DEFECTO)
    nuevas = []
    for c in candidatos:
        ajuste = ajuste_de(c.get("extracto", ""), c.get("puesto", ""))
        datos = {
            "fuente": c.get("fuente", ""), "empresa": c.get("empresa", ""), "puesto": c.get("puesto", ""),
            "ubicacion": c.get("ubicacion", ""), "url": c.get("url", ""),
            "modalidad": "Freelance" if "freelance" in c.get("ubicacion", "").lower() else "Contrato remoto",
            "presupuesto": (c.get("presupuesto") or (f"hasta USD {c['tarifa_detectada']:g}/h" if c.get("tarifa_detectada") else ""))
                           + (" · debajo de tu tarifa" if c.get("debajo_del_minimo") else ""),
            "propuestas": str(c.get("propuestas", "")),
            "ajuste": ajuste, "verificacion": "sin_verificar", "fecha_publicacion": c.get("fecha", ""),
            "notas": c.get("extracto", "")[:1500],
            "proximo_paso": "Responder por mail" if mails_utiles(c.get("emails") or [], c.get("url", "")) else "Enviar propuesta en el link",
        }
        resultado, detalle = ofertas.agregar(filas, datos)
        if resultado == "agregada":
            nuevas.append((c, datos))
        elif resultado == "invalida":
            print(f"INVALIDA: {detalle}")
    ofertas.escribir(ofertas.CSV_DEFECTO, filas)
    if nuevas:
        carpeta.mkdir(parents=True, exist_ok=True)
        archivo = carpeta / "textos.json"
        textos = json.loads(archivo.read_text(encoding="utf-8")) if archivo.exists() else {}
        textos.update({c.get("url", ""): c.get("extracto", "") for c, _ in nuevas if c.get("url")})
        archivo.write_text(json.dumps(textos, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Registradas nuevas: {len(nuevas)}")

    usuario, clave = os.environ.get("EMAIL_USER", ""), os.environ.get("EMAIL_APP_PASSWORD", "")
    puede_enviar = bool(args.enviar and usuario and clave)
    if args.enviar and not puede_enviar:
        print("Falta EMAIL_USER o EMAIL_APP_PASSWORD en .env: quedan como borradores.")

    enviadas, borradores = [], []
    for c, datos in nuevas:
        destinos = mails_utiles(c.get("emails") or [], c.get("url", ""))
        if not destinos:
            continue
        carpeta.mkdir(parents=True, exist_ok=True)
        ruta, mail = guardar_borrador(carpeta, c, destinos[0])
        borradores.append((datos, destinos[0], ruta))
        fila, _ = ofertas.buscar_duplicado(filas, datos["url"])
        if fila:
            fila.update(contacto=destinos[0], proximo_paso=f"Borrador listo: {ruta.relative_to(RAIZ)}")
        if puede_enviar and datos["ajuste"] in {"alto", "medio"} and len(enviadas) < args.max:
            try:
                enviar(mail, usuario, clave)
            except Exception as error:
                print(f"ERROR al enviar a {destinos[0]}: {type(error).__name__}: {error}")
                continue
            enviadas.append((datos, destinos[0]))
            if fila:
                fila.update(estado="propuesta_enviada", contacto=destinos[0], postulada_el=hoy,
                            proximo_paso="Seguimiento a los 2-3 días", ultima_actualizacion=hoy)
    ofertas.escribir(ofertas.CSV_DEFECTO, filas)

    orden = {"alto": 0, "medio": 1, "bajo": 2, "": 3}
    # Primero el ajuste (Amazon Connect / infra AWS) y, dentro de cada nivel, lo más nuevo: en freelance gana el primero.
    cola = sorted((f for f in filas if f["estado"] == "nueva"), key=lambda f: f.get("fecha_publicacion") or "", reverse=True)
    cola = sorted(cola, key=lambda f: orden.get(f["ajuste"], 3))
    con_mail = [f for f in cola if "@" in f.get("contacto", "")]
    sin_mail = [f for f in cola if "@" not in f.get("contacto", "")]
    aplicadas_hoy = [f for f in filas if f["estado"] in ("aplicada", "propuesta_enviada") and f.get("postulada_el") == hoy]

    def detalle(f):
        extra = " | ".join(filter(None, [f.get("presupuesto", ""), f"{f['propuestas']} propuestas" if f.get("propuestas") else ""]))
        return (f"- [{f['fuente']}] **{f['puesto']}** ({f['ajuste'] or '-'}) | {f['empresa']}"
                + (f" | {extra}" if extra else "") + (f" | publicado {f['fecha_publicacion']}" if f.get("fecha_publicacion") else ""))

    reporte = [f"# Radar freelance {hoy}", "",
               f"Cola pendiente: {len(cola)} oportunidades (ajuste alto={sum(f['ajuste'] == 'alto' for f in cola)}). "
               "En freelance gana el que propone primero: arrancá por las más nuevas con ajuste alto.", ""]
    reporte.append(f"## Propuestas enviadas hoy ({len(aplicadas_hoy)})")
    reporte += [f"{detalle(f)} → {f['contacto']}" for f in aplicadas_hoy] or ["- ninguna"]
    reporte += ["", f"## Con email: responder directo ({len(con_mail)})"]
    reporte += [f"{detalle(f)} → {f['contacto']} | {f.get('proximo_paso', '')}" for f in con_mail] or ["- ninguna"]
    reporte += ["", f"## En plataforma: enviar propuesta en el link ({len(sin_mail)})"]
    reporte += [f"{detalle(f)}\n  {f['url']}" for f in sin_mail] or ["- ninguna"]
    POSTULACIONES.mkdir(exist_ok=True)
    salida = POSTULACIONES / f"diario-{hoy}.md"
    salida.write_text("\n".join(reporte) + "\n", encoding="utf-8")
    print(f"Enviadas: {len(aplicadas_hoy)} | con email: {len(con_mail)} | sin email: {len(sin_mail)}")
    print(f"Reporte: {salida}")
    return 0


def autocomprobacion():
    # Mezcla de stacks para que valga con la config de ejemplo y con una personalizada (Java/.NET).
    assert ajuste_de("Amazon Connect contact flows with Lambda and DynamoDB, Python") == "alto"
    assert ajuste_de("Need help", "Amazon Connect") == "alto"
    assert ajuste_de("Need Amazon Connect help") in ("medio", "alto")
    assert ajuste_de("Buscamos vendedor con auto propio") == "bajo"
    assert idioma_de("Buscamos desarrollador con experiencia en Node") == "es"
    assert idioma_de("We are looking for a developer to join the team") == "en"
    assert mails_utiles(["no-reply@x.com", "jobs@acme.com"]) == ["jobs@acme.com"]
    assert mails_utiles(["support@remoterocketship.com"], "https://www.remoterocketship.com/company/x/jobs/y") == []
    assert mails_utiles(["rh@acme.com"], "https://www.remoterocketship.com/company/x") == ["rh@acme.com"]
    oferta = {"empresa": "Acme", "puesto": "Backend Developer", "extracto": "We are looking for Node"}
    with tempfile.TemporaryDirectory() as tmp:
        ruta, mail = guardar_borrador(pathlib.Path(tmp), oferta, "jobs@acme.com")
        assert ruta.exists() and mail["Subject"].startswith(("Application:", "Proposal:"))
        if CV["en"].exists():
            assert any(p.get_filename() and p.get_filename().endswith(".pdf") for p in mail.iter_attachments())
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())

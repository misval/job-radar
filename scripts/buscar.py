#!/usr/bin/env python3
"""Busca ofertas y deja candidatas para revisar. No registra ni postula nada.

Uso:
  python scripts/buscar.py [--detalle]   (--detalle: una línea por fuente)
  python scripts/buscar.py --palabras backend --dias 7 --anos-min 2
  python scripts/buscar.py --palabras "node,nestjs" --palabras api --sin-palabras "php,wordpress"

Lee fuentes.json y los filtros de config.json, consulta las APIs públicas de cada ATS, de las bolsas de empleo y de
las plataformas freelance (Freelancer.com, Workana, el hilo "Seeking Freelancer" de HN y r/forhire), y lee
con Scrapling las páginas públicas de Remote Rocketship. En las bolsas y ATS solo deja los trabajos por contrato o
freelance; descarta lo que paga menos que tu tarifa mínima. Filtra por puesto, seniority, ubicación, antigüedad,
años pedidos y palabras clave, quita lo que ya está en ofertas.csv y escribe candidatos.json.
Los filtros de la línea de comandos pisan los de config.json solo para esa corrida.

Reglas: solo páginas públicas, sin iniciar sesión, sin evadir protecciones y con pausa
entre pedidos. Si un sitio bloquea el acceso, se informa y se sigue con el resto.
"""
import argparse
import datetime as dt
import html
import json
import logging
import pathlib
import re
import sys
import time
from urllib.parse import quote

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from ofertas import CSV_DEFECTO, buscar_duplicado, leer  # noqa: E402
from config import CONFIG, RAIZ, agregar_filtros, filtros  # noqa: E402

PAUSA = 1.0

F = CONFIG["filtros"]
PUESTO_SI = re.compile(F["puesto_si"], re.I)
PUESTO_NO = re.compile(F["puesto_no"], re.I)
LUGAR_SI = re.compile(F["lugar_si"], re.I)
LUGAR_GLOBAL = re.compile(F["lugar_global"], re.I)
LUGAR_NO = re.compile(F["lugar_no"], re.I)
PAIS = CONFIG.get("pais", "")
ROCKETSHIP_LUGARES = "|".join(map(re.escape, F.get("rocketship_lugares", []))) or "x^"
ANOS = re.compile(r"(\d{1,2})\s*\+?\s*(?:-\s*\d{1,2}\s*)?(?:years|year|yrs|años|anos)\b", re.I)
EMAIL = re.compile(r"[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}", re.I)
SIN_ETIQUETAS = re.compile(r"<[^>]+>")


def limpiar(texto):
    return re.sub(r"\s+", " ", SIN_ETIQUETAS.sub(" ", html.unescape(html.unescape(texto or "")))).strip()


def obtener(url, **opciones):
    """Devuelve la respuesta, o None si falla. Nunca interrumpe la búsqueda completa."""
    from scrapling.fetchers import Fetcher

    time.sleep(PAUSA)
    try:
        respuesta = Fetcher.get(url, timeout=30, **opciones)
    except Exception as error:
        print(f"  ERROR {url}: {type(error).__name__}")
        return None
    return respuesta


def json_de(url, etiqueta, fallos, **opciones):
    respuesta = obtener(url, **opciones)
    if respuesta is None or respuesta.status != 200:
        fallos.append(f"{etiqueta} ({getattr(respuesta, 'status', 'error')})")
        return None
    try:
        return json.loads(respuesta.body)
    except ValueError:
        fallos.append(f"{etiqueta} (respuesta no JSON)")
        return None


def desde_greenhouse(slug, fallos):
    datos = json_de(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true", f"greenhouse/{slug}", fallos)
    for j in (datos or {}).get("jobs", []):
        yield dict(
            fuente="Greenhouse", empresa=j.get("company_name") or slug, puesto=j.get("title", ""),
            ubicacion=(j.get("location") or {}).get("name", ""), url=j.get("absolute_url", ""),
            fecha=(j.get("first_published") or j.get("updated_at") or "")[:10], texto=limpiar(j.get("content")),
        )


def desde_lever(slug, fallos):
    datos = json_de(f"https://api.lever.co/v0/postings/{slug}?mode=json", f"lever/{slug}", fallos)
    for j in datos or []:
        categorias = j.get("categories") or {}
        creada = j.get("createdAt")
        listas = " ".join(f"{l.get('text', '')} {l.get('content', '')}" for l in j.get("lists") or [])
        yield dict(
            fuente="Lever", empresa=slug, puesto=j.get("text", ""),
            ubicacion=" ".join(filter(None, [categorias.get("location", ""), " ".join(categorias.get("allLocations") or []), j.get("workplaceType", "")])),
            url=j.get("hostedUrl", ""),
            fecha=dt.datetime.fromtimestamp(creada / 1000, dt.timezone.utc).date().isoformat() if creada else "",
            texto=limpiar(f"{j.get('descriptionPlain', '')} {listas}"),
        )


def desde_ashby(slug, fallos):
    datos = json_de(f"https://api.ashbyhq.com/posting-api/job-board/{slug}", f"ashby/{slug}", fallos)
    for j in (datos or {}).get("jobs", []):
        secundarias = " ".join(s.get("location", "") for s in j.get("secondaryLocations") or [])
        yield dict(
            fuente="Ashby", empresa=slug, puesto=j.get("title", ""),
            ubicacion=f"{j.get('location', '')} {secundarias}".strip(), url=j.get("jobUrl", ""),
            fecha=(j.get("publishedAt") or "")[:10], texto=limpiar(j.get("descriptionPlain") or j.get("descriptionHtml")),
        )


def desde_workable(slug, fallos):
    datos = json_de(f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true", f"workable/{slug}", fallos)
    for j in (datos or {}).get("jobs", []):
        partes = [j.get("city"), j.get("country")]
        for l in j.get("locations") or []:
            partes += [l.get("city"), l.get("country")]
        # Workable repite el país y a veces manda null: sin "None" y sin repetidos.
        ubicacion = " ".join(dict.fromkeys(p for p in partes if p))
        yield dict(
            fuente="Workable", empresa=(datos or {}).get("name") or slug, puesto=j.get("title", ""),
            ubicacion=ubicacion,
            url=j.get("url") or j.get("shortlink") or "", fecha=(j.get("published_on") or j.get("created_at") or "")[:10],
            texto=limpiar(j.get("description")),
        )


def desde_remote_rocketship(ruta, fallos):
    """Página HTML: toma los enlaces a ofertas. El detalle se verifica después en la oferta original."""
    url = f"https://www.remoterocketship.com/{ruta}"
    respuesta = obtener(url)
    if respuesta is None or respuesta.status != 200:
        fallos.append(f"remote_rocketship/{ruta} ({getattr(respuesta, 'status', 'error')})")
        return
    vistas = set()
    for enlace in respuesta.css('a[href*="/company/"][href*="/jobs/"]'):
        href = enlace.attrib.get("href", "")
        partes = re.search(r"/company/([^/]+)/jobs/([^/?#]+)", href)
        if not partes or href in vistas:
            continue
        vistas.add(href)
        slug = re.sub(r"-\d+$", "", partes.group(2))
        lugar = re.search(rf"({ROCKETSHIP_LUGARES})-remote$", slug)
        puesto = re.sub(r"-(?:[a-z]+-){0,2}remote$", "", slug).replace("-", " ")
        if not lugar or not PUESTO_SI.search(puesto) or PUESTO_NO.search(puesto):
            continue
        detalle_url = f"https://www.remoterocketship.com{href}" if href.startswith("/") else href
        detalle = obtener(detalle_url)
        if detalle is None or detalle.status != 200:
            fallos.append(f"remote_rocketship detalle {slug}")
            continue
        apply_url = next(
            (a.attrib.get("href", "") for a in detalle.css("a[href^='http']")
             if re.search(r"appl", a.get_all_text() or "", re.I) and "remoterocketship" not in a.attrib.get("href", "")),
            "",
        )
        yield dict(
            fuente="Remote Rocketship", empresa=partes.group(1), puesto=puesto,
            ubicacion=lugar.group(1).replace("-", " ").title(), url=apply_url or detalle_url,
            fecha="", texto=limpiar(detalle.get_all_text(separator=" ")),
        )


def fecha_de_epoch(segundos):
    return dt.datetime.fromtimestamp(segundos, dt.timezone.utc).date().isoformat() if segundos else ""


def desde_getonbrd(consulta, fallos):
    """Bolsa tech de LATAM. Conserva remoto real o tu país, dentro de la seniority configurada."""
    expandir = quote('["company"]')
    for pagina in (1, 2):
        url = f"https://www.getonbrd.com/api/v0/search/jobs?query={quote(consulta)}&per_page=50&page={pagina}&expand={expandir}"
        datos = json_de(url, f"getonbrd/{consulta}", fallos)
        for j in (datos or {}).get("data", []):
            a = j.get("attributes", {})
            paises = a.get("countries") or []
            remoto = a.get("remote_modality") == "fully_remote"
            nivel = ((a.get("seniority") or {}).get("data") or {}).get("id", 0)
            if not (PAIS in paises or remoto) or not F.get("getonbrd_seniority_min", 0) <= nivel <= F["getonbrd_seniority_max"]:
                continue
            compania = ((a.get("company") or {}).get("data") or {}).get("attributes") or {}
            yield dict(
                fuente="Get on Board", empresa=compania.get("name") or "", puesto=a.get("title", ""),
                ubicacion=PAIS if PAIS in paises else "Latin America",
                url=(j.get("links") or {}).get("public_url", ""), fecha=fecha_de_epoch(a.get("published_at")),
                texto=limpiar(f"{a.get('description', '')} {a.get('functions', '')}"),
            )


def desde_himalayas(consulta, fallos):
    for pagina in range(1, 11):
        url = f"https://himalayas.app/jobs/api/search?q={quote(consulta)}&country={quote(PAIS)}&page={pagina}"
        datos = json_de(url, f"himalayas/{consulta}", fallos)
        trabajos = (datos or {}).get("jobs", [])
        if not trabajos:
            return
        for j in trabajos:
            lugares = j.get("locationRestrictions") or []
            yield dict(
                fuente="Himalayas", empresa=j.get("companyName", ""), puesto=j.get("title", ""),
                ubicacion=PAIS if PAIS in lugares else "Worldwide",
                url=j.get("applicationLink") or j.get("guid") or "", fecha=fecha_de_epoch(j.get("pubDate")),
                texto=f"tipo: {j.get('employmentType', '')}. " + limpiar(j.get("description")),
            )


def desde_remotive(consulta, fallos):
    datos = json_de(f"https://remotive.com/api/remote-jobs?search={quote(consulta)}", f"remotive/{consulta}", fallos)
    for j in (datos or {}).get("jobs", []):
        yield dict(
            fuente="Remotive", empresa=j.get("company_name", "").strip(), puesto=j.get("title", ""),
            ubicacion=j.get("candidate_required_location", ""), url=j.get("url", ""),
            fecha=(j.get("publication_date") or "")[:10],
            texto=f"tipo: {j.get('job_type', '')}. " + limpiar(j.get("description")),
        )


def desde_remoteok(etiqueta, fallos):
    """Sus condiciones piden citar a Remote OK como fuente: se guarda su enlace."""
    datos = json_de(f"https://remoteok.com/api?tag={quote(etiqueta)}", f"remoteok/{etiqueta}", fallos)
    for j in (datos or [])[1:]:
        yield dict(
            fuente="Remote OK", empresa=j.get("company", ""), puesto=j.get("position", ""),
            ubicacion=j.get("location") or "", url=j.get("url", ""),
            fecha=(j.get("date") or "")[:10],
            texto=f"tipo: {' '.join(j.get('tags') or [])}. " + limpiar(j.get("description")),
        )

# ---------------------------------------------------------------- fuentes freelance
# Plataformas donde todo es trabajo por proyecto: no se les aplica el filtro de modalidad ni el de ubicación.
FREELANCE_NATIVO = {"Freelancer.com", "Workana", "HN Seeking Freelancer", "Reddit"}
# Aproximado, solo para comparar contra tu tarifa mínima. Moneda desconocida: no se filtra por monto.
MONEDAS_USD = {"USD": 1.0, "EUR": 1.08, "GBP": 1.27, "CAD": 0.72, "AUD": 0.65, "NZD": 0.6, "SGD": 0.75,
               "INR": 0.012, "PKR": 0.0036, "PHP": 0.017, "MXN": 0.055, "BRL": 0.18, "HKD": 0.13}
UBICACION_FREELANCE = "Remoto (freelance)"


def a_usd(monto, moneda):
    tasa = MONEDAS_USD.get((moneda or "").upper())
    return round(monto * tasa, 2) if tasa and monto is not None else None


def desde_freelancer(consulta, fallos):
    """Freelancer.com: API pública de proyectos activos, sin login."""
    url = ("https://www.freelancer.com/api/projects/0.1/projects/active/"
           f"?query={quote(consulta)}&limit=100&full_description=true&job_details=true")
    datos = json_de(url, f"freelancer/{consulta}", fallos)
    for p in ((datos or {}).get("result") or {}).get("projects", []):
        presupuesto, moneda = p.get("budget") or {}, (p.get("currency") or {}).get("code", "")
        minimo, maximo = presupuesto.get("minimum"), presupuesto.get("maximum")
        por_hora = p.get("type") == "hourly"
        habilidades = ", ".join(j.get("name", "") for j in p.get("jobs") or [])
        yield dict(
            fuente="Freelancer.com", empresa=f"cliente #{p.get('owner_id') or p.get('id')} (Freelancer.com)", puesto=p.get("title", ""),
            ubicacion=UBICACION_FREELANCE, url=f"https://www.freelancer.com/projects/{p.get('seo_url', p.get('id'))}",
            fecha=fecha_de_epoch(p.get("time_submitted")),
            texto=limpiar(f"{p.get('description') or p.get('preview_description', '')} Habilidades: {habilidades}"),
            presupuesto=f"{moneda} {minimo or '?'}-{maximo or '?'} {'por hora' if por_hora else 'fijo'}",
            tarifa_max=a_usd(maximo, moneda) if por_hora else None,
            fijo_max=None if por_hora else a_usd(maximo, moneda),
            propuestas=(p.get("bid_stats") or {}).get("bid_count", ""),
        )


def fecha_relativa(texto, hoy=None):
    """'Hace 3 horas', 'Ayer', 'Hace 2 días', 'Hace una semana' -> fecha ISO aproximada."""
    hoy = hoy or dt.date.today()
    t = (texto or "").lower()
    if re.search(r"minut|hora|hour|hoy|today|segundo|second|instante|just now", t):
        return hoy.isoformat()
    if "ayer" in t or "yesterday" in t:
        return (hoy - dt.timedelta(days=1)).isoformat()
    if re.search(r"last week|semana pasada", t):
        return (hoy - dt.timedelta(days=7)).isoformat()
    if re.search(r"last month|mes pasado", t):
        return (hoy - dt.timedelta(days=30)).isoformat()
    if re.search(r"last year|año pasado", t):
        return (hoy - dt.timedelta(days=365)).isoformat()
    numero = re.search(r"(\d+|una?|an?|one)\s+(d[ií]as?|days?|semanas?|weeks?|mes(?:es)?|months?|años?|years?)", t)
    if not numero:
        return ""
    n = int(numero.group(1)) if numero.group(1).isdigit() else 1
    dias = {"d": 1, "s": 7, "w": 7, "m": 30, "a": 365, "y": 365}[numero.group(2)[0]]
    return (hoy - dt.timedelta(days=n * dias)).isoformat()


def montos(texto):
    """'USD 1.000 - 3.000' o 'USD 1,000 - 3,000' -> [1000.0, 3000.0]"""
    numeros = [re.sub(r"[.,](?=\d{3}(?!\d))", "", n).replace(",", ".") for n in re.findall(r"\d[\d.,]*\d|\d", texto or "")]
    return [float(n) for n in numeros]


def desde_workana(consulta, fallos):
    """Workana (LatAm): el buscador devuelve JSON si se lo pide como XHR. Solo proyectos públicos."""
    for idioma in F.get("workana_idiomas", ["es", "en"]):
        for pagina in (1, 2, 3):
            url = f"https://www.workana.com/jobs?language={idioma}&query={quote(consulta)}&page={pagina}"
            datos = json_de(url, f"workana/{idioma}/{consulta}", fallos,
                            headers={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"})
            resultados = ((datos or {}).get("results") or {})
            for p in resultados.get("results", []):
                presupuesto = limpiar(p.get("budget"))
                valores = montos(presupuesto)
                maximo = max(valores) if valores else None
                yield dict(
                    fuente="Workana", empresa=f"{p.get('authorName') or 'cliente'} (Workana)",
                    puesto=limpiar(p.get("title")), ubicacion=UBICACION_FREELANCE,
                    url=f"https://www.workana.com/job/{p.get('slug', '')}", fecha=fecha_relativa(p.get("postedDate")),
                    texto=limpiar(f"{p.get('description', '')} Habilidades: "
                                  + ", ".join(h.get("anchorText", "") for h in p.get("skills") or [])),
                    presupuesto=f"{presupuesto} {'por hora' if p.get('isHourly') else 'fijo'}"
                                + ("" if p.get("hasVerifiedPaymentMethod") else " (pago sin verificar)"),
                    tarifa_max=maximo if p.get("isHourly") and "USD" in presupuesto else None,
                    fijo_max=maximo if not p.get("isHourly") and "USD" in presupuesto else None,
                    propuestas="".join(re.findall(r"\d+", p.get("totalBids") or "")),
                )
            if not ((resultados.get("pagination") or {}).get("nextPage")):
                break


def desde_hn_freelance(_, fallos):
    """Hilo mensual 'Ask HN: Freelancer? Seeking freelancer?': solo los comentarios SEEKING FREELANCER."""
    busqueda = json_de("https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&query=freelancer",
                       "hn/hilo", fallos)
    hilo = next((h for h in (busqueda or {}).get("hits", []) if "freelancer" in (h.get("title") or "").lower()), None)
    if not hilo:
        fallos.append("hn (no encontré el hilo del mes)")
        return
    datos = json_de(f"https://hn.algolia.com/api/v1/items/{hilo['objectID']}", "hn/comentarios", fallos)
    for c in (datos or {}).get("children", []):
        crudo = c.get("text") or ""
        texto = limpiar(crudo)
        if not re.match(r"\W*seeking\s+freelancer", texto, re.I):
            continue
        primera = limpiar(re.split(r"<p>", crudo, maxsplit=1)[0])
        yield dict(
            fuente="HN Seeking Freelancer", empresa=f"HN {c.get('author', '')}", puesto=primera[:120],
            ubicacion=UBICACION_FREELANCE, url=f"https://news.ycombinator.com/item?id={c.get('id')}",
            fecha=(c.get("created_at") or "")[:10], texto=texto,
        )


def desde_reddit(sub, fallos):
    """Subreddits de trabajos (r/forhire): solo los posts marcados [Hiring]."""
    datos = json_de(f"https://www.reddit.com/r/{sub}/new.json?limit=100", f"reddit/{sub}", fallos,
                    headers={"User-Agent": "job-radar/1.0 (busqueda de proyectos freelance)"})
    for hijo in ((datos or {}).get("data") or {}).get("children", []):
        d = hijo.get("data") or {}
        titulo = d.get("title", "")
        if not re.search(r"\[\s*hiring\s*\]", titulo, re.I):
            continue
        yield dict(
            fuente="Reddit", empresa=f"u/{d.get('author', '')}", puesto=titulo[:140], ubicacion=UBICACION_FREELANCE,
            url=f"https://www.reddit.com{d.get('permalink', '')}", fecha=fecha_de_epoch(d.get("created_utc")),
            texto=limpiar(d.get("selftext")),
        )


# Señales fuertes de trabajo por proyecto: ganan aunque el aviso también diga "full time" en otro lado.
POR_PROYECTO = re.compile(r"freelanc|part.?time|medio tiempo|hourly|por hora|por proyecto|project.?based|fractional", re.I)

TARIFA = re.compile(
    r"(?:\$|usd\s?)\s?(\d{1,3}(?:\.\d+)?)\s?(?:k\b)?(?:\s?(?:-|–|to|a)\s?(?:\$|usd\s?)?\s?(\d{1,3}(?:\.\d+)?))?"
    r"\s?(?:usd\s?)?(?:/|per\s|por\s|an?\s)\s?(?:h\b|hr|hour|hora)", re.I)


def tarifa_maxima(o):
    """Tarifa por hora máxima en USD: la que da la plataforma o la que dice el texto. None si no dice."""
    if o.get("tarifa_max") is not None:
        return o["tarifa_max"]
    valores = [float(n) for par in TARIFA.findall(o.get("texto", "")) for n in par if n]
    return max(valores) if valores else None


def compilar(f):
    """Deja listos los filtros que dependen de la corrida (config.json + línea de comandos)."""
    return dict(
        dias=f["antiguedad_maxima_dias"], anos_min=f["anos_minimos"], anos_max=f["anos_maximos"],
        dias_freelance=f.get("antiguedad_freelance_dias", f["antiguedad_maxima_dias"]),
        modalidad=re.compile(f["modalidad_si"], re.I) if f.get("modalidad_si") else None,
        full_time=re.compile(f["modalidad_no"], re.I) if f.get("modalidad_no") else None,
        # Con descartar_por_monto=false los montos chicos no se descartan: diario.py los marca en el reporte.
        tarifa_min=f.get("tarifa_minima_hora_usd") if f.get("descartar_por_monto", True) else None,
        fijo_min=f.get("presupuesto_fijo_minimo_usd") if f.get("descartar_por_monto", True) else None,
        palabras_si=[re.compile(g, re.I) for g in f["palabras_si"] if g],
        palabras_no=re.compile(f["palabras_no"], re.I) if f["palabras_no"] else None,
    )


def motivo_de_rechazo(o, hoy, f):
    nativo = o.get("fuente") in FREELANCE_NATIVO
    # En las plataformas freelance los títulos son libres ("Need help with my contact flow"): el tema lo decide palabras_si.
    if not nativo and not PUESTO_SI.search(o["puesto"]):
        return "puesto"
    if PUESTO_NO.search(o["puesto"]):
        return "seniority o rubro"
    if not o["url"]:
        return "sin url"
    if not nativo:
        global_real = LUGAR_GLOBAL.search(o["ubicacion"])
        if LUGAR_NO.search(o["ubicacion"]) or not (global_real or LUGAR_SI.search(o["ubicacion"] + " " + o["texto"][:1500])):
            return "ubicacion"
        todo = f"{o['puesto']} {o['texto'][:4000]}"
        if f.get("modalidad") and not f["modalidad"].search(todo):
            return "no es freelance"
        if f.get("full_time") and f["full_time"].search(todo) and not POR_PROYECTO.search(todo):
            return "full time"
    if o["fecha"]:
        try:
            if (hoy - dt.date.fromisoformat(o["fecha"])).days > (f.get("dias_freelance", f["dias"]) if nativo else f["dias"]):
                return "antigua"
        except ValueError:
            pass
    tarifa = tarifa_maxima(o)
    if f.get("tarifa_min") and tarifa is not None and tarifa < f["tarifa_min"]:
        return "paga poco"
    if f.get("fijo_min") and o.get("fijo_max") is not None and o["fijo_max"] < f["fijo_min"]:
        return "presupuesto bajo"
    pedidos = [int(n) for n in ANOS.findall(o["texto"]) if int(n) <= 15]
    if pedidos and max(pedidos) > f["anos_max"]:
        return "pide mas anos"
    if pedidos and max(pedidos) < f["anos_min"]:
        return "pide menos anos"
    todo = f"{o['puesto']} {o['texto']}"
    if not all(g.search(todo) for g in f["palabras_si"]):
        return "sin palabras clave"
    if f["palabras_no"] and f["palabras_no"].search(todo):
        return "palabra excluida"
    return None


def autocomprobacion():
    hoy = dt.date(2026, 12, 1)
    # Las palabras clave de tu config.json no entran en la prueba: solo se prueban las de la línea de comandos.
    CONFIG["filtros"] = {**CONFIG["filtros"], "palabras_si": [], "palabras_no": ""}
    base = dict(puesto="Backend Developer", url="https://x.com/1", ubicacion="Remote - Argentina", fecha="2026-11-28",
                texto="Contract role. We use Node.js and PostgreSQL. 3+ years of experience.")

    def motivo(cambios=None, **args):
        a = argparse.Namespace(palabras=None, sin_palabras=None, dias=None, anos_min=None, anos_max=None)
        vars(a).update(args)
        return motivo_de_rechazo({**base, **(cambios or {})}, hoy, compilar(filtros(a)))

    assert motivo() is None
    assert motivo(palabras=["backend"]) is None
    assert motivo(palabras=["frontend,node"]) is None
    assert motivo(palabras=["backend", "python"]) == "sin palabras clave"
    assert motivo(palabras=["post"]) is None  # cuenta como principio de palabra: postgres
    assert motivo(palabras=["sql"]) == "sin palabras clave"  # pero no en el medio
    assert motivo(sin_palabras="php, postgresql") == "palabra excluida"
    assert motivo(dias=2) == "antigua"
    assert motivo(anos_min=4) == "pide menos anos"
    assert motivo(anos_max=2) == "pide mas anos"
    assert motivo({"texto": "Contract. Node.js"}, anos_min=4) is None  # si no dice años, no se descarta
    if CONFIG["filtros"].get("modalidad_si"):
        assert motivo({"texto": "Full-time employee. Node.js"}) == "no es freelance"
    if CONFIG["filtros"].get("modalidad_no"):
        assert motivo({"texto": "tipo: Full Time. Contract. Node.js"}) == "full time"
        assert motivo({"texto": "Part-time contract, not full time. Node.js"}) is None
    if CONFIG["filtros"].get("tarifa_minima_hora_usd") and CONFIG["filtros"].get("descartar_por_monto", True):
        assert motivo({"texto": "Contract, $10-15/hr. Node.js"}) == "paga poco"
    assert motivo({"fecha": ""}, dias=1) is None
    assert fecha_relativa("Hace 3 horas", hoy) == "2026-12-01"
    assert fecha_relativa("Ayer", hoy) == "2026-11-30"
    assert fecha_relativa("Hace 2 semanas", hoy) == "2026-11-17"
    assert fecha_relativa("3 days ago", hoy) == "2026-11-28" and fecha_relativa("Yesterday", hoy) == "2026-11-30"
    assert a_usd(1500, "INR") == 18.0 and a_usd(100, "XYZ") is None
    assert montos("USD 1.000 - 3.000") == [1000.0, 3000.0] == montos("USD 1,000 - 3,000")
    assert montos("Over USD 3,000") == [3000.0] and montos("USD 15 - 45 / hour") == [15.0, 45.0]
    assert fecha_relativa("4 years ago", hoy) == "2022-12-02" and fecha_relativa("Hace 2 años", hoy) == "2024-12-01"
    assert fecha_relativa("Last month", hoy) == "2026-11-01" and fecha_relativa("3 weeks ago", hoy) == "2026-11-10"
    assert tarifa_maxima({"texto": "Rate: $15-20/hr, part time contract"}) == 20.0
    assert tarifa_maxima({"texto": "Budget $500 fixed"}) is None
    assert tarifa_maxima({"tarifa_max": 40.0, "texto": "$10/hr"}) == 40.0
    print("buscar.py: OK")
    return 0


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--detalle", action="store_true", help="una línea por fuente mientras busca")
    parser.add_argument("--test", action="store_true", help="comprobación rápida de los filtros, sin buscar")
    agregar_filtros(parser)
    args = parser.parse_args()
    if args.test:
        return autocomprobacion()
    f = compilar(filtros(args))
    logging.disable(logging.INFO)
    fuentes = json.loads((RAIZ / "fuentes.json").read_text(encoding="utf-8"))
    lectores = {
        "greenhouse": desde_greenhouse, "lever": desde_lever, "ashby": desde_ashby,
        "workable": desde_workable, "remote_rocketship": desde_remote_rocketship,
        "getonbrd": desde_getonbrd, "himalayas": desde_himalayas,
        "remotive": desde_remotive, "remoteok": desde_remoteok,
        "freelancer": desde_freelancer, "workana": desde_workana,
        "hn_freelance": desde_hn_freelance, "reddit": desde_reddit,
    }
    registradas = leer(CSV_DEFECTO)
    hoy = dt.date.today()
    fallos, candidatas, rechazos, vistas = [], [], {}, 0
    detalle = args.detalle
    for tipo, lector in lectores.items():
        for fuente in fuentes.get(tipo, []):
            antes_vistas, antes_cand = vistas, len(candidatas)
            for oferta in lector(fuente, fallos):
                vistas += 1
                motivo = motivo_de_rechazo(oferta, hoy, f)
                if motivo is None and buscar_duplicado(registradas + candidatas, oferta["url"], oferta["empresa"], oferta["puesto"])[0]:
                    motivo = "ya registrada"
                if motivo:
                    rechazos[motivo] = rechazos.get(motivo, 0) + 1
                    continue
                oferta["anos_pedidos"] = sorted({int(n) for n in ANOS.findall(oferta["texto"]) if int(n) <= 15})
                oferta["emails"] = sorted({e.lower() for e in EMAIL.findall(oferta["texto"]) if not e.lower().endswith(".png")})
                oferta["tarifa_detectada"] = tarifa_maxima(oferta)
                oferta["debajo_del_minimo"] = bool(
                    (F.get("tarifa_minima_hora_usd") and oferta["tarifa_detectada"] is not None
                     and oferta["tarifa_detectada"] < F["tarifa_minima_hora_usd"])
                    or (F.get("presupuesto_fijo_minimo_usd") and oferta.get("fijo_max") is not None
                        and oferta["fijo_max"] < F["presupuesto_fijo_minimo_usd"]))
                oferta["extracto"] = oferta.pop("texto")[:1800]
                candidatas.append(oferta)
            if detalle:
                print(f"{tipo:<17} {str(fuente)[:30]:<30} {vistas - antes_vistas:>5} ofertas | pasan {len(candidatas) - antes_cand}", flush=True)
    salida = RAIZ / "candidatos.json"
    salida.write_text(json.dumps(candidatas, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Revisadas: {vistas} | candidatas: {len(candidatas)} | filtradas: {rechazos}")
    if fallos:
        print(f"Fuentes sin datos ({len(fallos)}): " + ", ".join(fallos))
    for c in candidatas:
        print(f"- [{c['fuente']}] {c['empresa']} | {c['puesto']} | {c.get('presupuesto') or c['ubicacion'][:40]} | {c['fecha']} | {c['url']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

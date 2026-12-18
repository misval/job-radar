# job-radar

> **Fork freelance (misval):** esta versión busca **proyectos y clientes freelance de AWS / Amazon Connect**
> en vez de empleo full time. Suma Freelancer.com, Workana, el hilo mensual "Seeking Freelancer" de Hacker News
> y r/forhire; en las bolsas y ATS solo deja trabajos por contrato/freelance; descarta lo que paga menos de
> `tarifa_minima_hora_usd` (25) o proyectos fijos por debajo de `presupuesto_fijo_minimo_usd` (150); puntúa más
> alto lo que nombra Amazon Connect; y el agente redacta **propuestas** en lugar de cartas de postulación.
> El CSV sigue el pipeline `nueva → propuesta_enviada → conversacion → presupuesto_enviado → ganado/perdido`.
> Todo se ajusta en `config.example.json` (o tu `config.json` local) y `fuentes.json`.

[![Tests](https://github.com/Fabrizio9898/job-radar/actions/workflows/test.yml/badge.svg)](https://github.com/Fabrizio9898/job-radar/actions/workflows/test.yml)

**Tu búsqueda laboral en piloto automático, en tu PC.** Todos los días, a la hora que elijas, una
tarea programada de Windows revisa ~6.000 ofertas de las empresas y bolsas de empleo que vos
definas, descarta las que no son para vos, las registra sin duplicados en un CSV y te deja un
reporte con la cola del día y postulaciones redactadas, listas para revisar.

Sin cuentas, sin login, sin servidores pagos, sin tocar LinkedIn. Python + APIs públicas + el
Programador de tareas de Windows (o GitHub Actions si tu PC está apagada).

**Todo se configura editando dos archivos de texto, sin tocar código:**

| Qué | Dónde |
| --- | --- |
| Hora de la corrida | `instalar.ps1 -Hora 07:30` (o el cron del workflow) |
| Empresas y portales | `fuentes.json`: agregás el nombre de la empresa en Greenhouse, Lever, Ashby o Workable, o una búsqueda en las bolsas |
| Qué puestos sí y cuáles no | `config.json` → `filtros` (seniority, lenguajes, roles) |
| País y región | `config.json` → `pais`, `lugar_si`, `lugar_no` |
| Años de experiencia (mín. y máx.), antigüedad del aviso y palabras clave | `config.json` → `filtros`, o al correr: `--palabras backend --dias 7` |
| Tu stack, tus proyectos, tus textos | `config.json` → `ajuste`, `agente`, `mail` |
| Todo lo anterior, con formularios | `./run-gui.sh` o `run-gui.bat` (ver [Interfaz gráfica](#interfaz-gráfica)) |

![Corrida en la terminal](docs/capturas/01-terminal.png)

## En números

Medido el 8 de diciembre de 2026 en una notebook con Windows 11, corrida completa con la config de ejemplo:

| | |
| --- | --- |
| Ofertas revisadas por corrida | **6.438** de 101 fuentes |
| Candidatas en la primera corrida | 170 (41 con ajuste alto) |
| Segunda corrida | 0 nuevas: 247 reconocidas como ya registradas |
| Duración | **4 min 39 s** (incluye 1 s de pausa entre pedidos) |
| RAM pico | **26 MB** |
| Código | **~1.000 líneas** de Python en 5 archivos (sin contar comentarios ni líneas en blanco) |
| Dependencias | **1** para buscar (`scrapling`) y `ttkbootstrap` para la interfaz gráfica; el resto es la biblioteca estándar |
| Repo | 16 archivos de código y config, 78 KB |
| LLM / API key | **Ninguna**. Costo: $0 |

### ¿Y career-ops o ai-job-search?

Son excelentes, pero resuelven otra parte del problema. Los dos corren *dentro* de un agente de IA
(Claude Code, Codex...) y se usan de forma interactiva: abrís la sesión y le pedís que busque, evalúe
o arme el CV. job-radar es la capa de abajo: un proceso desatendido, sin LLM, que corre solo todos
los días y te deja la cola lista. Se pueden combinar: job-radar llena `ofertas.csv` y usás tu agente
favorito sobre esa lista.

| | job-radar | career-ops | ai-job-search |
| --- | --- | --- | --- |
| Corre solo todos los días | ✅ Tarea de Windows / Actions | A mano (se puede automatizar) | A mano |
| Necesita IA | ❌ No | ✅ Un CLI de IA | ✅ Claude Pro/Max o API |
| Stack | Python + 1 dependencia | Node.js (+ Playwright, Go opcional) | Claude Code + Python + Bun + LaTeX |
| Fuentes | APIs públicas de ATS + 5 bolsas | Escáner de portales (180+ empresas) | Skills de portales de la comunidad |
| CV a medida / prep. de entrevista | ❌ | ✅ | ✅ |

---

## Qué hace, paso a paso

```
              09:00  Programador de tareas de Windows  (o cron de GitHub Actions)
                                    │
                                    ▼
                             run-diario.bat
                                    │
                                    ▼
┌──────────────────────── scripts/diario.py ─────────────────────────┐
│                                                                    │
│  1. scripts/buscar.py ── descarga ──▶ Greenhouse · Lever · Ashby   │
│                                       Workable · Get on Board      │
│                                       Himalayas · Remotive         │
│                                       Remote OK · Remote Rocketship│
│                                                                    │
│  2. filtra por puesto, seniority, stack, ubicación, antigüedad     │
│     y años pedidos (regex de config.json)                          │
│                                                                    │
│  3. scripts/ofertas.py ── deduplica contra ofertas.csv             │
│     (URL normalizada sin utm/gh_src, o empresa + puesto)           │
│                                                                    │
│  4. puntúa el ajuste (alto/medio/bajo) contando tu stack en el aviso│
│                                                                    │
│  5. si el aviso trae un mail humano: arma un .eml con el CV        │
│     adjunto en el idioma del aviso (opcional: lo envía por Gmail)  │
│                                                                    │
│  6. escribe postulaciones/diario-FECHA.md con toda la cola         │
└────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
              scripts/agente.py --cola 5   (cuando vos quieras)
      lee cada aviso, detecta qué pide, qué tenés y qué te falta, elige
      tu proyecto más relevante y redacta el párrafo para el formulario y
      un mensaje de ≤200 caracteres para la invitación de LinkedIn.
```

### Detalles técnicos

- **Sin scraping frágil donde no hace falta.** Greenhouse, Lever, Ashby y Workable exponen las
  ofertas de cada empresa como JSON público (`boards-api.greenhouse.io/v1/boards/{empresa}/jobs`,
  `api.lever.co/v0/postings/{empresa}`, etc.). Agregar una empresa es agregar su slug a
  `fuentes.json`. Solo Remote Rocketship se lee como HTML, con [Scrapling](https://github.com/D4Vinci/Scrapling).
- **Tolerante a fallos.** Cada fuente va en su propio `try`; si un sitio bloquea o cae, se anota en
  "Fuentes sin datos" y la corrida sigue. Pausa de 1 s entre pedidos.
- **Filtros explicables.** Cada oferta descartada suma a un motivo (`puesto`, `seniority o stack`,
  `ubicacion`, `antigua`, `pide mas anos`, `ya registrada`), así ves por qué no te llegó algo y
  afinás las regex.
- **Años pedidos.** Busca patrones como `3+ years`, `2-4 años` en el texto del aviso y descarta lo
  que pide más de `anos_maximos`.
- **CSV como base de datos.** `ofertas.csv` es la fuente de verdad: estado (`nueva → aplicada →
  respondida → entrevista → oferta/rechazada/descartada`), ajuste, verificación, contacto, fechas.
  Escritura atómica (archivo temporal + `replace`) para no corromperlo si se corta la luz.
- **Idioma automático.** Cuenta palabras frecuentes en español e inglés para elegir el CV, el mail
  y el texto en el idioma del aviso.
- **Mails solo a humanos.** Ignora `no-reply@`, `privacy@`, y los mails de soporte de los propios
  agregadores y ATS.
- **Nada se envía por defecto.** Sin `--enviar` solo quedan borradores `.eml` (doble clic, se abren
  en tu cliente de correo con el CV adjunto).
- **Autocomprobación.** `diario.py --test` y `agente.py --test` validan reglas clave antes de cada
  corrida en Actions.

---

## Instalación (Windows, 3 minutos)

Requisitos: Python 3.11+ y Git.

```powershell
git clone https://github.com/TU-USUARIO/job-radar.git
cd job-radar
powershell -ExecutionPolicy Bypass -File instalar.ps1            # a las 09:00
# powershell -ExecutionPolicy Bypass -File instalar.ps1 -Hora 08:30
```

El instalador:
1. crea `.venv` e instala dependencias,
2. copia `config.example.json` a `config.json`,
3. corre la autocomprobación,
4. registra la tarea **JobRadarDiario** en el Programador de tareas (diaria, y si la PC estaba
   apagada a esa hora corre apenas se prende).

Después:

1. **Completá `config.json`** (ver abajo).
2. **Poné tus CV** en `cv/CV_ES.pdf` y `cv/CV_EN.pdf` (o cambiá las rutas en la config).
3. **Ajustá `fuentes.json`** con las empresas que te interesan.
4. Probá: `.\run-diario.bat` y abrí `postulaciones\diario-FECHA.md`.

### Linux

```bash
./instalar.sh                  # a las 09:00, con un timer de systemd del usuario (sin sudo)
# ./instalar.sh --hora 08:30
# ./instalar.sh --sin-tarea    # solo instala, sin programar
./run-diario.sh                # corrida completa, igual que la tarea
systemctl --user list-timers jobradar-diario.timer   # próxima corrida
```

Si la PC estaba apagada a esa hora, corre apenas se prende. Para quitar la tarea:
`systemctl --user disable --now jobradar-diario.timer`.
En macOS: `./instalar.sh --sin-tarea` y un `cron` que ejecute `run-diario.sh`.

---

## Configuración

### `config.json`

| Clave | Qué controla |
| --- | --- |
| `perfil` | Nombre, mail, portfolio y GitHub que usan los mails y mensajes |
| `cv` | Ruta del CV en español y en inglés |
| `pais` | País para filtrar Get on Board y Himalayas |
| `filtros.puesto_si` / `puesto_no` | Regex sobre el título: qué roles sí y cuáles no (seniority, lenguajes que no usás) |
| `filtros.lugar_si` / `lugar_global` / `lugar_no` | Regex de ubicación: tu región, "worldwide", y exclusiones tipo "US only" |
| `filtros.anos_minimos` / `anos_maximos` | Descarta avisos que piden menos o más años de experiencia (si el aviso no dice años, pasa) |
| `filtros.antiguedad_maxima_dias` | Descarta avisos viejos |
| `filtros.palabras_si` | Lista de regex sobre título + descripción: tienen que aparecer todas. Ej.: `["backend\|api", "node"]` |
| `filtros.palabras_no` | Regex sobre título + descripción: si aparece, se descarta. Ej.: `"wordpress\|php"` |

#### Filtros al correr

Los mismos filtros se pueden pasar en la línea de comandos, a `diario.py` o a `buscar.py`. Se suman a
los de `config.json` y pisan sus valores solo en esa corrida, así probás combinaciones sin editar nada:

```powershell
.venv\Scripts\python scripts\diario.py --palabras backend --dias 7
.venv\Scripts\python scripts\buscar.py --palabras "node,nestjs" --palabras api --sin-palabras "php,wordpress" --anos-min 2 --anos-max 4
```

| Opción | Qué hace |
| --- | --- |
| `--palabras a,b` | Título o descripción con `a` o `b`. Repetida, tiene que cumplir cada una (Y) |
| `--sin-palabras a,b` | Descarta si aparece `a` o `b` |
| `--dias N` | Solo avisos de los últimos N días |
| `--anos-min N` / `--anos-max N` | Rango de años de experiencia pedidos |

Las palabras se buscan al principio de una palabra y sin importar mayúsculas: `api` encuentra "API" y
"APIs", pero `sql` no encuentra "PostgreSQL". Cada descarte suma a su motivo en el resumen
(`sin palabras clave`, `palabra excluida`, `pide menos anos`...), así ves cuánto recorta cada filtro.
| `ajuste.stack` | Regex de tu stack; cuántas coincidencias dan ajuste `alto` / `medio` |
| `agente.stack` / `brecha` | Lo que sabés y lo que no, para el análisis de cada aviso |
| `agente.proyectos` | Tus proyectos y qué palabras del aviso los vuelven relevantes |
| `agente.pitch_*` / `mensaje_*` | Plantillas de texto (`{puesto}`, `{empresa}`, `{stack}`, `{proyecto}`, `{corto}`...) |
| `mail` | Asunto y cuerpo de los mails, en español e inglés |

### `fuentes.json`

```json
{
  "greenhouse": ["gitlab", "vercel"],        // boards.greenhouse.io/<slug>
  "lever":      ["toptal"],                  // jobs.lever.co/<slug>
  "ashby":      ["supabase", "n8n"],         // jobs.ashbyhq.com/<slug>
  "workable":   ["bairesdev"],               // apply.workable.com/<slug>
  "getonbrd":   ["react", "node"],           // búsquedas
  "himalayas":  ["typescript"],
  "remotive":   ["react"],
  "remoteok":   ["node"],
  "remote_rocketship": ["country/argentina/jobs/fullstack-developer/"]
}
```

El slug sale de la URL de la página de empleos de cada empresa.

### Mails automáticos (opcional)

Copiá `.env.example` a `.env`, poné tu Gmail y una
[clave de aplicación](https://myaccount.google.com/apppasswords), y agregá `--enviar --max 8` a
`run-diario.bat` (`"scripts\diario.py" --enviar --max 8`). Solo envía a ofertas con ajuste alto o
medio y nunca más de `--max` por día. Recomendado: dejarlo apagado y revisar los borradores.

---

## Interfaz gráfica

Si preferís no editar archivos, abrí la interfaz:

```bash
./run-gui.sh                  # Linux / macOS
```
```powershell
.\run-gui.bat                 # Windows (o doble clic)
```

| Pantalla | Qué hace |
| --- | --- |
| **Buscar ahora** | Corre la búsqueda con un botón y muestra el avance en vivo. Opcional: enviar mails, palabras clave, últimos N días |
| **Búsquedas** | Un item por día con sus números; **Revisar** abre los mails enviados, las postulaciones, las ofertas con mail (borrador listo) y las que se aplican en el link, con **Ver oferta**, **Ir a la oferta** y **Ya me postulé** |
| **Mi perfil** | Nombre, mail, links, CV y la cuenta de Gmail. Guarda en `config.json` y `.env` |
| **Parámetros de búsqueda** | `config.json` en pestañas: Filtros (obligatoria), Ajuste, Agente, Proyectos y Mails. Las regex se muestran como listas de términos y se validan antes de guardar |
| **Fuentes** | Catálogo por rubro (`catalogo_fuentes.json`: tecnología, finanzas, salud, comercio, marketing, logística, educación, turismo, videojuegos, RRHH, atención al cliente, diseño y empresas de LATAM) para tildar empresas y búsquedas, y edición directa de `fuentes.json` |

Para buscar en otros rubros, además de tildar sus fuentes sumá esos puestos a «Puestos que sí» (botón
**Sumar puestos sugeridos** en cada rubro): los filtros de ejemplo son de tecnología.

### Ejecutable con doble clic

```bash
.venv/bin/pyinstaller job-radar.spec --distpath . --workpath build      # Linux
```
```powershell
.venv\Scripts\pyinstaller job-radar.spec --distpath . --workpath build  # Windows
```

Deja `job-radar` (o `job-radar.exe`) en la raíz del proyecto: abrilo con doble clic. Tiene que quedar en esa carpeta,
porque ahí lee `config.json`, `fuentes.json`, `ofertas.csv` y `postulaciones/`. Se compila en cada sistema
(el de Linux no corre en Windows ni al revés).

En Linux, si falta Tk: `sudo dnf install python3-tkinter` (Fedora) o `sudo apt install python3-tk` (Debian/Ubuntu).
El código está en `scripts/gui/` (un módulo por pantalla); la lógica sin interfaz, en `scripts/gui/datos/`, se prueba con
`python scripts/gui/datos/autotest.py`.

---

## Uso diario

```powershell
.\run-diario.bat                                   # corrida completa (lo mismo que la tarea)
.venv\Scripts\python scripts\diario.py --sin-buscar   # rearma el reporte en 2 s

.venv\Scripts\python scripts\agente.py --cola 5       # redacta las 5 mejores pendientes
.venv\Scripts\python scripts\agente.py https://...    # una oferta puntual

.venv\Scripts\python scripts\ofertas.py resumen
.venv\Scripts\python scripts\ofertas.py list --estado nueva --ajuste alto
.venv\Scripts\python scripts\ofertas.py set URL estado=aplicada
.venv\Scripts\python scripts\ofertas.py set URL estado=descartada motivo_descarte="Pide 8 años"
.venv\Scripts\python scripts\ofertas.py add url=... empresa=... puesto=... ajuste=alto
.venv\Scripts\python scripts\ofertas.py validate
```

| Reporte del día | Postulación redactada por el agente |
| --- | --- |
| ![Reporte](docs/capturas/02-reporte.png) | ![Agente](docs/capturas/04-agente.png) |

![ofertas.csv](docs/capturas/05-ofertas-csv.png)

### Qué queda en disco

| Archivo | Contenido |
| --- | --- |
| `ofertas.csv` | Todas las ofertas y su estado. Abrilo en Excel o Sheets |
| `postulaciones/diario-FECHA.md` | La cola del día: enviadas, con mail para revisar, y para aplicar en el link |
| `postulaciones/FECHA/*.eml` | Borradores de mail con el CV adjunto |
| `postulaciones/FECHA/*.md` | Postulaciones redactadas por `agente.py` |
| `postulaciones/historial-diario.log` | Una entrada por corrida |
| `candidatos.json` | Salida cruda de la última búsqueda |

---

## Si la PC está apagada: GitHub Actions

`.github/workflows/buscar.yml` corre la misma búsqueda todos los días en un runner de GitHub (gratis)
y commitea `ofertas.csv` y el reporte del día. Activalo en la pestaña **Actions** y forzá una corrida
con **Run workflow**.

> **Usá un repo privado** para tu búsqueda real (botón *Use this template* → *Private*): el bot
> commitea tus ofertas y tu config.

Algunas bolsas (Remote OK, Himalayas, Remote Rocketship) bloquean IPs de datacenters, así que en
Actions pueden quedar en "Fuentes sin datos". Las APIs de los ATS funcionan siempre.

---

## Reglas que respeta

- Solo páginas y APIs públicas, sin iniciar sesión y sin evadir protecciones. Pausa entre pedidos.
- No automatiza LinkedIn, Indeed ni Computrabajo (riesgo de baneo y contra sus términos).
- Registra cada oferta **antes** de postular y nunca repite una.
- No envía nada sin `--enviar`. Los textos del agente usan solo lo que pusiste en tu config:
  no inventa experiencia.

## Licencia

MIT. Usalo, forkealo, mejoralo. Si conseguís laburo con esto, contalo.

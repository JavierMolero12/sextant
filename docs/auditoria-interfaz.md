# Auditoría de la interfaz de sextant

Fecha: 2026-12-04 · Rama `claude/ui-rediseno-3d-468e6e`, desde `fase-1` (commit 4026041) · Fase 1 del encargo `docs/prompts/mejora-interfaz-y-3d.md`.

## Punto de partida

| Comprobación | Resultado |
|---|---|
| `pytest` | 260 tests, todos en verde (8,9 s) |
| `ruff check` | Sin avisos |
| `ruff format --check` | 38 ficheros ya formateados |

## Cómo se hicieron las capturas

- El servidor se arrancó desde este worktree con `PYTHONPATH=src`, sin clave de Anthropic ni token de GitHub, y con un perfil de AWS que no existe. Así no se pudo llamar ni a AWS, ni a GitHub, ni a Anthropic. La cabecera dice «cuenta desconocida» por eso.
- Para los estados con datos se usó el `?demo=1` que ya existe en `app.js`: pinta en el navegador los tres casos del diseño con datos inventados. El estado «AWS coincide con el código» y la réplica del ensayo 3 (con el paso «Leer código» → 404) se pintaron con los mismos eventos SSE que manda el servidor, inyectados en la página.
- Edge sin ventana, controlado por CDP, a 375, 768 y 1280 px de ancho y 800 px de alto (375 con emulación de móvil).

Capturas en `docs/capturas/antes/`:

| Estado | Ficheros |
|---|---|
| Sin escanear | `1-sin-escanear-{375,768,1280}.png` |
| Escaneando (a mitad de la demo) | `2-escaneando-{375,768,1280}.png` |
| Con drift: tres tarjetas, propuesta y PR abierto con su seguimiento | `3-con-drift-{375,768,1280}.png` (página entera) |
| AWS coincide con el código | `4-coincide-{375,768,1280}.png` |
| Réplica del ensayo 3: «1 recursos distintos», el 404 en rojo, el UUID | `5-ensayo-real-{375,1280}.png` (página entera) |
| Escritorio estrecho, sin emulación de móvil | `6-escritorio-380*.png` |

Ninguna captura lleva el id de la cuenta: solo «…4821», el valor inventado de la demo.

## Problemas

Prioridad: **P0** rompe una regla del diseño o confunde en la demo. **P1** se ve en la demo o en la entrevista. **P2** es pulido. Esfuerzo: **S** menos de 1 h, **M** de 1 a 3 h, **L** más de 3 h.

### Los que ya conocías

| # | Problema | Dónde | Impacto | Arreglo propuesto | Esf. | Prio. |
|---|---|---|---|---|---|---|
| 1 | **Desplazamiento horizontal en pantallas estrechas.** No lo provoca el diff, que ya se desplaza dentro de su recuadro (`overflow-x: auto`). Lo provocan los valores largos en monoespaciada sin punto de corte: el SHA de 40 caracteres de `list_recent_commits`, los UUID de CloudTrail o un ARN. Medido: a 350 px el SHA ya sobresale de la tarjeta, y a 320 px la página mide 329 px. En el panel integrado de ~380 px pasa antes, porque la barra vertical resta unos 15 px. | `styles.css:36` (`code`), `app.js:287` (la referencia de la prueba) | Barra horizontal en móvil y en el panel lateral. Se vio en el ensayo 1. | `overflow-wrap: anywhere` en `code`, y acortar los ids largos al pintarlos (SHA de 7 caracteres, UUID con sus 8 primeros y 4 últimos), con el valor completo en `title` y un botón de copiar. Un test de navegador que falle si `scrollWidth > clientWidth` a 320, 375, 768 y 1280 px. | S | **P0** |
| 2 | **«1 recursos distintos»**: falta la concordancia de número. | `mcp_server.py:87` | Errata visible en el primer paso de cada demo. | Una función `plural(n, "recurso distinto", "recursos distintos")` con test. Úsala también en el resumen de CloudTrail («1 cambios», `tools/cloudtrail.py:67-76`) y en «Conectado a 1 interfaces» (`tools/network.py:77-79`), que tienen el mismo fallo. | S | **P1** |
| 3 | **El 404 de un fichero que aún no existe sale en rojo**, como un error: «GitHub respondió 404: Not Found (no existe o el token no tiene acceso)». Es lo normal cuando el agente comprueba si el guardrail ya está. | `tools/infra.py:29-36`, `github.py:13`, pintado en `app.js:438` y `styles.css:192-194` | En la demo parece que algo falló justo antes de la propuesta. Pasó en los ensayos 2 y 3. | `read_terraform_file` usa `get_file_or_none`. Si el fichero no existe, devuelve `ok` con `exists: false` y el resumen «El fichero aún no existe en sextant-infra». El token sin acceso sigue siendo error (se comprueba el repositorio antes, como ya hace `propose_fix`). Además, en la página, tres tonos de paso: correcto, neutro y error, y los dos últimos no solo con color. | S | **P0** |
| 4 | **El «quién» es un UUID** (`04581448-a041-7078-6aca-533fc73c74ff`): es el nombre de sesión que pone `aws login`. Sin contexto parece un dato roto. Y peor: cuando el evento no trae `Username`, la herramienta usa `userIdentity.arn`, que **lleva el id de la cuenta completo** (ver el n.º 10). | `tools/cloudtrail.py:24` | El dato más importante de la tarjeta no se entiende. | Un campo nuevo `who` en cada evento: `{kind, label, session, role}`. Si el ARN es `assumed-role/<rol>/<sesión>`, la etiqueta es el rol («AccountFullAccessRole») y la sesión va acortada («sesión 04581448…74ff»). Si es un usuario IAM, su nombre. En la tarjeta, un texto corto que explica qué es: «Sesión de `aws login`: AWS no guarda el nombre de la persona, sino el id de la sesión». La cuenta, siempre como «…5539». Con test. | M | **P1** |
| 5 | **Un grupo de seguridad que no existe se valora como «latente»**: `describe_network_interfaces` con un filtro de id inexistente devuelve una lista vacía, y eso se lee como «no está conectado a nada». | `tools/network.py:70-74` | Si el modelo se equivoca de id, la tarjeta da una conclusión falsa con aspecto de prueba. Rompe «el agente nunca se inventa nada». | Antes, `describe_security_groups(GroupIds=[id])`. Si AWS responde `InvalidGroup.NotFound`, error claro: «El grupo sg-… no existe en eu-north-1». Test con el `Stubber`. Ojo: es la herramienta que escribiste tú en la fase 1, así que te propongo el cambio y lo revisamos juntos antes de tocarla. | S | **P0** |
| 6 | **Un escaneo desde otra pestaña sustituye al anterior sin avisar**, y el botón de la primera responde «No encuentro esa propuesta». | `web/app.py:213` y `:237`, `app.js:541-564` | Confunde en la demo. Pasó en el ensayo 2. | Cada escaneo tiene un id. El servidor lo manda en un evento SSE nuevo, `scan_started`, y lo da en `GET /api/scan/latest`. La página lo comprueba al volver a la pestaña y cada 30 s. Si ya no es el último, muestra «Este informe ya no es el último: se escaneó otra vez a las 12:41. Vuelve a escanear para ver el actual.» y desactiva «Abrir Pull Request». Test del aviso. | M | **P1** |
| 7 | **No se ve el coste del escaneo.** Nadie lee `response.usage`. | `agent.py:196-219` (la llamada y `ScanFinished`), `web/app.py:132-137` | La pregunta «¿cuánto cuesta un escaneo?» es casi segura en la entrevista. El ensayo 1 lo dejó «pendiente de medir». | Sumar `input_tokens`, `output_tokens`, `cache_creation_input_tokens` y `cache_read_input_tokens` de cada respuesta. Calcular el coste con los precios del modelo que respondió (`response.model`: con `fallbacks` puede no ser el configurado), sacados de la skill `claude-api` al implementarlo y guardados en una tabla del código con su fecha. Se añade un campo `usage` a `scan_finished`. En la página: «7 pasos · 15 s · 41 200 tokens de entrada, 3 100 de salida · ≈ 0,17 USD». Si el modelo no está en la tabla, se dice «coste desconocido» en vez de inventarlo. Con test. | M | **P1** |
| 8 | **`.claude/launch.json` lleva una ruta absoluta** con tu usuario de Windows (`C:\Users\javi\…\.venv\Scripts\python.exe`). Además, desde un worktree arranca el código de la carpeta principal, no el del worktree: el paquete está instalado en modo editable desde allí. | `.claude/launch.json:6` | El repositorio es público: enseña tu usuario y no funciona en otra máquina. | `"runtimeExecutable": "python"` con `"runtimeArgs": ["-m", "sextant.web"]` y una nota en el README para activar el entorno. Para la auditoría añadí una segunda configuración temporal (`sextant-web-auditoria`, sin claves y con `PYTHONPATH=src`). No está en ningún commit y la quito al arreglar este punto. | S | **P1** |
| 9 | **Accesibilidad.** Lo que encontré, punto por punto: | | | | | |
| 9a | Contraste. Por debajo de 4,5:1 (AA): las píldoras «1 riesgo alto» (4,42) y «1 legítima» (4,38), y la etiqueta «RIESGO BAJO» sobre su tarjeta (4,24). El foco azul `#4493f8` sobre blanco da 3,1:1, justo por encima del mínimo de 3:1. | `styles.css:100-102`, `:127`, `:68` | Se lee mal al sol o en un proyector. | Paleta nueva con todos los pares por encima de 4,5:1, comprobados con un script. | S | P1 |
| 9b | Foco visible solo en tres clases de botón. Los enlaces del resumen y la lista de pasos (que se desplaza) no lo tienen, y la lista no se puede desplazar con teclado. | `styles.css:68`, `:185` | Con teclado se pierde el foco. | Un `:focus-visible` global y `tabindex="0"` con nombre en la lista de pasos. | S | P1 |
| 9c | `aria-live` en la `<ol>` entera: cada paso se pinta dos veces («…» y el resultado), así que el lector de pantalla lo anuncia todo dos veces. Las píldoras también tienen `aria-live` y se anuncian en cada evento. | `index.html:26`, `:37`, `app.js:437-443` | Ruido para quien usa lector de pantalla. | Una sola región viva con un texto corto («Paso 3 terminado: Ver a qué está conectado»). Las píldoras sin `aria-live`. | S | P1 |
| 9d | El estado del paso (correcto o error) y las etapas del seguimiento solo se distinguen por el color: título verde o rojo, y un punto de color. | `styles.css:178`, `:192-194` | Para quien no distingue el rojo del verde, todos los pasos son iguales. | Icono y texto, además del color («Error», «Aún no existe»). | S | P1 |
| 9e | `prefers-reduced-motion`: hoy no hay animaciones, así que no falla nada. Queda como regla para el rediseño y la vista 3D. | — | — | Toda transición, dentro de `@media (prefers-reduced-motion: no-preference)`. | S | P2 |
| 9f | Las tarjetas son `<article>` sin encabezado, y la página solo tiene un `<h1>`. | `app.js:362-369` | Con lector de pantalla no se puede saltar de tarjeta en tarjeta. | Un `<h2>` por tarjeta con el veredicto y el recurso. | S | P2 |

### Los que he encontrado además

| # | Problema | Dónde | Impacto | Arreglo propuesto | Esf. | Prio. |
|---|---|---|---|---|---|---|
| 10 | **El id de la cuenta puede salir completo en la página.** Nada oculta los ids de 12 cifras en los eventos SSE: ni en los resúmenes de los pasos, ni en las pruebas, ni en el texto del modelo. Solo se ocultan en el texto del PR (`redact`). Basta un evento de CloudTrail sin `Username` (n.º 4) o que el modelo cite un ARN. | `web/app.py:96` (`sse`), `tools/cloudtrail.py:24` | Rompe una regla que no se negocia, y la página sale en el vídeo. | Ocultar en el servidor, en la salida (`sse()`), cualquier id de 12 cifras como «…5539», con la expresión que ya usa `redact`. Test que lo compruebe en cada tipo de evento. | S | **P0** |
| 11 | **La demo actual (`?demo=1`) no dice que lo es**, y su «Ver PR #1 en GitHub» apunta a un PR real de `sextant-infra`. Además vive solo en el navegador: no pasa por el bucle, las reglas ni la verificación de pruebas, así que no sirve para los tests. | `app.js:604-810`, `:786`, `:806` | Quien la vea puede creer que es un escaneo real, y el enlace lleva a un PR que no tiene nada que ver. | Ver la decisión 1 más abajo. | M | **P1** |
| 12 | **La información importante no se lee de un vistazo.** Quién, cuándo y desde dónde están dentro de la explicación del modelo. Las pruebas son una fila de nombres de herramienta en monoespaciada, y la referencia repite el detalle (el id del evento sale dos veces). La «Regla fija» parece un recuadro desactivado. | `app.js:362-389`, `styles.css:135-140` | Es lo que el encargo pide: el veredicto y el recurso arriba, y las pruebas como evidencias verificables. | Rediseño de la tarjeta (fase 2): veredicto, recurso y cambio arriba; una fila «quién · cuándo · desde dónde» con datos estructurados; y las pruebas como lista con la fuente en texto normal («CloudTrail», «EC2», «Git») y el id acortado. | M | P1 |
| 13 | Las píldoras enseñan los ceros («0 legítimas», «0 riesgo bajo») y el resumen del agente repite lo que ya dicen las tarjetas. | `app.js:262-266`, `:485-488` | Ruido en la parte de arriba. | Solo los recuentos distintos de cero. El resumen, plegado debajo de las tarjetas. | S | P2 |
| 14 | El seguimiento del PR es una lista que crece («Esperando aprobación», «PR fusionado»…). La primera etapa sigue ahí aunque ya no sea cierta, y dice «aprobación» cuando el diseño no exige revisión. | `app.js:19-28`, `:295-313` | No se ve de un vistazo en qué punto está el PR. | Una pista de 4 etapas fijas (abierto → fusionado → aplicado → resuelto) que se van marcando, y «Esperando a que lo fusiones». | S | P2 |
| 15 | La cabecera no dice qué modelo se usa ni qué repositorio se vigila, aunque `/api/info` ya lo devuelve. | `index.html:9-20`, `app.js:224-227` | Contexto útil en la entrevista. | Añadirlo en una línea secundaria. | S | P2 |
| 16 | `pyproject.toml` solo empaqueta `static/*`, sin subcarpetas. Las fuentes y `static/vendor/` (Three.js) se quedarían fuera de una instalación que no sea editable. | `pyproject.toml` (`package-data`) | La vista 3D fallaría en una instalación limpia. | `"static/**/*"`. | S | P1 (al hacer la fase 3) |
| 17 | Estado vacío y estado «coincide» muy pobres: una frase gris, sin decir qué se va a comprobar ni cuándo fue el último escaneo bueno. | `index.html:32`, `app.js:391-397` | Es lo primero y lo último que se ve en la demo. | Texto que explique qué compara sextant y con qué permisos; «AWS coincide con el código» con hora, recursos revisados y duración. | S | P2 |

## Decisiones que necesito de ti

1. **El modo de demostración (n.º 11).** Recomiendo hacerlo **en el servidor**: `?demo=1` (o `SEXTANT_DEMO=1` para todo el servidor) reproduce un escaneo grabado con el bucle real del agente, un modelo con guion y unas herramientas que devuelven los fixtures de `tests/`. Así pasa por las reglas fijas, la verificación de pruebas y el ocultado de la cuenta, y lo pueden usar los tests. Abrir el PR y el seguimiento también se simulan, sin enlace a GitHub. Una franja fija dice «Demostración: datos grabados. No se llama a AWS, GitHub ni Anthropic.» Lo que hay ahora en `app.js` se borra.
2. **Cambios en los contratos.** Todos son añadidos, ninguno quita ni cambia lo que hay:
   - un evento SSE nuevo, `scan_started` (n.º 6);
   - el campo `usage` en `scan_finished` (n.º 7);
   - el campo `who` en los eventos de CloudTrail (n.º 4);
   - el campo `exists` en `read_terraform_file` (n.º 3);
   - la ruta `GET /api/scan/latest` (n.º 6).
   
   Actualizo los tests de cada uno.
3. **El n.º 5 toca tu herramienta** `get_security_group_usage`. ¿Lo cambio yo y lo revisamos, o prefieres escribirlo tú, como manda el diseño para esa pieza?
4. **¿Hay algún punto que quieras aparcar?** Mi propuesta de orden: los P0 (1, 3, 5, 10) y el modo de demostración primero, porque el rediseño se apoya en ellos; después la fase 2 con los P1 y P2 de la interfaz.

## Estado (fase 2, dirección B «cuaderno de guardia»)

Capturas del después en `docs/capturas/despues/` (375, 768 y 1280 px; modo oscuro y claro), con la demo del servidor. En ninguna hay desplazamiento horizontal, tampoco a 320 px (`docs/capturas/p0/`).

| # | Estado | Cómo |
|---|---|---|
| 1 | Arreglado | `overflow-wrap: anywhere` en el código y las referencias; los ids largos se acortan a la vista (el completo queda en el `title`). |
| 2 | Arreglado | `display.plural` en drift, CloudTrail y red; `plural()` también en la página. |
| 3 | Arreglado | `read_terraform_file` devuelve `exists: false` y el paso sale en tono neutro («–», sin resultado), no en rojo. |
| 4 | Arreglado | `who` con rol y sesión acortada; la nota explica que es una sesión de `aws login`. |
| 5 | Arreglado, pendiente de tu revisión | `get_security_group_usage` comprueba antes que el grupo existe. Es tu herramienta: revísala. |
| 6 | Arreglado | `scan_started` con id y `GET /api/scan/latest`; la página avisa y desactiva «Abrir Pull Request» si hay un escaneo más nuevo. |
| 7 | Arreglado | `costs.ScanUsage`, precios por modelo de cada respuesta; la línea de coste va bajo el veredicto. |
| 8 | Arreglado | `launch.json` con ruta relativa (`.venv/Scripts/python.exe`), `PYTHONPATH=src` y una configuración `sextant-web-demo`. |
| 9a | Arreglado | Paleta nueva; `tests/test_contrast.py` comprueba AA en los dos temas (el par más justo, 5,44:1). |
| 9b | Arreglado | `:focus-visible` global; el registro de pasos y el diff se alcanzan con el teclado. |
| 9c | Arreglado | Una sola región viva con frases cortas («Paso 3 terminado: …»). |
| 9d | Arreglado | Riesgo con forma (▲ ◆ ✓ ○) y texto; pasos con ✓ – ✕ y su palabra para el lector de pantalla. |
| 9e | Arreglado | El único parpadeo (escaneo en curso) está dentro de `prefers-reduced-motion: no-preference`. |
| 9f | Arreglado | Un `<h3>` por hallazgo con veredicto y recurso; `<h1>` y `<h2>` en la página. |
| 10 | Arreglado | `mask_account_ids` en cada evento SSE. |
| 11 | Arreglado | Demo en el servidor (`?demo=1` o `SEXTANT_DEMO=1`), franja «Demo», PR simulado sin enlace. |
| 12 | Arreglado en parte | Veredicto, recurso y cambio arriba; pruebas en tabla con la fuente en palabras e id acortado; «Regla fija» con su propio estilo. **Aparcado:** la fila estructurada «quién · cuándo · desde dónde» dentro del hallazgo. El hallazgo solo trae lo que el modelo escribe en las pruebas; para enseñarlo con datos haría falta enlazar el hallazgo con el resultado de CloudTrail (otro cambio de contrato). Hoy se ve en el registro del agente. |
| 13 | Arreglado | Solo recuentos distintos de cero; el resumen del agente, plegado debajo. |
| 14 | Arreglado | Pista fija Abierto → Fusionado → Aplicado → Resuelto, con la etapa que falla marcada. |
| 15 | Arreglado | Repositorio y modelo en la cabecera (se ocultan por debajo de 1100 px). |
| 16 | Arreglado | `package-data`: `static/**/*` y `sextant.demo/*.json`. |
| 17 | Arreglado | Estado inicial que explica qué compara y que solo lee; «AWS coincide con el código» con hora, duración y pasos. |

**Fuentes:** Barlow Condensed (títulos), IBM Plex Sans (texto) y JetBrains Mono (ids y diffs), todas con licencia OFL, servidas desde `static/fonts/` con su licencia al lado. Sin CDN.

## Fase 3: «Cómo funciona», en 3D

Vista nueva en `/como-funciona`, enlazada desde la cabecera del informe. Capturas en `docs/capturas/como-funciona/`: los seis pasos a 1280×800, los pasos 1 y 6 a 375 y 768 px, el paso 4 en modo claro y la versión 2D (`2d-*`), capturada con WebGL desactivado.

- **Texto:** los seis pasos del guion de `docs/demo-fase-1.md` están en el HTML, no dentro del lienzo. Sin JavaScript se leen todos seguidos.
- **Escena:** Three.js 0.187.0, copiado tal cual en `static/vendor/three-0.187.0/` con su licencia MIT. `como-funciona-3d.js` lo importa solo si hay WebGL. El informe no lo carga (lo comprueba `tests/test_explainer.py`).
- **Piezas:**
  - la cuenta de AWS, con el grupo de seguridad `web` y CloudTrail;
  - el agente;
  - el repositorio `sextant-infra`;
  - el PR;
  - la CI (plan y guardrails);
  - una persona.
- **Haces:** los de solo lectura van punteados hacia el agente, y los de las acciones de una persona o de la CI, continuos. Cada paso resalta sus piezas, atenúa las demás y encuadra la cámara sola en lo que interviene, sea cual sea el tamaño de la pantalla.
- **Navegación:** «Anterior» y «Siguiente», las flechas, Inicio, Fin y las teclas 1 a 6. Lleva una barra de progreso, y la región viva anuncia el paso. La URL `?paso=N` abre ese paso directamente, que es lo que se usa para grabar el vídeo.
- **Movimiento reducido:** con `prefers-reduced-motion`, la cámara salta sin animarse, los puntos de los haces se quedan quietos y no hay fundidos.
- **Sin WebGL:** se ve el esquema en SVG, con los mismos seis pasos y el aviso «Vista en 2D». `?modo=2d` la fuerza.
- **Colores:** salen de las variables CSS, así que la escena sigue el tema claro.
- **Limitaciones:**
  - En el esquema 2D, a 375 px, el texto del dibujo queda pequeño. El de los pasos se lee bien porque está en el HTML.
  - Los 60 fps no los he medido en un portátil normal. La escena tiene una docena de piezas y una sola sombra; en este equipo va fluida.

# Prompt: auditoría, rediseño de la interfaz y explicación en 3D de sextant

Copia todo lo que hay debajo de la línea en una sesión nueva de Claude Code abierta en la carpeta `sextant`.

---

Trabajas en **sextant**, mi proyecto de portfolio para una candidatura de AI & Platform Engineer. Es un agente en Python (Anthropic SDK, herramientas MCP de solo lectura, FastAPI + SSE) que:

- detecta drift de Terraform en AWS con un `plan -refresh-only`;
- averigua quién y cuándo con CloudTrail, y valora el riesgo;
- propone el arreglo como un PR en `sextant-infra`. Solo lo abre el backend, cuando una persona pulsa un botón. La CI comenta el plan, comprueba los guardrails y, al fusionar, ejecuta `apply`.

Lee primero `docs/superpowers/specs/2026-11-30-sextant-design.md` (la autoridad), `docs/demo-fase-1.md` y `video/capturas/`, si existe. La interfaz está en `src/sextant/web/static/` (`index.html`, `styles.css`, `app.js`) y el servidor en `src/sextant/web/app.py`. Arráncala con `python -m sextant.web` en http://127.0.0.1:8765. Responde siempre en español.

## Objetivo

Hay tres entregables, en este orden:

1. Una **auditoría** con mejoras concretas y priorizadas.
2. Un **rediseño de la interfaz** para que parezca una herramienta de operaciones hecha por una persona con criterio, no una plantilla generada por IA.
3. Un **apartado «Cómo funciona» con una escena 3D** que explique el recorrido completo de sextant.

## Reglas que no se negocian

Vienen del diseño. Si alguna mejora choca con ellas, gana la regla.

- El agente nunca ejecuta `apply`, no tiene permisos de escritura en AWS y nunca fusiona ni aprueba PRs.
- El PR lo abre el backend, nunca el modelo, y solo con ficheros de la lista blanca.
- El state y el plan pueden contener secretos: se ocultan antes de enviarlos al modelo.
- El id de la cuenta de AWS nunca aparece completo, ni en la interfaz ni en el repo. Solo «…» y las 4 últimas cifras.
- Nada se sube a GitHub ni se aplica en AWS sin mi OK explícito en ese momento. Avísame antes de cada `git commit` o `push`. No ejecutes `scripts/demo.py break` ni `restore` sin preguntarme.
- No toques mis credenciales, `.env` ni `~/.aws/config`.
- La página solo escucha en `127.0.0.1` y no tiene login: no lo cambies.
- Todos los textos de la interfaz, en español.

## Fase 1 — Auditoría (no cambies código todavía)

1. Ejecuta `pytest` y `ruff check` y apunta el punto de partida.
2. Haz capturas de la interfaz a 375, 768 y 1280 px de ancho en cuatro estados: sin escanear, escaneando, con drift (tarjeta de riesgo, propuesta y PR abierto) y «AWS coincide con el código». Para los estados con drift no rompas AWS: usa los fixtures de `tests/` o un modo de demostración con datos falsos (ver la fase 2).
3. Escribe `docs/auditoria-interfaz.md` con una tabla: problema, dónde (`fichero:línea`), impacto, arreglo propuesto, esfuerzo y prioridad (P0 a P2). Revisa como mínimo estos problemas que ya conozco:
   - Barra de desplazamiento horizontal a ~380 px de ancho. El diff de la propuesta tiene líneas largas.
   - «1 recursos distintos»: falta la concordancia de número en el paso «Comprobar drift».
   - El paso «Leer código» sale en rojo como error cuando GitHub da 404 por un fichero que aún no existe. Es un resultado normal y debería mostrarse neutro, como «El fichero aún no existe».
   - El «quién» de CloudTrail es un UUID de sesión de `aws login`. Muéstralo acortado y explica qué es, o enséñalo con el ARN del rol asumido si está en el evento.
   - Un grupo de seguridad que no existe se valora como «latente»: debería ser un error claro.
   - Un escaneo desde otra pestaña sustituye a la propuesta, y el botón de la primera responde «No encuentro esa propuesta». Avisa en la página cuando el escaneo que se está viendo ya no es el último.
   - El coste del escaneo no se muestra. Usa los `usage` de la API de Anthropic: tokens de entrada y salida y coste estimado con los precios del modelo configurado. Consulta la skill `claude-api` para los precios; no los recuerdes de memoria.
   - `.claude/launch.json` tiene una ruta absoluta con mi usuario de Windows.
   - Accesibilidad: contraste, foco visible, `aria-live` en los pasos que llegan por SSE, que se pueda usar solo con teclado y `prefers-reduced-motion`.
4. Para y enséñame la auditoría. No sigas sin mi OK.

## Fase 2 — Rediseño: que no parezca hecho por IA

Antes de diseñar, usa `superpowers:brainstorming` y la guía de diseño que tengas disponible. Proponme **dos direcciones visuales**, cada una con una captura o maqueta, y espera a que elija.

**Qué evitar**, porque es lo que delata una interfaz generada:
- degradados morados o azules, *glassmorphism*, sombras difusas por todas partes;
- todo con el mismo radio grande, tarjetas dentro de tarjetas;
- emojis o iconos de chispas o estrellas, y textos tipo «AI-powered», «✨ Insights» o «Smart»;
- Inter o la fuente del sistema sin criterio, y espacios iguales en todo;
- la paleta actual copiada de GitHub Primer (`#0969da`, `#cf222e`…): reconocible y genérica.

**Qué buscar:**
- **Una identidad propia.** Un sextante es un instrumento de navegación, así que una dirección posible es la carta náutica y el instrumento de precisión: tinta azul marino, papel cálido, retícula fina de carta, acentos de latón, numeración de pasos como marcas de un instrumento. Que sea sobrio, no un disfraz.
- **Jerarquía tipográfica clara:**
  - una fuente con carácter para los títulos, cargada en local (sin CDN en tiempo de ejecución);
  - una fuente legible para el texto;
  - monoespaciada para ids, ARNs, commits y diffs.
- **Densidad de herramienta de operaciones.** La información importante se lee de un vistazo: el veredicto y el recurso arriba, y las pruebas (CloudTrail, exposición, Git) como evidencias verificables con su herramienta de origen.
- **Un color de riesgo con significado** y que no dependa solo del color: texto e icono también.
- **Microcopia humana y precisa.** Frases cortas, sin adornos, que digan lo que pasa y qué hacer.
- **Diseño responsive real** a 375, 768 y 1280 px, sin desplazamiento horizontal. El diff se ajusta a la pantalla o se desplaza dentro de su propio recuadro.
- **Tokens en `:root`** para colores, tipografía y espacios, con modo oscuro si no cuesta mucho.

**Modo de demostración.** Añade `?demo=1`, o una variable de entorno, que reproduzca un escaneo grabado a partir de los fixtures, sin llamar a AWS, GitHub ni Anthropic. Sirve para diseñar, para los tests y para enseñar la interfaz sin coste. Debe quedar claro en pantalla que es una demostración.

**Restricciones técnicas:**
- Sin frameworks pesados: HTML, CSS y JS de módulos, como ahora.
- No cambies los contratos de la API ni de los eventos SSE sin decírmelo. Si cambian, actualiza los tests.

## Fase 3 — «Cómo funciona», en 3D

Crea una vista nueva en `/como-funciona`, enlazada desde la cabecera, que explique sextant a alguien que no lo conoce, por ejemplo a quien me entreviste. Lo que se cuenta en esa página es lo importante; el 3D está para ayudar a entenderlo.

- **Tecnología:** Three.js, con una versión fija y copiada en `static/vendor/` (sin CDN en tiempo de ejecución), con su licencia. Nada de motores pesados.
- **Escena**, con piezas sencillas y bien iluminadas, con el mismo lenguaje visual que el rediseño:
  - la **cuenta de AWS**, con el grupo de seguridad `web`;
  - el **repositorio de Terraform** (`sextant-infra`);
  - el **agente sextant** en medio, con haces de «solo lectura» hacia AWS, CloudTrail y Git;
  - **CloudTrail** como registro de eventos;
  - el **PR** y la **CI** (plan y guardrails);
  - una **persona**, que es quien pulsa y quien fusiona.
- **Seis pasos guiados**, los mismos del guion de `docs/demo-fase-1.md`, con «Anterior/Siguiente», teclado y una barra de progreso. Cada paso mueve la cámara, resalta las piezas que intervienen y muestra un texto corto:
  1. **Romper:** alguien abre el puerto 22 a mano y AWS deja de coincidir con el código.
  2. **Detectar:** el agente compara AWS con Terraform.
  3. **Investigar:** CloudTrail dice quién y cuándo; el agente comprueba a qué está conectado el grupo y revisa el historial de Git.
  4. **Proponer:** una persona pulsa y el backend abre el PR; la CI comenta el plan y los guardrails.
  5. **Fusionar:** una persona fusiona, la CI aplica y AWS vuelve a coincidir.
  6. **Las cuatro identidades:**
     - el agente, solo lectura;
     - la CI del plan, solo lectura;
     - la CI del apply, escrituras acotadas;
     - el administrador.
     
     Con un mensaje claro: el modelo nunca escribe ni fusiona.
- **Accesibilidad y rendimiento:**
  - con `prefers-reduced-motion`, sin animaciones de cámara;
  - sin WebGL, una versión 2D en SVG con los mismos seis pasos;
  - todo el texto también en el HTML, no solo dentro del canvas;
  - 60 fps en un portátil normal;
  - que la escena no se cargue en la página del informe.
- **Para el vídeo:** que cada paso se pueda capturar a 1280×800 desde una URL, como `/como-funciona?paso=3`.

## Cómo trabajar

- Ve por fases y **para a mi OK** al final de la fase 1 y al elegir la dirección visual.
- Usa TDD para la lógica (`superpowers:test-driven-development`): la concordancia de número, el formateo del «quién», el coste del escaneo, el modo de demostración y el aviso de escaneo antiguo.
- Haz commits pequeños con mensajes en inglés, pero **pregúntame antes de cada commit**.
- Al terminar cada fase:
  - `pytest` y `ruff check` en verde;
  - capturas del antes y el después a 375, 768 y 1280 px, en `docs/capturas/`, sin el id de la cuenta completo;
  - un resumen corto de lo que cambió y de lo que queda pendiente.
- Usa `superpowers:verification-before-completion` antes de dar nada por terminado. Si algo no lo has podido comprobar en el navegador, dilo.
- Si dudas entre dos opciones, recomiéndame una y explica en una frase por qué. No me des listas de opciones sin elegir.

## Cuándo está terminado

- La auditoría está escrita y cada punto aceptado está arreglado o aparcado con su motivo.
- La interfaz tiene identidad propia y no se desplaza en horizontal a 375 px.
- Los errores normales ya no salen en rojo y se ve el coste del escaneo.
- `/como-funciona` explica los seis pasos en 3D, con alternativa en 2D.
- La demo de `docs/demo-fase-1.md` sigue funcionando igual de principio a fin.
- Los tests y `ruff` están en verde.

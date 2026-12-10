# Demo de la fase 1: guion y registro de ensayos

## Guion

1. `python scripts/demo.py break ssh` y esperar a «Listo: CloudTrail ya muestra el cambio».
2. `python -m sextant.web`, abrir http://127.0.0.1:8765 y pulsar **Escanear ahora**.
3. Comprobar la tarjeta **RIESGO ALTO · Revertir** sobre `aws_security_group.web`: quién y cuándo (CloudTrail), exposición «latente» y la propuesta `guardrails/no-ssh-from-internet.yaml`.
4. Pulsar **Abrir Pull Request**. En GitHub, el comentario de la CI muestra el plan (quitar la regla) y «Protecciones: OK».
5. Fusionar el PR y ver en la web las etapas fusionado → aplicado → resuelto.
6. `python scripts/demo.py restore`, fusionar ese PR y volver a escanear: «AWS coincide con el código».

## Ensayo 1 — 2026-12-03

| Paso | Hora / tiempo | Resultado |
|---|---|---|
| Romper (`break ssh`) | 11:50:16 | Puerto 22 abierto a `0.0.0.0/0` en el grupo `web` |
| CloudTrail visible | 1,4 min | En la comprobación previa del 30-11 tardó 2,1 min; el diseño preveía 5–15 |
| Escaneo | ~30 s | 1 diferencia, RIESGO ALTO · Revertir, exposición latente, propuesta del guardrail |
| PR del arreglo | PR #4 | La CI: plan 0/1/0 (quita la regla) y «Protecciones: OK» |
| Fusión → resuelto | < 1 min | Etapas fusionado → aplicado (commit 4d4c608) → resuelto; el grupo queda con 0 reglas |
| Restaurar | PR #5 | Borra el guardrail; plan «No changes»; `apply` en verde |
| Escaneo final | ~30 s | «AWS coincide con el código» |

**Pasos que dio el agente (7):** comprobar drift → CloudTrail → a qué está conectado → historial de Git (×2) → registrar conclusión → proponer arreglo.

**Coste aproximado del escaneo:** no se midió en este ensayo. Desde el rediseño, la página calcula el coste de cada escaneo: uno real sin diferencias, el 10 de diciembre de 2026, costó 0,012 US$ (2 llamadas al modelo, 8.281 tokens). El de un escaneo con drift sigue sin medir con la cuenta real.

**Lo que salió mal o se puede mejorar:**
- El «quién» de CloudTrail es el id de la sesión de `aws login` (un UUID), no un nombre: así registra AWS los inicios de sesión de consola.
- Con el panel muy estrecho (~380 px) la página muestra una barra de desplazamiento horizontal.

**Problemas resueltos antes de este ensayo** (al preparar la cuenta real):
- Terraform no podía asumir `sextant-readonly` desde un perfil de `aws login`: se añadió un perfil puente con `credential_process` (ruta corta de `aws.exe`).
- La CI no podía asumir sus roles: el repo usa el `sub` OIDC inmutable de GitHub (con ids); se ajustó la confianza de los roles.

## Ensayo 2 — 2026-12-03

| Paso | Hora / tiempo | Resultado |
|---|---|---|
| Romper (`break ssh`) | 12:07:30 | Puerto 22 abierto a `0.0.0.0/0` en el grupo `web` |
| CloudTrail visible | 0,4 min | |
| Escaneo | ~30 s | El mismo veredicto que en el ensayo 1 (escaneado dos veces, ver abajo) |
| PR del arreglo | PR #6 | La CI: plan 0/1/0 (quita la regla) y «Protecciones: OK» |
| Fusión → resuelto | < 1 min | Etapas fusionado → aplicado (commit adaafdb) → resuelto |
| Restaurar | PR #7 | Borra el guardrail; plan «No changes»; `apply` en verde |
| Escaneo final | ~30 s | «AWS coincide con el código» |

**Pasos que dio el agente (8):** como en el ensayo 1, más un «Leer código» del fichero del guardrail que aún no existe (GitHub 404). No cambia el resultado: el agente sigue y propone el fichero nuevo.

**Lo que salió mal o se puede mejorar:**
- Se escaneó también desde un segundo navegador. Un escaneo nuevo sustituye al anterior, así que el botón **Abrir Pull Request** de la primera pestaña respondió «No encuentro esa propuesta». Es el comportamiento previsto, con un mensaje claro. En la demo, escanear y abrir el PR desde una sola pestaña.
- Las capturas del panel del navegador integrado salen a ~380 px: las del README se harán desde un navegador normal.

**Idea surgida:** autofusión por política fija y aviso a una persona en lo demás. Se anotó en la fase 2 del diseño.

## Ensayo 3 — 2026-12-03 (grabado)

| Paso | Hora / tiempo | Resultado |
|---|---|---|
| Romper (`break ssh`) | 12:33:49 | Puerto 22 abierto a `0.0.0.0/0` en el grupo `web` |
| CloudTrail visible | 2,4 min | Varía mucho entre ensayos: 1,4 / 0,4 / 2,4 min |
| Escaneo | ~15 s | El mismo veredicto, en 8 pasos (con el «Leer código» → 404 del ensayo 2) |
| PR del arreglo | PR #8 | La CI: plan 0/1/0 y «Protecciones: OK» |
| Fusión → resuelto | | Etapas fusionado → aplicado (commit eec2fea) → resuelto |
| Restaurar | PR #9 | Plan «No changes»; `apply` en verde |
| Escaneo final | ~10 s | «AWS coincide con el código», en un solo paso |

**Vídeo:** `video/sextant-ensayo-3.mp4` (100 s, 1280×800), con las capturas en `video/capturas/`. Está fuera de Git. Se grabó con un Edge sin ventana controlado por CDP desde Node, y se montó con ffmpeg. En las capturas se ven las 4 últimas cifras de la cuenta («…5539») y, en GitHub, la foto de perfil.

**Lo que salió mal o se puede mejorar:** nada nuevo en sextant. Al grabar, el scroll suave de GitHub y el contenedor con scroll de la página obligaron a ajustar el script de capturas.

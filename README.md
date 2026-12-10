# sextant

Un agente de IA que detecta cuándo alguien cambia a mano la infraestructura de AWS que gestiona Terraform (el *drift*), averigua quién lo hizo y cuándo, valora el riesgo y propone el arreglo como un Pull Request. **Siempre decide una persona:** el agente solo lee; el PR lo abre el backend cuando alguien pulsa un botón, y lo aplica la CI cuando alguien lo fusiona.

> Estado: **fase 1 terminada** (el caso del SSH abierto, de principio a fin, ensayado tres veces contra una cuenta real). Las fases 2 y 3 están pendientes: ver [Estado del proyecto](#estado-del-proyecto).

## Índice

- [¿Qué problema resuelve?](#qué-problema-resuelve)
- [La demo en imágenes](#la-demo-en-imágenes)
- [Resultados de los ensayos](#resultados-de-los-ensayos)
- [¿Cómo funciona?](#cómo-funciona)
- [Las herramientas](#las-herramientas)
- [Seguridad: lo que puede hacer y lo que no](#seguridad-lo-que-puede-hacer-y-lo-que-no)
- [Guía rápida](#guía-rápida)
- [Tests](#tests)
- [Problemas frecuentes](#problemas-frecuentes)
- [Qué hay en cada carpeta](#qué-hay-en-cada-carpeta)
- [Estado del proyecto](#estado-del-proyecto)
- [Documentación](#documentación)

## ¿Qué problema resuelve?

Terraform describe cómo debería estar la infraestructura. Pero cualquiera con acceso a la consola o a la CLI puede cambiarla a mano: abrir un puerto «un momento» para depurar, activar una opción en una urgencia... Desde ese momento AWS y el código ya no coinciden, y el siguiente `apply` deshará el cambio sin que nadie sepa si era un error o un arreglo necesario.

Detectar la diferencia es fácil (`terraform plan -refresh-only`). Lo difícil es **entenderla**: quién la hizo, cuándo, si es grave, si el código la explica y qué conviene hacer. Eso es lo que hace sextant, y lo hace con pruebas que se pueden comprobar.

## La demo en imágenes

> Las capturas 2 y 4 son del [modo demo](#probarlo-sin-cuenta-modo-demo), que reproduce un escaneo grabado con datos de ejemplo (cuenta `…9012`); el recorrido real se grabó en el tercer ensayo. La 3 (la CI en GitHub) y la 5 (un escaneo real) son de la cuenta de verdad.

**1. Alguien abre el SSH a todo Internet** con la CLI, fuera de Terraform (`python scripts/demo.py break ssh`).

**2. El agente investiga.** Compara AWS con el código, busca el cambio en CloudTrail, mira a qué está conectado el grupo de seguridad y revisa el historial de Git. Cada conclusión cita la herramienta y el dato que la sostienen.

![Tarjeta de riesgo alto con sus pruebas y la propuesta de arreglo](docs/img/tarjeta-riesgo.png)

**3. Una persona pulsa «Abrir Pull Request».** El backend abre el PR; la CI comenta el plan de Terraform y comprueba las protecciones.

![Comentario de la CI en el PR: el plan quita la regla y las protecciones pasan](docs/img/ci-plan.png)

**4. Una persona fusiona.** La CI aplica y la página sigue el PR hasta comprobar que AWS vuelve a coincidir con el código.

![Etapas del PR: fusionado, aplicado y resuelto](docs/img/resuelto.png)

**5. Un nuevo escaneo lo confirma.**

![Escaneo final sin diferencias](docs/img/sin-drift.png)

**Y para explicarlo:** la página «Cómo funciona» (`/como-funciona`) cuenta los seis pasos con una escena 3D, y tiene una versión en 2D para navegadores sin WebGL.

![Paso 1 de «Cómo funciona»: alguien abre el puerto 22 a mano](docs/img/como-funciona.png)

## Resultados de los ensayos

Tres ensayos completos el 3 de diciembre de 2026 contra una cuenta real (`eu-north-1`). El registro detallado está en [docs/demo-fase-1.md](docs/demo-fase-1.md).

| | Ensayo 1 | Ensayo 2 | Ensayo 3 |
|---|---|---|---|
| Romper → visible en CloudTrail | 1,4 min | 0,4 min | 2,4 min |
| Escaneo | ~30 s | ~30 s | ~15 s |
| Pasos del agente | 7 | 8 | 8 |
| Veredicto | RIESGO ALTO · Revertir | igual | igual |
| Fusión → resuelto | < 1 min | < 1 min | resuelto (sin cronometrar) |
| Escaneo final | AWS coincide | AWS coincide | AWS coincide |

**Coste:** la página calcula el de cada escaneo con los tokens de cada respuesta del modelo. Un escaneo real sin diferencias (10 de diciembre de 2026, `claude-sonnet-5-5`) costó **0,012 US$**: 2 llamadas al modelo, 8.281 tokens y 17,7 s. El de un escaneo con drift (unos 8 pasos) aún no está medido con la cuenta real.

## ¿Cómo funciona?

```mermaid
flowchart LR
    tu(["Persona, en el navegador"])
    web["Backend web<br/>FastAPI + bucle del agente"]
    claude["API de Claude"]
    mcp["Servidor MCP<br/>herramientas de solo lectura"]
    tf["terraform plan<br/>-refresh-only"]
    aws["AWS<br/>(rol de solo lectura)"]
    ct["CloudTrail<br/>historial de eventos"]
    gh["GitHub<br/>sextant-infra"]
    ci["GitHub Actions<br/>(OIDC, rol de apply)"]

    tu -- "Escanear ahora" --> web
    web <--> claude
    web --> mcp
    mcp --> tf --> aws
    mcp --> ct
    mcp -- "lee código y commits" --> gh
    tu -- "Abrir Pull Request" --> web
    web -- "rama + PR" --> gh
    tu -- "revisa y fusiona" --> gh
    gh --> ci -- "apply" --> aws
```

**Un escaneo:**

1. El backend lanza el bucle del agente con una tarea fija: comprobar el drift, investigar cada diferencia y registrar una conclusión por cada una.
2. El agente llama a las herramientas del servidor MCP. Cada paso aparece en directo en la página (SSE).
3. Por cada diferencia registra una **conclusión estructurada**: recurso, qué cambió, riesgo, decisión, explicación y pruebas. El backend la valida antes de pintarla:
   - **las pruebas tienen que ser reales:** cada id de evento, usuario o commit citado tiene que haber salido en algún resultado de herramienta de ese escaneo;
   - **las reglas deterministas mandan en lo grave:** por ejemplo, «puerto 22 o 3389 abierto a `0.0.0.0/0` o `::/0`» es riesgo alto como mínimo. El modelo puede subir el riesgo, nunca bajarlo.
4. Si propone un arreglo, la herramienta devuelve el diff **sin escribir nada**. Solo se aceptan rutas de una lista blanca (`envs/demo/` y `guardrails/`).
5. Un límite de pasos acota el coste.

**Después del clic:** el backend abre el PR en una rama nueva. La CI de `sextant-infra` comenta el plan completo y evalúa los *guardrails* (reglas YAML contra el JSON del plan). Al fusionar, la CI ejecuta `apply` y la página sigue el PR: fusionado → aplicado → resuelto.

## Las herramientas

| Herramienta | En la página | Qué hace |
|---|---|---|
| `check_drift` | Comprobar drift | `terraform plan -refresh-only -lock=false` con el rol de solo lectura. Devuelve los atributos que cambiaron, **con los valores sensibles ocultos** |
| `get_resource_events` | Buscar en CloudTrail | `LookupEvents` por recurso y ventana de tiempo: quién, cuándo, qué API, desde dónde y el id del evento |
| `get_security_group_usage` | Ver a qué está conectado | Las interfaces de red que usan el grupo. Sin ninguna, la exposición es **latente**; con alguna con IP pública, **inmediata** |
| `read_terraform_file` | Leer código | Un fichero de `sextant-infra` |
| `list_recent_commits` | Revisar historial de Git | Los últimos commits de una ruta, para descartar que el cambio viniera del código |
| `record_finding` | Registrar conclusión | Guarda la conclusión estructurada. No escribe en AWS ni en Git |
| `propose_fix` | Proponer arreglo | Comprueba el fichero propuesto y devuelve el diff. No escribe nada |
| `get_pull_request` | Consultar Pull Request | El estado de un PR y de su CI |
| `open_pull_request` | Abrir Pull Request | **La única que escribe.** Nunca se le ofrece al modelo: la ejecuta el backend al pulsar el botón |

El servidor MCP también se puede usar desde otro cliente MCP, como Claude Code: `python -m sextant.mcp_server`.

## Seguridad: lo que puede hacer y lo que no

Todo lo de IAM está como código en `sextant-infra/bootstrap/`.

| Identidad | Quién la usa | Puede |
|---|---|---|
| `sextant-readonly` (rol) | El agente, desde el portátil | Leer EC2 y S3, `cloudtrail:LookupEvents` y leer el state. **Nada de escritura**, ni siquiera el bloqueo del state (por eso `-lock=false`) |
| `sextant-ci-plan` (rol, OIDC) | La CI en los PRs | Lo mismo que el anterior, solo desde ese repositorio y desde PRs |
| `sextant-ci-apply` (rol, OIDC) | La CI al hacer push a `main` | Escribir **solo** en los recursos del entorno de demo y en el state, solo desde `main` |
| Administrador | La persona, para el bootstrap y los scripts de la demo | Todo. El agente no la usa nunca |

**Lo que el agente no puede hacer:**
- ejecutar `apply` ni escribir en AWS;
- abrir, aprobar ni fusionar PRs: el PR lo abre el backend con la propuesta guardada, y solo tras el clic de una persona;
- tocar ficheros fuera de la lista blanca;
- ver valores sensibles del plan, ni el state completo.

**Otras medidas:**
- Los roles de CI solo confían en el `sub` **inmutable** que GitHub firma para el repositorio (`repo:<owner>@<owner_id>/<repo>@<repo_id>:…`). Si el repo se borrara y otro se creara con el mismo nombre, tendría otro id y ningún acceso.
- `main` de `sextant-infra` está protegida por un *ruleset*: todo entra por PR, así que nada llega a AWS sin pasar por el plan y las protecciones.
- La CI no guarda claves de AWS: usa OIDC. Los secretos locales viven solo en `.env`, que Git ignora.
- El id de la cuenta no se publica: la página solo enseña sus 4 últimas cifras y la CI lo enmascara en los comentarios.

**Limitaciones conocidas (fase 1):**
- El token de GitHub del backend actúa como su dueño. En producción sería una GitHub App.
- El ruleset no exige revisión, porque una sola persona no puede aprobarse a sí misma.
- El «quién» de CloudTrail, si el cambio se hizo con una sesión de `aws login`, es el rol y el id de esa sesión (`AccountFullAccessRole · sesión 04581448…74ff`), no el nombre de una persona.
- Un escaneo nuevo sustituye al anterior: el botón de una pestaña antigua deja de servir.

## Guía rápida

**Necesitas:** Python 3.13, Terraform 1.17, AWS CLI v2, Git, una cuenta de AWS propia, una clave de la API de Claude y un token de GitHub *fine-grained* solo sobre tu copia de `sextant-infra` (*Contents* y *Pull requests* de escritura).

### 1. La infraestructura

En tu copia de [`sextant-infra`](https://github.com/JavierMolero12/sextant-infra), con un perfil de administrador:

```powershell
terraform -chdir=bootstrap init
terraform -chdir=bootstrap apply -var 'github_sub_prefix=repo:<owner>@<owner_id>/<repo>@<repo_id>'
terraform -chdir=envs/demo init -backend-config="bucket=<state_bucket>"
```

`state_bucket` sale en las salidas del bootstrap. Los ids de dueño y repo los da `gh api repos/<owner>/<repo> --jq '.owner.id, .id'`. Después, crea en el repo las variables `TF_STATE_BUCKET`, `AWS_PLAN_ROLE_ARN` y `AWS_APPLY_ROLE_ARN`, y un ruleset que exija PR en `main`.

### 2. Los perfiles de AWS

En `~/.aws/config`. Si inicias sesión con `aws login`, Terraform no puede encadenar un rol desde ese perfil, así que hace falta un perfil puente con `credential_process`:

```ini
[profile sextant-admin]
# el que crea `aws login --profile sextant-admin`
region = eu-north-1

[profile sextant-admin-process]
credential_process = C:\PROGRA~1\Amazon\AWSCLIV2\aws.exe configure export-credentials --profile sextant-admin --format process
region = eu-north-1

[profile sextant-readonly]
role_arn = arn:aws:iam::<account_id>:role/sextant-readonly
source_profile = sextant-admin-process
region = eu-north-1
```

En Windows, usa la **ruta corta** de `aws.exe` (`C:\PROGRA~1\...`): una ruta entre comillas falla en el SDK de Go de Terraform, y `aws` a secas falla si no está en el `PATH` del proceso. Para sacar la ruta corta: `cmd /c for %I in ("C:\Program Files\Amazon\AWSCLIV2\aws.exe") do @echo %~sI`.

### 3. sextant

```powershell
git clone https://github.com/JavierMolero12/sextant.git
cd sextant
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]"
Copy-Item .env.example .env
```

Rellena `.env`: `ANTHROPIC_API_KEY`, `GITHUB_TOKEN`, `INFRA_REPO`, `INFRA_DIR` (tu copia local de `sextant-infra`, en la rama `main`) y `TF_STATE_BUCKET`. El resto tiene valores por defecto.

### 4. La demo

```powershell
aws login --profile sextant-admin
.venv\Scripts\python scripts/demo.py break ssh
.venv\Scripts\python -m sextant.web
```

1. Espera a «Listo: CloudTrail ya muestra el cambio».
2. Abre http://127.0.0.1:8765 y pulsa **Escanear ahora**.
3. Pulsa **Abrir Pull Request**, revisa el comentario de la CI en GitHub y fusiona.
4. Mira las etapas fusionado → aplicado → resuelto.
5. Para dejarlo como estaba: `.venv\Scripts\python scripts/demo.py restore`, fusiona ese PR y vuelve a escanear.

El guion completo está en [docs/demo-fase-1.md](docs/demo-fase-1.md).

### Probarlo sin cuenta (modo demo)

Reproduce un escaneo grabado con el bucle del agente real, sin llamar a AWS, GitHub ni la API de Claude, y sin `.env`. El PR y su seguimiento son simulados, y la página lo avisa con una franja «Demo».

```powershell
$env:SEXTANT_DEMO = "1"
.venv\Scripts\python -m sextant.web
```

Con el servidor normal, `http://127.0.0.1:8765/?demo=1` hace lo mismo solo en esa página.

## Tests

```powershell
.venv\Scripts\python -m pytest -q
.venv\Scripts\ruff check .
```

Ningún test necesita AWS, GitHub ni la API de Claude:
- **AWS:** respuestas simuladas con el `Stubber` de botocore;
- **Terraform:** un ejecutor falso con el JSON de un plan real (`tests/fixtures/plan_ssh_drift.json`, anonimizado);
- **GitHub:** un doble en memoria;
- **el modelo:** un doble con guion.

## Problemas frecuentes

- **El escaneo no encuentra quién hizo el cambio.** CloudTrail tarda en mostrar los eventos: en los ensayos, entre 0,4 y 2,4 minutos, aunque el diseño contaba con hasta 15. `demo.py break` espera hasta verlo. Si lanzas el cambio a mano, espera un poco antes de escanear.
- **«No puedo usar el perfil de AWS «sextant-readonly»»** o Terraform falla con *failed to load assume role*. Falta el perfil puente de la guía rápida, o caducó la sesión de `aws login`: vuelve a iniciarla.
- **«No encuentro el programa «terraform»».** Instálalo o añade su carpeta al `PATH`, y abre una terminal nueva.
- **«INFRA_DIR está en la rama …».** sextant compara con `INFRA_BRANCH` (`main`): cambia de rama en esa carpeta.
- **«No encuentro esa propuesta. Puede que hayas hecho un escaneo nuevo.»** Se escaneó desde otra pestaña o navegador, y eso sustituye la propuesta. Escanea y abre el PR desde la misma pestaña.
- **«Ya hay un escaneo en marcha».** Solo se permite un escaneo a la vez: espera a que termine.
- **La CI falla con `AssumeRoleWithWebIdentity` denegado.** La confianza del rol no coincide con el `sub` que firma GitHub. Revisa `github_sub_prefix` del bootstrap: debe llevar los ids del dueño y del repo.

## Qué hay en cada carpeta

| Ruta | Qué contiene |
|---|---|
| `src/sextant/agent.py` | El bucle del agente, escrito a mano |
| `src/sextant/toolbox.py` | El lado del agente en MCP: qué herramientas se ofrecen al modelo |
| `src/sextant/tools/` | Las herramientas: CloudTrail, red e infraestructura |
| `src/sextant/terraform.py`, `github.py`, `aws.py` | Terraform, la API de GitHub y los clientes de AWS |
| `src/sextant/mcp_server.py` | El servidor MCP que las expone |
| `src/sextant/findings.py` | Las conclusiones y la comprobación de que sus pruebas son reales |
| `src/sextant/rules.py` | Las reglas deterministas de riesgo |
| `src/sextant/followup.py` | El seguimiento del PR hasta «resuelto» |
| `src/sextant/costs.py`, `display.py` | El coste de cada escaneo y cómo se enseñan cuentas, identidades y plurales |
| `src/sextant/demo/` | El modo demo: el escaneo grabado y sus dobles |
| `src/sextant/web/` | El backend FastAPI, el informe y «Cómo funciona» (Three.js copiado en `static/vendor/`) |
| `scripts/demo.py` | Romper y restaurar el caso de la demo |
| `tests/` | Los tests y sus dobles |
| `docs/` | El diseño, el plan, el guion de la demo y las capturas |

## Estado del proyecto

- **Fase 1 — hecha.** El caso 1 (SSH abierto a Internet) de principio a fin: bootstrap con OIDC, entorno de demo, CI con plan, guardrails y `apply`, las herramientas, la página, el PR y su seguimiento. Tres ensayos completos.
- **Fase 2 — pendiente.** Dos casos más (un versionado activado en una urgencia, que es legítimo, y una etiqueta cambiada), la detección de interacciones entre arreglos (`apply` es todo o nada), la herramienta `search_incidents` y una bancada de evaluación en vivo y grabada para comparar modelos y prompts. Como idea: autofusión solo por una política fija, nunca por el modelo.
- **Fase 3 — pendiente.** Pulido para la candidatura: resultados de la bancada en este README y el informe nocturno en una Issue.

## Documentación

- [Diseño](docs/superpowers/specs/2026-11-30-sextant-design.md): el porqué de cada decisión.
- [Plan de la fase 1](docs/superpowers/plans/2026-11-30-sextant-fase-1.md).
- [Guion y registro de la demo](docs/demo-fase-1.md).
- [Auditoría y rediseño de la interfaz](docs/auditoria-interfaz.md).
- [sextant-infra](https://github.com/JavierMolero12/sextant-infra): la infraestructura de demo y su CI.

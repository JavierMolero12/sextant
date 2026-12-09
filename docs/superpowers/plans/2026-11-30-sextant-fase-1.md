# sextant · Fases 0 y 1: plan de implementación

> **Para quien lo ejecute:** SUB-SKILL OBLIGATORIA: superpowers:executing-plans, **en la sesión con Javier**. El diseño prohíbe delegar piezas en subagentes que construyan sin él. Los pasos usan casillas (`- [ ]`) para seguir el avance.

**Objetivo:** que el caso 1 (SSH abierto a Internet en el grupo de seguridad `web`) funcione de principio a fin:
1. Javier lo rompe con un script.
2. sextant lo detecta, lo investiga y lo pinta como tarjeta con pruebas.
3. Javier pulsa el botón y se abre un PR en `sextant-infra` que añade una protección.
4. Javier lo fusiona y la CI aplica.
5. sextant confirma que el drift ha desaparecido.

**Arquitectura:** dos repositorios.
- **`sextant-infra`** (Terraform): el *bootstrap* (state, roles y OIDC), el entorno de demo y una CI de GitHub Actions. En cada PR, la CI hace `plan`, comprueba las protecciones y comenta el resultado; en `main`, hace `apply`.
- **`sextant`** (Python): un servidor MCP con herramientas de solo lectura sobre Terraform, CloudTrail, EC2 y GitHub; un bucle de agente escrito a mano que hace un **escaneo** y registra **conclusiones**; y una web FastAPI con el informe en vivo por SSE.

El PR lo abre el backend al pulsar el botón, nunca el modelo, igual que en oncall-agent.

**Stack:** Terraform (provider `hashicorp/aws`) · GitHub Actions con OIDC · Python 3.13 · `anthropic` · `mcp` · `boto3` · `httpx` · `fastapi` + `uvicorn` · `python-dotenv` · `pyyaml` · pytest + pytest-asyncio · ruff.

**Diseño:** `docs/superpowers/specs/2026-11-30-sextant-design.md`, aprobado por Javier el 2026-11-30. Maqueta de la página: opción A de `.superpowers/brainstorm/*/content/pantalla-principal.html`.

**Código de referencia:** `C:\Users\javi\Desktop\JaviCode\oncall-agent`. Cuando una tarea dice **"traer de oncall-agent"**, se copia el fichero indicado, se **repasa con Javier línea a línea** y se adapta. No se importa entre proyectos.

## Restricciones globales

- **Plataforma:** Windows 10 y PowerShell. Los comandos de Python usan `.venv\Scripts\python`, sin activar el entorno.
- **Idiomas:** página, respuestas del agente y README en **español**. Código y comentarios en **inglés**.
- **Modelo:** por defecto `claude-sonnet-5-5`, configurable con `SEXTANT_MODEL`. Límite de pasos por escaneo: `SEXTANT_MAX_STEPS`, por defecto `20`.
- **AWS:** región por defecto `eu-north-1` (en la tarea 0 sustituyó a `eu-south-2`: la cuenta del plan gratuito tiene la consola fijada en `eu-north-1`), configurable con `SEXTANT_AWS_REGION`. Si en la tarea 0 algún servicio no está en el plan gratuito de esa región, se usa `eu-west-1` en todo el plan.
- **Repositorios:** `JavierMolero12/sextant` y `JavierMolero12/sextant-infra`, rama `main`.
- **Lista blanca:** las únicas rutas de `sextant-infra` en las que se pueden proponer cambios son `envs/demo/` y `guardrails/`.
- **Seguridad del agente:**
  - nunca ejecuta `apply` ni tiene permisos de escritura en AWS;
  - usa el perfil `sextant-readonly` y `terraform plan -refresh-only -lock=false`;
  - ninguna herramienta fusiona, aprueba ni hace push a `main`;
  - la única escritura es `open_pull_request`, sobre una rama nueva.
- **El modelo nunca recibe herramientas de escritura:** se filtran por `readOnlyHint`, como en oncall-agent.
- **Valores sensibles:** todo valor que el JSON del plan marque como sensible se sustituye por `"(oculto)"` antes de salir de `check_drift`.
- **Credenciales:**
  - los secretos de sextant van solo en `.env` (en `.gitignore`), y se sube `.env.example`;
  - las credenciales de AWS de Javier van en `~\.aws\` y nunca entran en ningún repositorio;
  - **Claude nunca maneja credenciales.**
- **Dependencias:** en sus versiones actuales, sin topes superiores.
- **Modo mixto:**
  - cada tarea termina con la **explicación de Javier**;
  - **la tarea 8 la escribe Javier**, y Claude la revisa;
  - commit local al final de cada tarea;
  - **nada se sube a GitHub y nada se aplica en AWS sin el OK explícito de Javier** en ese momento.

## Foco de revisión

1. **Credenciales de AWS ausentes o caducadas.** El perfil `sextant-readonly` no puede asumir el rol. Lo esperado: `check_drift` devuelve un error en español que nombra el perfil, el escaneo termina con ese mensaje en la página, y nada se rompe. Test: tarea 6, `test_auth_failure_is_spanish_and_names_profile`.
2. **CloudTrail aún no muestra el evento.** Lo esperado:
   - la herramienta dice "sin eventos todavía (CloudTrail tarda unos 5 minutos)";
   - si el modelo cita un evento que ninguna herramienta devolvió, la tarjeta sale marcada como "pruebas no verificadas".

   Tests: tarea 7, `test_no_events_mentions_delay`; tarea 10, `test_unseen_reference_is_unverified`.
3. **Un recurso borrado a mano** (`actions: ["delete"]` en `resource_drift`, con `after = null`). Lo esperado: se informa como "borrado fuera de Terraform", sin excepción. Test: tarea 6, `test_deleted_resource_is_reported`.
4. **El modelo propone tocar fuera de la lista blanca** (`envs/prod/…`, `bootstrap/…`, `../`, rutas absolutas o de Windows). Lo esperado: se rechaza con un mensaje en español. Test: tarea 9, `test_ensure_writable_refuses` (parametrizado).
5. **El fichero cambió en `main` desde la propuesta, o se pulsa dos veces el botón.** Lo esperado: un solo PR; si cambió, se rechaza y se pide volver a escanear. Tests: tarea 9, `test_open_pr_refuses_if_file_changed` y `test_open_pr_refuses_if_new_file_now_exists`; tarea 14, `test_double_click_opens_one_pr`.

---

## Fase 0: preparación (la hace Javier; Claude guía y no toca credenciales)

### Tarea 0: cuenta de AWS, herramientas y repositorios

**Resultado:**
- una cuenta de AWS protegida, con alarma de gasto;
- Terraform y la CLI de AWS instalados;
- los dos repositorios creados en local;
- las claves de Claude y de GitHub en un sitio seguro.

- [ ] **Paso 1: cuenta de AWS.** Crearla y activar MFA en el usuario raíz. Crear una identidad de administrador para el día a día (usuario de IAM con MFA o IAM Identity Center) y configurar en `~\.aws\` el perfil **`sextant-admin`**. No se usa nunca el usuario raíz para trabajar.
- [ ] **Paso 2: alarma de presupuesto.** En *Billing → Budgets*, crear un presupuesto de coste de **1 USD** al mes, con aviso por email al 80 % y al 100 %. Se crea a mano el primer día para tener protección desde ya; por eso el bootstrap de la tarea 2 no lo incluye (decisión del plan).
- [ ] **Paso 3: plan gratuito.** Comprobar que S3, EC2 (grupos de seguridad), IAM, STS y CloudTrail (historial de eventos) están disponibles en `eu-north-1`. Si alguno falla, apuntar `eu-west-1` como región del proyecto. Apuntar la fecha en que acaba el plan gratuito, para el README.
- [ ] **Paso 4: instalar las herramientas.**
  ```powershell
  winget install Hashicorp.Terraform
  winget install Amazon.AWSCLI
  ```
  Verificar: `terraform version` y `aws --version` responden, y `aws sts get-caller-identity --profile sextant-admin` devuelve la cuenta.
- [ ] **Paso 5: repositorios.**
  - `sextant` es un repositorio propio dentro de su carpeta actual, igual que oncall-agent dentro de JaviCode: `git init` en `C:\Users\javi\Desktop\JaviCode\sextant`. Si Javier prefiere moverlo fuera de JaviCode, se hace ahora, antes del primer commit.
  - Crear `C:\Users\javi\Desktop\JaviCode\sextant-infra` con `git init`.
  - En GitHub: crear `JavierMolero12/sextant-infra`, público y vacío. `sextant` se publica en la tarea 17.
- [ ] **Paso 6: claves.**
  - **Clave de Claude:** la de oncall-agent sirve, o una nueva.
  - **Token *fine-grained* de GitHub**, solo para `sextant-infra`, con *Contents* y *Pull requests* en lectura y escritura, e *Issues* y *Actions* en lectura. *Actions* hace falta para seguir la CI tras el merge. Caducidad corta.
  - Se guardan solo en el `.env` de la tarea 1.
- [ ] **Paso 7: explicación de Javier.** Por qué la raíz solo se usa para la cuenta, para qué sirve cada perfil y qué permite el token.

---

## Fase 1: el caso 1 de principio a fin

### Tarea 1: esqueleto de sextant y configuración

**Ficheros:**
- Crear: `pyproject.toml`, `.gitignore`, `.env.example`, `src/sextant/__init__.py`, `src/sextant/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Produce:
  - `Settings` (frozen dataclass) con estos campos y valores por defecto:
    - `anthropic_api_key: str | None`, `github_token: str | None`
    - `model: str = "claude-sonnet-5-5"`, `max_steps: int = 20`
    - `infra_repo: str = "JavierMolero12/sextant-infra"`, `infra_branch: str = "main"`
    - `infra_dir: Path | None = None` (la copia local de `sextant-infra`, donde se ejecuta Terraform)
    - `aws_profile: str = "sextant-readonly"`, `admin_profile: str = "sextant-admin"`, `aws_region: str = "eu-north-1"`
    - `lookback_hours: int = 24`
  - `load_settings(env: Mapping[str, str] | None = None) -> Settings`. Lee: `ANTHROPIC_API_KEY`, `GITHUB_TOKEN`, `SEXTANT_MODEL`, `SEXTANT_MAX_STEPS`, `INFRA_REPO`, `INFRA_BRANCH`, `INFRA_DIR`, `SEXTANT_AWS_PROFILE`, `SEXTANT_ADMIN_PROFILE`, `SEXTANT_AWS_REGION`, `SEXTANT_LOOKBACK_HOURS`.
  - Constantes: `WRITABLE_PREFIXES = ("envs/demo/", "guardrails/")` y `DEMO_DIR = "envs/demo"`.

- [ ] **Paso 1: traer de oncall-agent** `pyproject.toml` y `config.py`, y repasarlos con Javier.
  - Dependencias: `anthropic`, `mcp`, `boto3`, `httpx`, `fastapi`, `uvicorn`, `python-dotenv`, `pyyaml`.
  - Dependencias de desarrollo: `pytest`, `pytest-asyncio`, `ruff`.
  - Mismo bloque de pytest y ruff que oncall-agent. Paquete de datos: `"sextant.web" = ["static/*"]`.
  - El `.gitignore` incluye `.env`, `.venv/`, `.superpowers/`, `__pycache__/`, `.pytest_cache/` y `.ruff_cache/`.
- [ ] **Paso 2: escribir los tests.**
  - `test_defaults`: `load_settings({})` da `model == "claude-sonnet-5-5"`, `max_steps == 20`, `aws_profile == "sextant-readonly"`, `aws_region == "eu-north-1"` e `infra_dir is None`.
  - `test_overrides`: con `INFRA_DIR="C:/x"` y `SEXTANT_MAX_STEPS="5"`, se obtiene `infra_dir == Path("C:/x")` y `max_steps == 5`.
  - `test_blank_secret_is_missing`: `ANTHROPIC_API_KEY="  "` da `None`.
- [ ] **Paso 3: comprobar que fallan.** `.venv\Scripts\python -m pytest tests/test_config.py -v` → FAIL (no existe `sextant.config`).
- [ ] **Paso 4: implementar** `config.py`, adaptando el de oncall-agent.
- [ ] **Paso 5: comprobar que pasan.** Crear el entorno (`py -3.13 -m venv .venv`; `.venv\Scripts\python -m pip install -e ".[dev]"`), pasar pytest (3 passed) y `ruff check .` limpio.
- [ ] **Paso 6: `.env.example`** con todas las variables anteriores, sin valores secretos y con un comentario por línea en inglés.
- [ ] **Paso 7: commit.** `git commit -m "chore: project skeleton and settings"`
- [ ] **Paso 8: explicación de Javier.** Qué cambia respecto a la configuración de oncall-agent y por qué `infra_dir` es una carpeta local.

### Tarea 2: bootstrap de `sextant-infra` (state, roles y OIDC)

**Ficheros (en `sextant-infra`):**
- Crear: `bootstrap/main.tf`, `bootstrap/variables.tf`, `bootstrap/outputs.tf`, `.gitignore`, `README.md` (un párrafo por carpeta)

**Interfaces:**
- Produce (salidas de Terraform): `state_bucket`, `readonly_role_arn`, `ci_plan_role_arn` y `ci_apply_role_arn`. Las tareas 3 y 5 las usan.

**Lo que se define:**
- **Bucket del state:** `sextant-tfstate-<account_id>`, con versionado `Enabled`, cifrado SSE-S3 y bloqueo de acceso público.
- **Proveedor OIDC** `token.actions.githubusercontent.com`, con audiencia `sts.amazonaws.com`.
- **Rol `sextant-readonly`:** lo asume el perfil `sextant-admin` (*trust* a la cuenta y a esa identidad). Permisos:
  - `ec2:Describe*`;
  - en el bucket de demo `sextant-demo-datos-<account_id>`: `s3:ListBucket`, `s3:GetBucket*`, `s3:GetEncryptionConfiguration`, `s3:GetLifecycleConfiguration`, `s3:GetReplicationConfiguration` y `s3:GetAccelerateConfiguration`;
  - en el state: `s3:ListBucket` sobre el bucket y `s3:GetObject` sobre la clave `demo/terraform.tfstate`;
  - `cloudtrail:LookupEvents`.

  **Sin ninguna acción de escritura.**
- **Rol `sextant-ci-plan`:** la misma política. Su *trust* es OIDC con `sub = "repo:JavierMolero12/sextant-infra:pull_request"`.
- **Rol `sextant-ci-apply`:** la política de lectura más:
  - `ec2:CreateSecurityGroup`, `ec2:DeleteSecurityGroup`, `ec2:AuthorizeSecurityGroupIngress`, `ec2:RevokeSecurityGroupIngress`, `ec2:AuthorizeSecurityGroupEgress`, `ec2:RevokeSecurityGroupEgress`, `ec2:CreateTags` y `ec2:DeleteTags`, en la cuenta y la región;
  - `s3:CreateBucket`, `s3:DeleteBucket`, `s3:PutBucket*` y `s3:DeleteBucket*` sobre el bucket de demo;
  - `s3:PutObject` y `s3:DeleteObject` sobre `demo/terraform.tfstate` y `demo/terraform.tfstate.tflock`.

  Su *trust* es OIDC con `sub = "repo:JavierMolero12/sextant-infra:ref:refs/heads/main"`. Los jobs de la CI **no** usan `environment:`, porque eso cambiaría el `sub`.
- **State del bootstrap:** local (`bootstrap/terraform.tfstate`), ignorado por Git y guardado solo en el portátil de Javier.

- [ ] **Paso 1: escribir** los tres `.tf` y explicarlos bloque a bloque: qué es una política de confianza, qué es el `sub` de OIDC y por qué el rol de solo lectura no puede ni bloquear el state.
- [ ] **Paso 2: comprobar la sintaxis.** `terraform -chdir=bootstrap init` y `terraform -chdir=bootstrap validate` → `Success!`.
- [ ] **Paso 3: Javier revisa el `plan` y aplica.** Con su OK, `terraform -chdir=bootstrap apply` con `AWS_PROFILE=sextant-admin`. Apuntar las salidas.
- [ ] **Paso 4: perfil local.** Javier añade en `~\.aws\config` el perfil `[profile sextant-readonly]` con `role_arn = <readonly_role_arn>`, `source_profile = sextant-admin` y `region = eu-north-1`.
- [ ] **Paso 5: test positivo.** `aws sts get-caller-identity --profile sextant-readonly` → ARN `assumed-role/sextant-readonly/…`.
- [ ] **Paso 6: test negativo.** `aws ec2 create-security-group --group-name prueba --description prueba --profile sextant-readonly` → `UnauthorizedOperation`. **Es la prueba de que el agente no puede escribir.**
- [ ] **Paso 7: commit** (sin el state): `git commit -m "feat: bootstrap state bucket, roles and GitHub OIDC"`
- [ ] **Paso 8: explicación de Javier.** Las cuatro identidades de la sección 7.7 del diseño, y qué pasaría si alguien robara las credenciales del rol de solo lectura.

### Tarea 3: el entorno de demo y la etiqueta `demo-baseline`

**Ficheros (en `sextant-infra`):**
- Crear: `envs/demo/backend.tf`, `envs/demo/providers.tf`, `envs/demo/main.tf`, `envs/demo/outputs.tf`, `guardrails/README.md`

**Interfaces:**
- Produce:
  - las direcciones `aws_security_group.web`, `aws_s3_bucket.datos`, `aws_s3_bucket_versioning.datos` y `aws_s3_bucket_public_access_block.datos`;
  - las salidas `web_security_group_id` y `datos_bucket`;
  - la etiqueta Git `demo-baseline`.

**Valores fijados (diseño 7.6 bis):**
- **Backend:** S3 con `bucket = <state_bucket>`, `key = "demo/terraform.tfstate"`, `region = "eu-north-1"` y `use_lockfile = true`.
- **`aws_security_group.web`:** en la VPC por defecto (`data "aws_vpc" "default"`), con `name = "web"`, `description = "sextant demo: no instances attached"`, **`ingress = []` y `egress = []` declarados de forma explícita**, y `tags = { project = "sextant-demo" }`.
- **`aws_s3_bucket.datos`:** con `bucket = "sextant-demo-datos-<account_id>"`, `force_destroy = true` y `tags = { owner = "equipo-a", project = "sextant-demo" }`.
- **`aws_s3_bucket_versioning.datos`:** `status = "Suspended"`.
- **`aws_s3_bucket_public_access_block.datos`:** los cuatro valores a `true`.
- **`guardrails/README.md`:** explica que cada `.yaml` de esta carpeta es una regla que la CI comprueba en cada PR. En la línea base no hay ninguna regla.

- [ ] **Paso 1: escribir los ficheros.** `terraform -chdir=envs/demo init` y `validate` → `Success!`.
- [ ] **Paso 2: primera creación.** Javier revisa el `plan` y aplica con `sextant-admin`. Las siguientes aplicaciones las hará siempre la CI.
- [ ] **Paso 3: comprobar con la cuenta real (diseño, sección 10).**
  1. Javier añade a mano la regla del caso 1: `aws ec2 authorize-security-group-ingress --group-id <id> --protocol tcp --port 22 --cidr 0.0.0.0/0 --profile sextant-admin`.
  2. Con `AWS_PROFILE=sextant-readonly`: `terraform -chdir=envs/demo plan -refresh-only -lock=false -detailed-exitcode -out=drift.tfplan` → código de salida **2**.
  3. `terraform -chdir=envs/demo show -json drift.tfplan` → `resource_drift` contiene `aws_security_group.web` con la regla en `after.ingress`. **Guardar ese JSON**, quitando el id de cuenta, en `sextant/tests/fixtures/plan_ssh_drift.json`: la tarea 6 lo usa.
  4. `aws cloudtrail lookup-events --lookup-attributes AttributeKey=ResourceName,AttributeValue=<id> --profile sextant-readonly` hasta que aparezca `AuthorizeSecurityGroupIngress`. **Apuntar cuántos minutos tarda.** Ese dato va al guion de la demo.
  5. Quitar la regla a mano (`revoke-security-group-ingress`) y comprobar que el plan vuelve al código 0.
- [ ] **Paso 4: commit y etiqueta.**
  ```bash
  git commit -m "feat: demo environment (security group web, bucket datos)"
  git tag demo-baseline
  ```
- [ ] **Paso 5: explicación de Javier.** Por qué `ingress = []` y no omitir el bloque, y por qué el versionado empieza en `Suspended`.

### Tarea 4: el comprobador de protecciones (`guardrails`)

**Ficheros (en `sextant-infra`):**
- Crear: `ci/check_guardrails.py`, `ci/test_check_guardrails.py`, `ci/requirements.txt` (`pyyaml`, `pytest`)

**Interfaces:**
- Produce:
  - el formato de regla (YAML), con un solo tipo en esta fase:
    ```yaml
    id: no-ssh-from-internet
    kind: deny_security_group_ingress
    ports: [22]
    cidrs: ["0.0.0.0/0", "::/0"]
    message: "SSH abierto a todo Internet"
    ```
  - `load_rules(directory: Path) -> list[dict]`: lee `*.yaml` y `*.yml`;
  - `violations(plan: dict, rules: list[dict]) -> list[str]`: recorre `planned_values.root_module` y sus `child_modules`, busca recursos `aws_security_group` y comprueba cada entrada de `values.ingress`;
  - `main(argv: list[str]) -> int`: con los argumentos `<plan.json> <guardrails_dir>`, imprime cada violación y devuelve 1 si hay alguna, 0 si no.

  La tarea 9 propone ficheros con este formato.

**Por qué es un comprobador propio (decisión del plan, diseño sección 9):** son unas 60 líneas de Python que Javier puede explicar en una frase: *"lee el plan y rechaza grupos de seguridad con estos puertos abiertos a estas redes"*. Checkov u OPA añadirían otra herramienta u otro lenguaje para una sola regla.

- [ ] **Paso 1: escribir los tests**, con planes mínimos construidos en el propio test:
  - `test_ssh_from_world_is_violation`: una entrada con `from_port=22`, `to_port=22`, `protocol="tcp"` y `cidr_blocks=["0.0.0.0/0"]` da 1 violación, y el texto contiene `aws_security_group.web` y `no-ssh-from-internet`.
  - `test_port_range_covering_22_is_violation`: con `from_port=0` y `to_port=65535`, da 1.
  - `test_all_protocols_is_violation`: con `protocol="-1"`, `from_port=0` y `to_port=0`, da 1.
  - `test_ipv6_world_is_violation`: con `ipv6_cidr_blocks=["::/0"]`, da 1.
  - `test_private_cidr_is_fine`: con `cidr_blocks=["10.0.0.0/8"]`, da 0.
  - `test_no_rules_no_violations`: con una lista de reglas vacía, da 0.
  - `test_child_module_resources_are_checked`: un recurso dentro de `child_modules` también se detecta.
  - `test_main_exit_codes`: `main` devuelve 1 con violación y 0 sin ella, usando ficheros en `tmp_path`.
- [ ] **Paso 2: comprobar que fallan.** `python -m pytest ci -v` → FAIL.
- [ ] **Paso 3: implementar** las tres funciones. Una regla de puerto viola si el protocolo es `"-1"`, o si `from_port <= puerto <= to_port` con protocolo `tcp` y alguna red de `cidr_blocks` o `ipv6_cidr_blocks` está en `cidrs`.
- [ ] **Paso 4: comprobar que pasan** (8 passed).
- [ ] **Paso 5: commit.** `git commit -m "feat: guardrail checker for planned security groups"`
- [ ] **Paso 6: explicación de Javier.** Por qué se comprueba el **plan** (lo que va a quedar) y no el estado actual.

### Tarea 5: la CI de `sextant-infra`

**Ficheros (en `sextant-infra`):**
- Crear: `.github/workflows/plan.yml`, `.github/workflows/apply.yml`

**Interfaces:**
- Consume: los ARN de la tarea 2 (como *variables* del repositorio, no secretos: `AWS_PLAN_ROLE_ARN` y `AWS_APPLY_ROLE_ARN`) y el comprobador de la tarea 4.
- Produce:
  - en cada PR, un comentario con el resumen del plan y el resultado de las protecciones;
  - en cada push a `main`, un *workflow run* llamado **`apply`**, que la tarea 13 busca por `head_sha`.

**`plan.yml`** (`on: pull_request`, `permissions: id-token: write, contents: read, pull-requests: write`). Pasos:
1. `actions/checkout`;
2. `hashicorp/setup-terraform`;
3. `aws-actions/configure-aws-credentials` con `role-to-assume: ${{ vars.AWS_PLAN_ROLE_ARN }}`;
4. `terraform fmt -check -recursive`;
5. `init` y `validate` en `envs/demo`;
6. `plan -lock=false -input=false -out=pr.tfplan`, y después `show -json pr.tfplan > plan.json`;
7. `pip install -r ci/requirements.txt`, `python -m pytest ci -q` y `python ci/check_guardrails.py plan.json guardrails`;
8. un comentario en el PR con `gh pr comment`: el resumen de `terraform show -no-color pr.tfplan` (recortado a 60 000 caracteres) y "Protecciones: OK" o la lista de violaciones. El job falla si hay violaciones.

**`apply.yml`** (`on: push` a `main` y `workflow_dispatch`, `name: apply`, `concurrency: apply`, `permissions: id-token: write, contents: read`): checkout, setup, credenciales con `AWS_APPLY_ROLE_ARN`, `init` y `apply -auto-approve -input=false` en `envs/demo`.

- [ ] **Paso 1: escribir los dos ficheros** y explicarlos: qué es `id-token: write` y por qué no hay ni una clave de AWS en GitHub.
- [ ] **Paso 2: publicar.** Con el OK de Javier: `git push -u origin main --tags`.
- [ ] **Paso 3: proteger `main`.** Javier crea en GitHub las variables del repositorio y un *ruleset* sobre `main` que exige Pull Request.
- [ ] **Paso 4: comprobar con un PR inocuo** (una línea en el README):
  - el comentario del plan aparece con "No changes" y "Protecciones: OK";
  - al fusionarlo, el run `apply` termina en verde.
- [ ] **Paso 5: comprobar que la protección bloquea.** En una rama de prueba, añadir `guardrails/no-ssh-from-internet.yaml` (la regla de la tarea 4) y una regla `ingress` con el 22 abierto en `main.tf`. El job de plan **falla** con la violación. Cerrar el PR sin fusionar y borrar la rama.
- [ ] **Paso 6: explicación de Javier.** El recorrido completo, desde el PR hasta `apply`, y por qué el rol de plan no puede aplicar.

### Tarea 6: `check_drift`, leer el drift desde Terraform

**Ficheros:**
- Crear: `src/sextant/terraform.py`, `tests/test_terraform.py`, `tests/fixtures/plan_ssh_drift.json` (de la tarea 3) y `tests/fixtures/plan_deleted.json` (hecho a mano)

**Interfaces:**
- Produce:
  - `AttributeChange(attribute: str, before: Any, after: Any)` (frozen dataclass);
  - `DriftItem(address: str, type: str, name: str, action: str, changes: list[AttributeChange])` (frozen dataclass). `action` es `"update"` o `"delete"`;
  - `Runner = Callable[[list[str], Path, Mapping[str, str]], tuple[int, str, str]]`, que devuelve `(exit_code, stdout, stderr)`, y `subprocess_runner` como implementación real;
  - `class DriftCheckError(Exception)`, con el mensaje en español;
  - `parse_drift(plan: dict) -> list[DriftItem]`;
  - `run_drift_check(settings: Settings, runner: Runner = subprocess_runner) -> list[DriftItem]`;
  - `drift_item_to_dict(item: DriftItem) -> dict`.

**Comportamiento fijado:**
- **`parse_drift`:**
  - recorre `plan.get("resource_drift", [])`;
  - por cada atributo de primer nivel cuyo valor cambia entre `before` y `after`, crea un `AttributeChange`;
  - un atributo marcado en `before_sensitive` o en `after_sensitive` (`true`, o con algún `true` dentro) se devuelve como `"(oculto)"`;
  - si `after` es `null`, se marca `action="delete"` y `changes=[]`.
- **`run_drift_check`:**
  - sin `settings.infra_dir`, lanza `DriftCheckError("Falta INFRA_DIR en .env: la carpeta local de sextant-infra")`;
  - ejecuta en orden:
    1. `git -C <infra_dir> pull --ff-only`, para que el código local sea el de `main`;
    2. `terraform -chdir=envs/demo init -input=false`;
    3. `terraform -chdir=envs/demo plan -refresh-only -lock=false -input=false -detailed-exitcode -out=<tmp>/drift.tfplan`;
    4. `terraform -chdir=envs/demo show -json <tmp>/drift.tfplan`;
  - todo con `AWS_PROFILE = settings.aws_profile` y `AWS_REGION = settings.aws_region` en el entorno;
  - código 0 del plan: `[]`; código 2: se interpreta el JSON; código 1: lanza `DriftCheckError`. Si el stderr contiene `AccessDenied`, `ExpiredToken`, `NoCredentialProviders` o `failed to get shared config profile`, el mensaje es: `"No puedo usar el perfil de AWS «sextant-readonly»: revisa ~/.aws/config y que la sesión no haya caducado"`, con el nombre del perfil real. En otro caso: `"terraform plan ha fallado: <últimas 5 líneas del stderr>"`.

- [ ] **Paso 1: escribir los tests**, con un `Runner` falso que registra los comandos y devuelve respuestas guionizadas:
  - `test_parse_ssh_drift`: con `plan_ssh_drift.json`, da 1 item con `address == "aws_security_group.web"`, `action == "update"`, un cambio con `attribute == "ingress"` y, en `after`, una regla con `from_port == 22` y `"0.0.0.0/0"` en `cidr_blocks`.
  - `test_sensitive_values_are_hidden`: con `before_sensitive={"password": True}` en el JSON, el cambio de `password` da `"(oculto)"` en `before` y en `after`.
  - `test_unchanged_attributes_are_skipped`.
  - `test_deleted_resource_is_reported`: con `plan_deleted.json`, `action == "delete"` y `changes == []`.
  - `test_no_drift_exit_code_0_returns_empty`.
  - `test_runs_pull_init_plan_show_with_readonly_profile`: comprueba el orden de los 4 comandos y que el entorno lleva `AWS_PROFILE="sextant-readonly"`.
  - `test_auth_failure_is_spanish_and_names_profile`: el plan sale con código 1 y "AccessDenied" en el stderr; se espera `DriftCheckError` con "sextant-readonly" en el mensaje.
  - `test_missing_infra_dir`.
- [ ] **Paso 2: comprobar que fallan.**
- [ ] **Paso 3: implementar.**
- [ ] **Paso 4: comprobar que pasan** (8 passed). `ruff` limpio.
- [ ] **Paso 5: commit.** `git commit -m "feat: drift check from terraform refresh-only plan"`
- [ ] **Paso 6: explicación de Javier.** Qué significa `-refresh-only`, por qué `-lock=false` y dónde se ocultan los secretos.

### Tarea 7: AWS y `get_resource_events` (CloudTrail)

**Ficheros:**
- Crear: `src/sextant/aws.py`, `src/sextant/tools/__init__.py`, `src/sextant/tools/cloudtrail.py`, `tests/test_tools_cloudtrail.py`

**Interfaces:**
- Produce:
  - `AwsClients(ec2: Any, cloudtrail: Any)` (frozen dataclass);
  - `aws_clients(settings: Settings) -> AwsClients`, con `boto3.Session(profile_name=settings.aws_profile, region_name=settings.aws_region)`;
  - `class AwsUnavailable(Exception)`, en español;
  - `guard_aws(call: Callable[[], T]) -> T`: convierte `botocore` `NoCredentialsError`, `ProfileNotFound`, `ClientError` y `EndpointConnectionError` en `AwsUnavailable`;
  - `get_resource_events(resource_id: str, cloudtrail: Any, hours: int, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> dict`.

**Comportamiento fijado:**
- **La consulta:** `lookup_events` con `LookupAttributes=[{"AttributeKey": "ResourceName", "AttributeValue": resource_id}]`, `StartTime = now - hours` y `EndTime = now`, siguiendo `NextToken` hasta un máximo de 50 eventos. Los eventos de solo lectura (`ReadOnly == "true"`) se descartan.
- **Cada evento devuelve:**
  - `event_id`, `event_name`, `time` (ISO 8601);
  - `user` (el `userName` del evento, o si no el `arn` de `userIdentity` dentro de `CloudTrailEvent`);
  - `source`: `"consola"` si `sessionCredentialFromConsole == "true"` o si `userAgent` contiene `"console"`; `"cli/sdk"` en otro caso;
  - `source_ip`.
- **Formato:** `{"resource_id", "events": [...], "summary"}`, con los eventos ordenados del más reciente al más antiguo.
- **Los resúmenes:**
  - con eventos: `"<n> cambios; el último: <event_name> por <user> (<source>) a las <HH:MM>"`;
  - sin eventos: `"Sin cambios registrados en las últimas <hours> h. CloudTrail tarda unos 5 minutos en mostrar un cambio reciente."`.

- [ ] **Paso 1: escribir los tests** con `botocore.stub.Stubber` sobre un cliente real de `cloudtrail` (región `eu-north-1` y credenciales falsas):
  - `test_events_are_parsed_newest_first`: dos eventos, el último es `AuthorizeSecurityGroupIngress` de `demo-user` desde consola. Se comprueban `source == "consola"`, el orden y que el summary contiene "demo-user".
  - `test_read_only_events_are_dropped`.
  - `test_paginates_with_next_token`.
  - `test_no_events_mentions_delay`: el summary contiene "5 minutos".
  - `test_access_denied_becomes_aws_unavailable`: un `ClientError` con `AccessDenied` lanza `AwsUnavailable` con un mensaje en español que nombra la acción.
- [ ] **Paso 2: comprobar que fallan.**
- [ ] **Paso 3: implementar.**
- [ ] **Paso 4: comprobar que pasan.**
- [ ] **Paso 5: commit.** `git commit -m "feat: CloudTrail events for a resource"`
- [ ] **Paso 6: explicación de Javier.** Qué es un evento de gestión frente a uno de datos, y por qué tarda unos minutos.

### Tarea 8: `get_security_group_usage` (**la escribe Javier**)

**Ficheros:**
- Crear: `src/sextant/tools/network.py` (Javier) y `tests/test_tools_network.py` (Claude escribe los tests primero, como especificación)

**Interfaces:**
- Produce: `get_security_group_usage(group_id: str, ec2: Any) -> dict`, que devuelve `{"group_id", "interfaces": [{"id", "description", "public_ip"}], "exposure", "summary"}`. `exposure` vale:
  - `"latente"` si no hay interfaces;
  - `"inmediata"` si alguna tiene IP pública;
  - `"interna"` si hay interfaces pero ninguna es pública.

**Comportamiento fijado:**
- usa `describe_network_interfaces(Filters=[{"Name": "group-id", "Values": [group_id]}])`, con paginación;
- la IP pública está en `Association.PublicIp`;
- `group_id` debe cumplir `^sg-[0-9a-f]{8,17}$`; si no, `ValueError("«<valor>» no es un id de grupo de seguridad (sg-…)")`;
- resúmenes:
  - `"No está conectado a nada: riesgo latente"`;
  - `"Conectado a <n> interfaces, <m> con IP pública: exposición inmediata"`;
  - `"Conectado a <n> interfaces sin IP pública"`.

- [ ] **Paso 1 (Claude): tests con `Stubber`.**
  - `test_unattached_is_latent`;
  - `test_public_ip_is_immediate`;
  - `test_private_only_is_internal`;
  - `test_invalid_group_id_is_refused`;
  - `test_paginates`.

  Comprobar que fallan.
- [ ] **Paso 2 (Javier): implementar,** siguiendo el patrón de `tools/cloudtrail.py`.
- [ ] **Paso 3: comprobar que pasan.** Claude revisa el código con Javier: nombres, el caso límite y los mensajes.
- [ ] **Paso 4: commit** con la autoría de Javier: `git commit -m "feat: security group usage tool"`
- [ ] **Paso 5: explicación de Javier.** Por qué el mismo drift tiene riesgos distintos según a qué esté conectado.

### Tarea 9: GitHub y las herramientas de código (leer, proponer y abrir el PR)

**Ficheros:**
- Crear: `src/sextant/github.py` (traído de oncall-agent), `src/sextant/tools/infra.py`, `tests/github_fakes.py` (traído de oncall-agent y ampliado), `tests/test_github.py` y `tests/test_tools_infra.py`

**Interfaces:**
- Consume: `WRITABLE_PREFIXES` (tarea 1).
- Produce:
  - **`GitHubClient(repo, token, transport=None)`**, con los métodos de oncall-agent más:
    - `get_file_or_none(path: str, ref: str = "main") -> tuple[str, str] | None` (un 404 da `None`);
    - `put_file(path, content, message, branch, blob_sha: str | None) -> str` (sin `sha` crea el fichero);
    - `list_workflow_runs(head_sha: str, event: str = "push") -> list[dict]`, con `{"id", "name", "status", "conclusion", "url"}`;
    - el `User-Agent` pasa a ser `"sextant"`.
  - **`tools/infra.py`**:
    - `read_terraform_file(path: str, github: GitHubClient) -> dict`;
    - `list_recent_commits(path: str, github: GitHubClient, limit: int = 5) -> dict`;
    - `ensure_writable(path: str) -> str`;
    - `propose_fix(address: str, file_path: str, new_content: str, title: str, explanation: str, github: GitHubClient, fmt: Callable[[str], str]) -> dict`, que devuelve `{"address", "file_path", "new_content", "title", "explanation", "diff", "base_blob_sha": str | None, "is_new_file": bool, "summary"}`;
    - `open_pull_request(file_path, new_content, title, explanation, base_blob_sha: str | None, github, now=..., base="main") -> dict`;
    - `terraform_fmt(text: str) -> str`, que ejecuta `terraform fmt -` con el texto por stdin.

**Comportamiento fijado:**
- **`ensure_writable`:** las mismas reglas que en oncall-agent, con `WRITABLE_PREFIXES`.
- **`propose_fix`:**
  - un `.tf` pasa por `fmt` y se usa la versión formateada; si `fmt` falla, `ValueError` con su mensaje;
  - un `.yaml` o `.yml` de `guardrails/` debe ser YAML válido, con `id`, `kind == "deny_security_group_ingress"`, `ports`, `cidrs` y `message`;
  - si el fichero no existe en `main`, es un fichero nuevo (`base_blob_sha=None`, el diff contra `/dev/null`).
  - **No escribe nada.** La validación de Terraform completa la hace la CI (decisión del plan: `terraform validate` necesita `init` y proveedores, y aquí solo se comprueba el formato).
- **`open_pull_request`:**
  - si `base_blob_sha` es `None` y el fichero ya existe en la rama base, lo rechaza: `"El fichero ya existe en main desde la propuesta. Vuelve a escanear."`;
  - si el `blob_sha` cambió, lo rechaza con el mismo texto que oncall-agent;
  - trabaja en la rama `sextant/fix-<YYYYmmdd-HHMMSS>`;
  - el pie del PR es: `"\n\n---\n*Abierto por sextant después de que una persona pulsara «Abrir Pull Request». No se aplica nada hasta que alguien revise y fusione este PR; después, la CI ejecuta terraform apply.*"`.

- [ ] **Paso 1: traer de oncall-agent** `github.py`, `tests/github_fakes.py` y sus tests, y repasarlos con Javier. Después, añadir los tests nuevos:
  - `test_get_file_or_none_404`;
  - `test_put_file_without_sha_creates`;
  - `test_list_workflow_runs_by_sha`.
- [ ] **Paso 2: tests de `infra.py`:**
  - `test_ensure_writable_refuses`, parametrizado con `envs/prod/main.tf`, `bootstrap/main.tf`, `../envs/demo/main.tf`, `/envs/demo/x.tf`, `C:/envs/demo/x.tf`, `envs/demo/../../x` y `ci/check_guardrails.py`;
  - `test_ensure_writable_accepts`: `envs/demo/main.tf` y `guardrails\\no-ssh.yaml`, que se normaliza con `/`;
  - `test_propose_new_guardrail_file`: `base_blob_sha is None`, `is_new_file` y el diff contiene `+id: no-ssh-from-internet`;
  - `test_propose_invalid_guardrail_is_refused`: si falta `ports`, se lanza `ValueError`;
  - `test_propose_tf_is_formatted`: el `fmt` falso añade una marca y el `new_content` devuelto la contiene;
  - `test_propose_no_change_is_refused`;
  - `test_open_pr_creates_new_file`: rama, commit sin `sha` y PR con el pie;
  - `test_open_pr_refuses_if_file_changed`;
  - `test_open_pr_refuses_if_new_file_now_exists`.
- [ ] **Paso 3: comprobar que fallan.**
- [ ] **Paso 4: implementar.**
- [ ] **Paso 5: comprobar que pasan.**
- [ ] **Paso 6: commit.** `git commit -m "feat: GitHub client and infra code tools"`
- [ ] **Paso 7: explicación de Javier.** Qué se ha traído igual de oncall-agent, qué ha cambiado (ficheros nuevos y dos prefijos) y por qué.

### Tarea 10: conclusiones, reglas fijas y verificación de pruebas

**Ficheros:**
- Crear: `src/sextant/findings.py`, `src/sextant/rules.py`, `tests/test_findings.py`, `tests/test_rules.py`

**Interfaces:**
- Consume: `DriftItem` (tarea 6).
- Produce:
  - `class Risk(StrEnum)`: `ALTO = "alto"`, `LEGITIMO = "legitimo"`, `BAJO = "bajo"`, `SIN_DECIDIR = "sin_decidir"`;
  - `class Decision(StrEnum)`: `REVERTIR = "revertir"`, `PASAR_AL_CODIGO = "pasar_al_codigo"`, `INFORMAR = "informar"`, `REVISAR_A_MANO = "revisar_a_mano"`;
  - `Evidence(tool: str, detail: str, ref: str)` (frozen);
  - `Finding(address: str, attribute: str, before: str, after: str, risk: Risk, decision: Decision, explanation: str, evidence: list[Evidence], verified: bool = True, rule_note: str | None = None)`;
  - `finding_from_tool(data: dict) -> Finding` (desde los argumentos de `record_finding`);
  - `verify_evidence(finding: Finding, seen: list[str]) -> Finding`;
  - `finding_to_dict(finding: Finding) -> dict`;
  - en `rules.py`: `minimum_risk(item: DriftItem) -> tuple[Risk, str] | None` y `apply_floor(finding: Finding, item: DriftItem | None) -> Finding`.

**Comportamiento fijado:**
- **`verify_evidence`:** cada `Evidence.ref` no vacía debe aparecer, como subcadena, en algún texto de `seen` (los resultados de herramientas del escaneo). Si alguna no aparece, o si una prueba no trae `ref`, devuelve una copia con `verified=False`.
- **`minimum_risk`:**
  - devuelve `(Risk.ALTO, "Regla fija: puerto <p> abierto a <cidr>")` si `item.type == "aws_security_group"` y algún `after` de `ingress` abre el 22 o el 3389 (mismas comprobaciones de rango y protocolo que la tarea 4) a `0.0.0.0/0` o `::/0`;
  - en otro caso, `None`.
- **`apply_floor`:** si el mínimo es `ALTO` y `finding.risk != ALTO`, devuelve una copia con `risk=ALTO`, `decision=REVISAR_A_MANO` (salvo que ya fuera `REVERTIR`) y `rule_note` con el motivo. El modelo puede subir un riesgo, pero nunca bajar el de la regla.

- [ ] **Paso 1: escribir los tests:**
  - `test_ssh_world_floor_is_alto`;
  - `test_rdp_ipv6_floor_is_alto`;
  - `test_private_cidr_has_no_floor`;
  - `test_floor_overrides_model_bajo`: riesgo `ALTO`, decisión `REVISAR_A_MANO` y `rule_note` con "22";
  - `test_floor_keeps_revertir`;
  - `test_seen_reference_is_verified`;
  - `test_unseen_reference_is_unverified`;
  - `test_missing_ref_is_unverified`;
  - `test_finding_from_tool_rejects_unknown_risk` (`ValueError` en español).
- [ ] **Paso 2: comprobar que fallan.**
- [ ] **Paso 3: implementar.**
- [ ] **Paso 4: comprobar que pasan.**
- [ ] **Paso 5: commit.** `git commit -m "feat: findings, fixed risk rules and evidence check"`
- [ ] **Paso 6: explicación de Javier.** Las dos defensas contra los errores del modelo y por qué viven en el código y no en el prompt.

### Tarea 11: el servidor MCP y el `ToolBox`

**Ficheros:**
- Crear: `src/sextant/mcp_server.py`, `src/sextant/toolbox.py` (traído de oncall-agent), `tests/test_mcp_server.py`, `tests/test_toolbox.py` (traído) y `tests/toolbox_fakes.py` (traído)

**Interfaces:**
- Consume: las tareas 6 a 10.
- Produce: `build_server(settings=None, aws_factory=None, github_factory=None, runner=None) -> MCPServer`. Herramientas, con su título en español:

| Nombre | Título | read_only | Parámetros |
|---|---|---|---|
| `check_drift` | Comprobar drift | sí | — |
| `get_resource_events` | Buscar en CloudTrail | sí | `resource_id: str`, `hours: int \| None` (por defecto, `settings.lookback_hours`) |
| `get_security_group_usage` | Ver a qué está conectado | sí | `group_id: str` |
| `read_terraform_file` | Leer código | sí | `path: str` |
| `list_recent_commits` | Revisar historial de Git | sí | `path: str` |
| `record_finding` | Registrar conclusión | sí | `address`, `attribute`, `before`, `after`, `risk: Literal[...]`, `decision: Literal[...]`, `explanation`, `evidence: list[{tool, detail, ref}]` |
| `propose_fix` | Proponer arreglo | sí | `address`, `file_path`, `new_content`, `title`, `explanation` |
| `get_pull_request` | Consultar Pull Request | sí | `number: int` |
| `open_pull_request` | Abrir Pull Request | **no** | `file_path`, `new_content`, `title`, `explanation`, `base_blob_sha: str \| None` |

- `check_drift` devuelve `{"drift": [drift_item_to_dict...], "count", "summary"}`. El resumen es `"Sin diferencias entre el código y AWS"` o `"<n> recursos distintos: <direcciones>"`.
- `record_finding` valida con `finding_from_tool` y devuelve los mismos datos más `summary = "Conclusión: <risk> · <decision> · <address>"`. No guarda nada: lo guarda el bucle (tarea 12).
- `guarded()`, como en oncall-agent, convierte `DriftCheckError`, `AwsUnavailable`, `GitHubError` y `ValueError` en `ToolError`.

- [ ] **Paso 1: traer de oncall-agent** `toolbox.py` y sus fakes, y repasarlos. Cambiar el comando del subproceso a `-m sextant.mcp_server`.
- [ ] **Paso 2: escribir los tests:**
  - `test_lists_all_tools_with_spanish_titles`;
  - `test_only_open_pull_request_is_not_read_only`;
  - `test_model_tools_exclude_open_pull_request`, usando el `ToolBox`;
  - `test_tool_error_is_reported_in_spanish`, con un `runner` que da `AccessDenied`;
  - `test_record_finding_echoes_with_summary`.
- [ ] **Paso 3: comprobar que fallan.**
- [ ] **Paso 4: implementar.**
- [ ] **Paso 5: comprobar que pasan.**
- [ ] **Paso 6: prueba manual contra la cuenta real.** `npx @modelcontextprotocol/inspector .venv\Scripts\python -m sextant.mcp_server`: llamar a `check_drift` con el caso 1 roto y después restaurado.
- [ ] **Paso 7: commit.** `git commit -m "feat: MCP server with the drift tools"`
- [ ] **Paso 8: explicación de Javier.** Por qué `record_finding` es una herramienta (una salida estructurada que el código puede comprobar) en vez de texto libre.

### Tarea 12: el bucle del escaneo

**Ficheros:**
- Crear: `src/sextant/agent.py` (adaptado de `oncall_agent/agent.py`), `tests/llm_fakes.py` (traído) y `tests/test_agent.py`

**Interfaces:**
- Consume: `ToolBox` (tarea 11), `Finding`, `verify_evidence` y `apply_floor` (tarea 10), y `DriftItem` (tarea 6).
- Produce:
  - `Proposal(id, address, file_path, new_content, title, explanation, diff, base_blob_sha: str | None, is_new_file: bool, pr: dict | None = None)`;
  - `Scan(findings: list[Finding], proposals: dict[str, Proposal], seen: list[str], drift: dict[str, DriftItem])`;
  - los eventos `StepStarted` y `StepFinished` (como en oncall-agent), `FindingRecorded(finding: Finding)`, `FixProposed(proposal: Proposal)`, `ScanFinished(count: int, text: str)` y `AgentError(message: str)`;
  - `run_scan(scan: Scan, toolbox: ToolBox, llm, model: str, max_steps: int) -> AsyncIterator[AgentEvent]`;
  - `SCAN_TASK: str` y `SYSTEM_PROMPT: str`, en español.

**Comportamiento fijado:**
- **Cada escaneo empieza con un historial vacío.** No hay conversación entre escaneos.
- **La llamada al modelo** usa los mismos parámetros que en oncall-agent: thinking adaptativo, `effort` `medium`, caché, fallback y la gestión de errores.
- **Cada resultado de herramienta con éxito** se añade a `scan.seen`, con su texto JSON completo.
- **`check_drift` con éxito** rellena `scan.drift[address]`.
- **`record_finding` con éxito:** `finding_from_tool`, luego `apply_floor(finding, scan.drift.get(address))`, luego `verify_evidence(finding, scan.seen)`. El resultado se guarda en `scan.findings` y se emite `FindingRecorded`.
- **`propose_fix` con éxito:** se crea la `Proposal` con un id `uuid4().hex[:8]` y se emite `FixProposed`. El backend la asocia a la tarjeta por `address`.
- **Una herramienta no ofrecida** se rechaza como en oncall-agent.
- **El fin:**
  - con `end_turn`, `ScanFinished(len(scan.findings), texto del modelo)`;
  - si se alcanza `max_steps`: `ScanFinished(…, "He llegado al límite de <n> pasos. Las conclusiones registradas hasta ahora son válidas; vuelve a escanear para el resto.")`.

**Contenido del `SYSTEM_PROMPT`** (el texto exacto lo escribe el constructor). Debe decir:
- qué es `sextant-infra` y los recursos de la demo;
- que se empieza siempre por `check_drift`;
- que, por cada diferencia, se busca quién y cuándo en CloudTrail, se mira a qué está conectado un grupo de seguridad y se revisa el historial de Git para descartar un cambio por código;
- que se registra **una conclusión por diferencia** con `record_finding`, citando en `ref` el dato literal (id de evento, usuario, sha);
- las decisiones:
  - **revertir** → `propose_fix` con una regla nueva en `guardrails/` (formato de la tarea 4) que impida repetirlo;
  - **pasar al código** → `propose_fix` sobre `envs/demo/*.tf`;
  - **informar** → sin arreglo;
- que, si CloudTrail no muestra el cambio, se diga así y se use `sin_decidir` / `revisar_a_mano`;
- que nunca diga que ha aplicado nada, y que responda en español.

- [ ] **Paso 1: traer `llm_fakes.py`** y repasar con Javier qué cambia frente a `run_turn`: no hay historial, la tarea es fija, y hay conclusiones y reglas.
- [ ] **Paso 2: escribir los tests con `ScriptedLLM`:**
  - `test_case1_happy_path`: el guion es `check_drift` → `get_resource_events` → `get_security_group_usage` → `propose_fix` (guardrail) → `record_finding` (alto/revertir, `ref` = un event_id que devolvió el fake) → texto final. Se esperan, en orden: los eventos de paso, `FixProposed`, `FindingRecorded` con `verified=True` y `ScanFinished(1, …)`.
  - `test_floor_applied_when_model_says_bajo`.
  - `test_invented_event_id_is_unverified`.
  - `test_no_drift_finishes_with_zero_findings`.
  - `test_unknown_tool_is_refused` (`open_pull_request`).
  - `test_step_limit_finishes_with_message`.
  - `test_llm_connection_error_is_spanish`.
- [ ] **Paso 3: comprobar que fallan.**
- [ ] **Paso 4: implementar.**
- [ ] **Paso 5: comprobar que pasan.**
- [ ] **Paso 6: prueba manual** contra la cuenta real: `.venv\Scripts\python -m sextant.agent` con el caso 1 roto. Se imprime cada evento, como `describe()` en oncall-agent.
- [ ] **Paso 7: commit.** `git commit -m "feat: hand-written scan loop with findings"`
- [ ] **Paso 8: explicación de Javier.** El recorrido de un escaneo, y dónde actúan la regla fija y la verificación.

### Tarea 13: seguimiento tras el merge

**Ficheros:**
- Crear: `src/sextant/followup.py` (adaptado de `oncall_agent/recovery.py`) y `tests/test_followup.py`

**Interfaces:**
- Consume: `GitHubClient.get_pull_request` y `list_workflow_runs` (tarea 9), y `run_drift_check` (tarea 6).
- Produce:
  - `FollowUpdate(stage: str, message: str, done: bool)`;
  - `watch_fix(pr_number: int, address: str, get_pr, get_runs, get_drift_addresses, poll_seconds: float = 10.0, timeout_seconds: float = 900.0, sleep=asyncio.sleep, clock=time.monotonic) -> AsyncIterator[FollowUpdate]`.
  - `get_runs(sha) -> list[dict]` y `get_drift_addresses() -> set[str]`.

**Etapas, cada una anunciada una sola vez:**

| Etapa | Cuándo | Mensaje |
|---|---|---|
| `waiting_merge` | El PR está abierto | "Esperando a que revises y fusiones el PR #n en GitHub." |
| `merged` | El PR se ha fusionado | "PR #n fusionado. Esperando a que la CI ejecute terraform apply…" |
| `applied` | El run llamado `apply` con `head_sha == merge_commit_sha` está `completed` con `conclusion == "success"` | "La CI ha aplicado el commit <sha7>." |
| `apply_failed` (fin) | Ese run está `completed` con otro resultado | "La CI ha fallado al aplicar: <url>. AWS no ha cambiado." |
| `resolved` (fin) | Tras `applied`, `address` ya no está en `get_drift_addresses()` | "Resuelto. AWS vuelve a coincidir con el código en <address>." |
| `closed` (fin) | El PR se ha cerrado sin fusionar | Como en oncall-agent |
| `timeout` (fin) | Se agota el tiempo | "Han pasado <m> minutos sin resolverse. Revisa la CI y vuelve a escanear." |

Los errores puntuales de GitHub o de Terraform se reintentan en la siguiente vuelta, como en oncall-agent.

- [ ] **Paso 1: escribir los tests**, con reloj y `sleep` falsos:
  - `test_full_path_to_resolved`;
  - `test_other_sha_run_is_ignored`;
  - `test_apply_failure_ends`;
  - `test_closed_without_merge`;
  - `test_timeout_mentions_last_error`;
  - `test_drift_still_present_keeps_waiting`.
- [ ] **Paso 2: comprobar que fallan.**
- [ ] **Paso 3: implementar.**
- [ ] **Paso 4: comprobar que pasan.**
- [ ] **Paso 5: commit.** `git commit -m "feat: follow a fix from PR to resolved drift"`
- [ ] **Paso 6: explicación de Javier.** Por qué no basta un "apply en verde" y se vuelve a comprobar el drift.

### Tarea 14: el backend web

**Ficheros:**
- Crear: `src/sextant/web/__init__.py`, `src/sextant/web/__main__.py` y `src/sextant/web/app.py` (adaptados de oncall-agent), y `tests/test_web.py`

**Interfaces:**
- Consume: `run_scan` y `Scan` (tarea 12), `watch_fix` (tarea 13), `ToolBox` (tarea 11) y `open_pull_request`, a través de `toolbox.call("open_pull_request", …)`.
- Produce:
  - `FollowDeps(get_pr, get_runs, get_drift_addresses, poll_seconds: float = 10.0, timeout_seconds: float = 900.0)` (frozen dataclass, como `RecoveryDeps` en oncall-agent);
  - `default_follow_deps(settings) -> FollowDeps`, con `GitHubClient.get_pull_request`, `GitHubClient.list_workflow_runs` y las direcciones de `run_drift_check(settings)`;
  - `create_app(settings=None, toolbox_factory=connect_toolbox, llm_factory=None, follow_deps: FollowDeps | None = None) -> FastAPI`. Escucha en `127.0.0.1:8765` con `TrustedHostMiddleware` (`127.0.0.1` y `localhost`).

  Rutas:
  - `GET /`: la página;
  - `GET /api/info`: `{"account_hint", "region", "model", "infra_repo"}`. `account_hint` son los 4 últimos dígitos de la cuenta, o `null` si no hay credenciales;
  - `POST /api/scan`: un escaneo, por SSE. Eventos: `step_started`, `step_finished`, `finding` (`finding_to_dict` más `proposal_id` si lo hay), `fix_proposed` (`{"id", "address", "file_path", "title", "explanation", "diff", "is_new_file"}`), `scan_finished` (`{"count", "text", "finished_at"}`) y `error`. Si ya hay otro escaneo en curso: 409, "Ya hay un escaneo en marcha";
  - `POST /api/proposals/{id}/pull-request`: abre el PR con la propuesta guardada y devuelve `{"number", "url"}`. Sin `GITHUB_TOKEN`: 400, "Falta GITHUB_TOKEN en .env". Si la propuesta ya tiene PR, devuelve el mismo, sin abrir otro;
  - `GET /api/pull-requests/{number}/follow?address=…`: SSE con eventos `follow` (`FollowUpdate`).

**Comportamiento fijado:**
- un escaneo nuevo **sustituye** al anterior;
- se usa un `asyncio.Lock` para el escaneo y otro para abrir PRs, como en oncall-agent;
- sin `ANTHROPIC_API_KEY`, `POST /api/scan` emite `error` con "Falta ANTHROPIC_API_KEY en .env" y la página sigue funcionando.

- [ ] **Paso 1: traer `app.py`** de oncall-agent y repasar qué se queda: SSE, locks, `TrustedHost` y lifespan con un solo servidor MCP. Qué se va: el chat y el panel de entornos.
- [ ] **Paso 2: escribir los tests** con `httpx.AsyncClient` y fakes:
  - `test_scan_streams_steps_findings_and_end`;
  - `test_finding_carries_proposal_id`;
  - `test_second_scan_while_running_is_409`;
  - `test_missing_anthropic_key_is_spanish_error`;
  - `test_open_pr_without_token_is_400`;
  - `test_double_click_opens_one_pr`;
  - `test_unknown_proposal_is_404`;
  - `test_follow_streams_updates`;
  - `test_foreign_host_is_rejected`.
- [ ] **Paso 3: comprobar que fallan.**
- [ ] **Paso 4: implementar.**
- [ ] **Paso 5: comprobar que pasan.**
- [ ] **Paso 6: commit.** `git commit -m "feat: web backend with streaming scan"`
- [ ] **Paso 7: explicación de Javier.** Qué cambia al pasar de un chat a un informe, y cómo llega cada evento al navegador.

### Tarea 15: la página (maqueta A)

**Ficheros:**
- Crear: `src/sextant/web/static/index.html`, `app.js` y `styles.css`

**Interfaces:**
- Consume: las rutas y los eventos SSE de la tarea 14.

**Lo que debe tener (maqueta A):**
- **Cabecera:** "sextant", la cuenta (`…<4 dígitos>`), la región, "Último escaneo: hace X" (se actualiza solo) y el botón **Escanear ahora**, desactivado mientras se escanea.
- **Barra de recuento:** "N diferencias · X riesgo alto · Y legítimas · Z riesgo bajo".
- **Tarjetas**, ordenadas por riesgo (alto, sin decidir, legítimo, bajo). Cada una tiene:
  - la etiqueta de color y la decisión en español ("RIESGO ALTO · Revertir");
  - la dirección (`address`), el atributo y sus valores "antes → después";
  - la explicación;
  - las pruebas, cada una con su herramienta;
  - si `verified` es falso, un aviso: "Pruebas no verificadas: revisa los pasos";
  - si hay `rule_note`, una línea "Regla fija";
  - si hay propuesta, el diff y el botón **Abrir Pull Request**. Al pulsarlo, se convierte en un enlace "Ver PR #n en GitHub" y debajo aparecen las etapas del seguimiento.
- **Sin diferencias:** una tarjeta verde, "AWS coincide con el código".
- **Panel derecho "Pasos del agente":** los pasos numerados, con su título en español y su resumen; en verde o rojo según `ok`.
- **Errores:** un aviso arriba con el mensaje en español.
- **Técnica:** sin frameworks, colores en variables CSS, y legible a 1280 px y en la pantalla del portátil a 1080 p.

- [ ] **Paso 1: escribir el HTML y el CSS** a partir de la maqueta A, y revisarlo con Javier en el navegador con datos falsos: un modo `?demo=1` en `app.js` que pinta las tres tarjetas de la maqueta sin backend.
- [ ] **Paso 2: escribir `app.js`:** leer el SSE con `fetch` y `ReadableStream`, como en oncall-agent, y pintar tarjetas, pasos y seguimiento.
- [ ] **Paso 3: comprobar a mano** con el backend real y el caso 1 roto (`python -m sextant.web`): escaneo, tarjeta, pasos y botón, sin fusionar todavía el PR. El seguimiento completo se prueba en el ensayo de la tarea 17.
- [ ] **Paso 4: commit.** `git commit -m "feat: live drift report page"`
- [ ] **Paso 5: explicación de Javier.** Qué hace cada evento SSE en la página.

### Tarea 16: el script de la demo (romper y restaurar el caso 1)

**Ficheros:**
- Crear: `scripts/demo.py` y `tests/test_demo.py`

**Interfaces:**
- Consume: `settings.admin_profile`, `settings.infra_dir` y `settings.aws_region` (tarea 1). Usa la salida `web_security_group_id` de la tarea 3, leída con `terraform output -raw` en `infra_dir`.
- Produce:
  - `break_ssh(ec2_admin, cloudtrail, group_id, now, sleep, timeout_seconds=900) -> str`, que devuelve el `event_id`;
  - `restore(infra_dir: Path, run: Runner) -> str`, que devuelve la URL del PR, o `"apply lanzado"`;
  - la línea de comandos `python scripts/demo.py break ssh | restore`.

**Comportamiento fijado:**
- **`break ssh`:**
  1. `authorize_security_group_ingress` (TCP 22 desde `0.0.0.0/0`) con el perfil **`sextant-admin`**, nunca con el de solo lectura;
  2. después, consulta CloudTrail cada 20 s (con el perfil de solo lectura) hasta ver `AuthorizeSecurityGroupIngress` sobre ese grupo con una hora posterior al cambio;
  3. imprime "Listo: CloudTrail ya muestra el cambio (tardó X min)", o, tras `timeout_seconds`, "CloudTrail aún no lo muestra; espera un poco antes de escanear";
  4. si la regla ya existía (`InvalidPermission.Duplicate`), lo dice y sigue esperando el evento.
- **`restore`**, en `infra_dir`:
  1. `git fetch`;
  2. `git switch -c sextant/restore-<ts> origin/main`;
  3. `git restore --source=demo-baseline --staged --worktree envs/demo guardrails`;
  4. si hay cambios: commit "chore: restore demo baseline", `git push -u origin HEAD` y `gh pr create`, y devuelve la URL. Javier lo fusiona y la CI aplica;
  5. si no hay cambios, porque el código ya es el de la línea base y solo AWS está roto: `gh workflow run apply.yml --ref main` y devuelve "apply lanzado".

  Siempre termina volviendo a `main` (`git switch main`).

- [ ] **Paso 1: escribir los tests**, con un `Stubber` y un `Runner` falsos:
  - `test_break_waits_until_event_visible`;
  - `test_break_duplicate_rule_still_waits`;
  - `test_break_timeout_message`;
  - `test_restore_opens_pr_when_files_differ`;
  - `test_restore_dispatches_apply_when_no_diff`;
  - `test_restore_always_returns_to_main`.
- [ ] **Paso 2: comprobar que fallan.**
- [ ] **Paso 3: implementar.**
- [ ] **Paso 4: comprobar que pasan.**
- [ ] **Paso 5: commit.** `git commit -m "feat: demo script to break and restore case 1"`
- [ ] **Paso 6: explicación de Javier.** Por qué romper usa otra identidad distinta de la del agente, y por qué hasta restaurar pasa por Git.

### Tarea 17: ensayo de principio a fin, README y publicación

**Ficheros:**
- Crear: `README.md` (en español, con la estructura del de oncall-agent recortada a la fase 1) y `docs/demo-fase-1.md` (guion y registro de ensayos)

- [ ] **Paso 1: ensayo completo contra la cuenta real**, cronometrado:
  1. `python scripts/demo.py break ssh` y esperar a "Listo";
  2. `python -m sextant.web` y pulsar **Escanear ahora**;
  3. comprobar que aparece una tarjeta **RIESGO ALTO · Revertir** sobre `aws_security_group.web`, con el usuario y la hora de CloudTrail, la exposición "latente" y una propuesta de `guardrails/no-ssh-from-internet.yaml`;
  4. pulsar **Abrir Pull Request** y comprobar en GitHub que el comentario de la CI muestra el plan (quitar la regla) y "Protecciones: OK";
  5. fusionar y ver las etapas `merged` → `applied` → `resolved`;
  6. `python scripts/demo.py restore`: fusionar ese PR y volver a escanear. Debe salir "AWS coincide con el código".
- [ ] **Paso 2: anotar en `docs/demo-fase-1.md`** los tiempos (romper → CloudTrail visible, escaneo, merge → resuelto), los pasos que dio el agente, el coste aproximado del escaneo y lo que salió mal. Repetir el ensayo **3 veces**, como en oncall-agent.
- [ ] **Paso 3: escribir el README:**
  - qué es y por qué;
  - la demo en imágenes (capturas del ensayo);
  - cómo funciona, con el diagrama del diseño (7.3);
  - las herramientas;
  - la seguridad (las cuatro identidades y lo que no puede hacer);
  - la guía rápida;
  - los tests;
  - los problemas frecuentes, empezando por el retraso de CloudTrail;
  - el estado del proyecto (fases 2 y 3 pendientes).
- [ ] **Paso 4: verificación final.** `.venv\Scripts\python -m pytest -q` (todo en verde, sin AWS, GitHub ni Claude) y `ruff check .` limpio.
- [ ] **Paso 5: publicar `sextant`.** Con el OK explícito de Javier: crear `JavierMolero12/sextant` y hacer `git push`.
- [ ] **Paso 6: explicación de Javier.** La demo completa contada en voz alta, como en la charla.

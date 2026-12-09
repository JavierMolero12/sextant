# Diseño: sextant, un agente que detecta y explica el drift de infraestructura en AWS

Fecha: 2026-11-30 · Autor: Javier Molero (con Claude) · Estado: borrador pendiente de aprobación

> **Cómo leer este documento.** Las decisiones llevan su autor:
> - **(Javier)**: decidido por Javier en la conversación de diseño.
> - **(Claude)**: decidido por Claude, porque Javier le pidió que lo resolviera ("realízalo"). Javier puede cambiarlo al revisar el documento.

## 1. Intención y porqué

Javier prepara su candidatura a la vacante **AI & Platform Engineer** de AstroKube. AstroKube construye agentes de IA especialistas (platform engineering, release, SRE, seguridad y FinOps) para operar plataformas cloud native. En el proceso hay una **charla técnica sobre algo construido**, revisada por dos ingenieros.

Javier ya tiene **oncall-agent** (`C:\Users\javi\Desktop\JaviCode\oncall-agent`): un agente de guardia para Kubernetes con GitOps. Investiga con herramientas de solo lectura, explica la causa con pruebas y propone el arreglo como Pull Request.

**sextant es el segundo agente.** Debe demostrar dos cosas:

1. Que el patrón de oncall-agent **sirve en otro dominio**: la nube pública con Terraform. Lo que viaja de un proyecto a otro es el patrón: el bucle escrito a mano, las herramientas en MCP, la lectura sin escritura, el PR como única escritura y una persona que decide.
2. Que Javier sabe de **cloud de verdad**: AWS, IAM, CloudTrail, OIDC y Terraform con state remoto. Es justo lo que le falta al portfolio, y las ofertas de AstroKube piden experiencia multi-cloud.

**El nombre:** un sextante mide cuánto te has desviado del rumbo mirando una referencia, las estrellas. sextant mide cuánto se ha desviado la nube de su referencia, el código. El guiño a *Astro*Kube sale solo.

**Condición principal (Javier, no negociable):** Javier tiene que **entender y poder defender cada pieza**. Por eso:
- se construye por piezas pequeñas que Claude explica antes de seguir;
- Javier escribe **una herramienta por fase** y Claude la revisa con él;
- una pieza solo está terminada cuando Javier la explica con sus palabras;
- no se usan frameworks de agentes que oculten el bucle;
- no se delegan piezas en subagentes que las construyan sin él.

## 2. Qué es: la demo

Es lo que ven los ingenieros en los primeros minutos **(Javier: "que vean el drift detectado y el PR propuesto"; la forma concreta es de Claude, a partir de la maqueta A)**:

1. **Antes de la charla**, Javier "rompe" la cuenta de AWS con un script: aplica los tres cambios a mano, como lo haría una persona en la consola. Lo hace con unos minutos de antelación porque CloudTrail tarda en mostrar los eventos (sección 6).
2. Abre la página de sextant y pulsa **Escanear ahora**. A la derecha aparecen en directo los pasos del agente.
3. En el centro aparecen **tres tarjetas**, ordenadas por riesgo, cada una con su decisión:
   - **Riesgo alto → Revertir**: el grupo de seguridad `web` permite SSH (22) desde `0.0.0.0/0`.
   - **Legítimo → Pasar al código**: el versionado del bucket `datos` se activó a mano durante un incidente.
   - **Riesgo bajo → Informar**: la etiqueta `owner` del bucket cambió de valor.

   Cada tarjeta dice qué ha cambiado, quién lo hizo, cuándo y desde dónde (según CloudTrail), a qué está conectado el recurso y en qué pruebas se basa.
4. Javier pulsa **Abrir Pull Request** en las tarjetas que lo tienen y los enseña en GitHub. La CI comenta en cada PR qué hará el `apply`.
5. Fusiona los PRs **en GitHub**, en el orden que indica sextant (sección 7.6). La CI ejecuta `apply`. sextant vuelve a escanear y confirma que esas diferencias han desaparecido: **Resuelto**.

El mensaje de la demo: **revierte lo peligroso, conserva lo legítimo, no grita por el ruido, y nunca aplica nada por su cuenta.**

## 3. Objetivos

### 3.1 Los tres casos (Javier)

| # | Qué se rompe a mano | Pista clave | Riesgo | Decisión | Qué propone sextant |
|---|---|---|---|---|---|
| 1 | Una regla de entrada en el grupo de seguridad `web`: TCP 22 desde `0.0.0.0/0` | Plan de drift + CloudTrail (`AuthorizeSecurityGroupIngress`) + a qué está conectado el grupo | Alto | **Revertir** | Un PR que **añade una protección** en la CI de `sextant-infra`: una regla que rechaza cualquier grupo de seguridad con el 22 abierto a todo Internet. Al fusionarlo, la CI hace `apply` y la regla desaparece de AWS **(Javier)** |
| 2 | El versionado del bucket `datos` pasa de `Suspended` a `Enabled` | Plan de drift + CloudTrail (`PutBucketVersioning`) + una **Issue de incidente** en `sextant-infra` abierta poco antes por la misma persona | Legítimo | **Pasar al código** | Un PR que cambia `status` a `Enabled` en el `aws_s3_bucket_versioning` del Terraform, para que el siguiente `apply` no lo deshaga |
| 3 | La etiqueta `owner` del bucket `datos` pasa de `equipo-a` a `equipo-b` | Plan de drift + CloudTrail (`PutBucketTagging`) | Bajo | **Informar** | Nada: solo la tarjeta. Indica que el próximo `apply` devolverá la etiqueta a su valor del código |

> **Cambio respecto al prompt (Claude).** En el prompt, la prueba de que el caso 2 es legítimo era "versionado activado 3 minutos después de un `DeleteObject`". **No es viable:** en S3, `DeleteObject` es un *evento de datos*. CloudTrail no lo registra por defecto, y el historial de eventos no lo muestra nunca. Activarlo exige un *trail* de pago y leer sus ficheros de S3. Se sustituye por algo igual de realista y gratis: **una Issue con la etiqueta `incidente`** en `sextant-infra` ("Borrado accidental en el bucket datos"), abierta por la misma persona poco antes del cambio. El agente la encuentra con una herramienta de GitHub. Es lo que se haría en una empresa: los cambios de urgencia van ligados a un incidente.

### 3.2 El resto de objetivos

- **Una página web de informe en vivo, en español (Claude, a partir de la maqueta A).** Es la referencia visual (`.superpowers/brainstorm/*/content/pantalla-principal.html`, opción A):
  - **cabecera**: cuenta, región, hora del último escaneo y el botón **Escanear ahora**;
  - **centro**: una tarjeta por diferencia, ordenadas por riesgo, con la decisión, las pruebas y, si hay PR, el diff y el botón **Abrir Pull Request**;
  - **derecha**: los pasos del agente en directo, con nombres en español.
- **Respuestas con pruebas.** Cada tarjeta cita lo que el agente ha visto con una herramienta. Si no hay pruebas suficientes, la tarjeta lo dice y la decisión queda como **"Sin decidir: revisar a mano"**.
- **Vigilancia tras el merge.** sextant sigue cada PR hasta el final: fusionado → la CI de `apply` termina bien → un escaneo nuevo confirma que esa diferencia ya no existe.
- **Una bancada de evaluación** dentro del proyecto (sección 7.8). Rompe los casos, lanza el agente y lo puntúa. También compara modelos.
- **Scripts para romper y restaurar** cada caso, para que la demo sea repetible.
- **Repositorios públicos** `JavierMolero12/sextant` (el agente) y `JavierMolero12/sextant-infra` (el Terraform vigilado), con el README en español, como oncall-agent.

## 4. Fuera de alcance (v1)

- Que el agente **ejecute `apply`**, tenga permisos de escritura en AWS, o **fusione o apruebe** PRs. Nunca.
- Más cuentas, más regiones, otras nubes u otros recursos aparte de los del entorno de demo.
- Un **chat** para hacer preguntas sobre el informe (la opción B de la maqueta).
- El **informe nocturno en una Issue** (la opción C de la maqueta). Queda para la fase 3, si da tiempo.
- *Trails* de pago, eventos de datos de S3, CloudTrail Lake, AWS Config, Security Hub, HCP Terraform.
- Recursos que cuesten dinero (máquinas EC2, NAT gateways, bases de datos). El grupo de seguridad del caso 1 **no se conecta a ninguna máquina**.
- Login en la página: solo escucha en `127.0.0.1`, como oncall-agent.
- Historial persistente de escaneos.

## 5. Anti-objetivos: fracasaría aunque funcione si…

- **Javier no puede explicarlo.** Es el fracaso principal.
- El agente cambia la nube por su cuenta o se salta Git.
- El agente **se inventa** un usuario, una hora o un evento. Todo dato de una tarjeta debe salir de una herramienta.
- **El arreglo de un caso deshace otro cambio legítimo sin avisar.** `apply` es todo o nada (sección 7.6).
- Se envían al modelo **secretos** del state o del plan.
- La demo depende de la suerte, sobre todo del retraso de CloudTrail.
- AWS genera gasto sin que Javier lo sepa.

## 6. Restricciones y entorno real (comprobado el 2026-11-30)

- **Máquina:** Windows 10, 16 GB de RAM, PowerShell, Python 3.13, Git, `gh` autenticado como `JavierMolero12` y Docker Desktop.
- **Retraso de CloudTrail.** AWS dice que entrega los eventos **unos 5 minutos de media** después de la llamada, sin garantía. Mediciones de terceros dan una media de unos 2,5 minutos y algún caso mucho más largo. Consecuencias:
  - en la demo se rompe con antelación;
  - el script de romper **espera hasta ver los eventos** en `LookupEvents` antes de decir "listo";
  - si al escanear un evento aún no aparece, la tarjeta lo dice ("el cambio no aparece todavía en CloudTrail") en vez de inventar.
- **Historial de eventos de CloudTrail:** gratis, activo por defecto y con los **eventos de gestión** de los últimos 90 días, **por región**. `PutBucketVersioning`, `PutBucketTagging` y `AuthorizeSecurityGroupIngress` son eventos de gestión. Los eventos de datos (`DeleteObject`) **no** aparecen (sección 3.1).
- **Capa gratuita de AWS** (cuentas creadas desde el 15 de julio de 2025):
  - plan gratuito con créditos (100 USD al registrarse y hasta 100 más);
  - dura **6 meses** o hasta gastar los créditos;
  - solo da acceso a una lista de servicios.

  S3, los grupos de seguridad (EC2), IAM y el historial de CloudTrail son gratis o casi. **Comprobar al crear la cuenta** que todos están en la lista, y apuntar en el README la fecha en que acaba el plan.
- **El nombre:** en GitHub hay varios proyectos pequeños llamados *sextant* (el mayor, ~570 estrellas, es una herramienta de Rails). Ninguno trata de drift ni de Terraform. `JavierMolero12/sextant` sirve.
- **Ubicación:** hoy la carpeta `C:\Users\javi\Desktop\JaviCode\sextant` está **dentro del repositorio Git de JaviCode** (la agencia y el portfolio). Antes de construir, sextant tiene que ser **su propio repositorio**, y JaviCode no debe incluirlo. Javier decide cómo: moverlo fuera de JaviCode, o `git init` dentro y añadir `sextant/` al `.gitignore` de JaviCode.
- **Presupuesto:** una alarma de presupuesto de 1 USD en AWS desde el primer día. API de Claude de pago con poco saldo, igual que en oncall-agent.

## 7. Cómo se construye

### 7.1 Decisiones de Javier

- **AWS** y **Terraform**.
- **Python**, la **API de Claude** con el SDK oficial, el **bucle escrito a mano** y las **herramientas en un servidor MCP**, como en oncall-agent.
- Los **tres casos** de la sección 3.1, con sus tres decisiones.
- El caso "revertir" también se arregla con **un PR que añade una protección** en la CI.
- **Seguridad:**
  - el agente nunca ejecuta `apply`;
  - solo la CI aplica, con otro rol y autenticada con **OIDC**;
  - se ocultan los valores sensibles antes de mandarlos al modelo;
  - el backend abre el PR, nunca el modelo;
  - hay una lista blanca de ficheros.
- **Javier crea él mismo** la cuenta de AWS, el MFA, sus credenciales, la alarma de presupuesto, la clave de Claude y los tokens de GitHub. Claude nunca maneja credenciales: dice qué crear y con qué permisos.
- La **bancada de evaluación** va dentro del proyecto.
- Código y comentarios en inglés. README, página y respuestas del agente en español.

### 7.2 Decisiones de Claude

- **La interfaz es el informe en vivo** (maqueta A), no un chat: el drift no lo pregunta nadie, se descubre. La técnica es la de oncall-agent: FastAPI, HTML, CSS y JavaScript sin compilar, y **SSE** para los pasos en directo.
- **Se empieza un repositorio nuevo y se trae de oncall-agent pieza a pieza, a propósito.** No se comparte una librería entre los dos proyectos: sería prematuro con dos usuarios. Cada pieza traída (el bucle del agente, el cliente MCP, el cliente de GitHub, la web con SSE) se **revisa y se vuelve a explicar** antes de adaptarla. Así Javier repasa lo que ya sabe y ve qué cambia de un dominio a otro. Ese "qué cambia" es material para la charla.
- **Dos repositorios**, como oncall-agent y gitops-manifests:
  - `sextant`: el agente, la web, la bancada y los scripts;
  - `sextant-infra`: el Terraform vigilado y su CI.
- **El modelo** es configurable. Por defecto, `claude-sonnet-5-5`, el mismo que oncall-agent. La bancada puede compararlo con `claude-opus-5-5`.
- **Región:** `eu-north-1` (Estocolmo). El diseño partía de `eu-south-2` (España), pero la cuenta del plan gratuito tiene la consola fijada en `eu-north-1` y el inicio de sesión en `eu-south-2` falla (decisión de la tarea 0).

### 7.3 Arquitectura

```mermaid
flowchart LR
    tu(["Javier, en el navegador"])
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
    mcp -- "lee código e Issues" --> gh
    tu -- "Abrir Pull Request" --> web
    web -- "rama + PR" --> gh
    tu -- "revisa y fusiona" --> gh
    gh --> ci -- "apply" --> aws
```

**Un escaneo:**
1. El backend lanza el bucle con una tarea fija: *"comprueba el drift, investiga cada diferencia y registra una conclusión por cada una"*.
2. El agente llama a las herramientas. Cada paso sale en directo en el panel.
3. Por cada diferencia, llama a `record_finding` con una conclusión estructurada. El backend la valida y la pinta como tarjeta.
4. Si propone un arreglo, llama a `propose_fix`, que devuelve el diff sin escribir nada. El backend lo guarda junto a la tarjeta.
5. Un límite de pasos acota el coste del escaneo, como en oncall-agent.

### 7.4 Las herramientas (servidor MCP)

| Herramienta | En el panel | Qué hace |
|---|---|---|
| `check_drift` | Comprobar drift | Ejecuta `terraform plan -refresh-only -lock=false` con el rol de solo lectura y lee `resource_drift` del JSON del plan (`terraform show -json`). Devuelve los atributos que cambiaron, **con los valores sensibles ocultos** |
| `get_resource_events` | Buscar en CloudTrail | `LookupEvents` filtrado por recurso y ventana de tiempo. Devuelve quién (ARN e identidad), cuándo, qué API, desde dónde (consola, CLI, IP de origen) y el id del evento |
| `get_security_group_usage` | Ver a qué está conectado | Las interfaces de red que usan un grupo de seguridad. Si no hay ninguna, el riesgo es **latente**; si hay alguna con IP pública, es **inmediato**. **La escribe Javier en la fase 1** |
| `search_incidents` | Buscar incidentes | Issues de `sextant-infra` con la etiqueta `incidente` en una ventana de tiempo, con autor y fecha. **La escribe Javier en la fase 2** |
| `read_terraform_file` | Leer código | Un fichero de `sextant-infra` |
| `list_recent_commits` | Revisar historial de Git | Los últimos commits que tocaron una ruta de `sextant-infra`, para descartar que el cambio viniera del código |
| `record_finding` | Registrar conclusión | Guarda una conclusión estructurada (sección 7.5). No escribe en AWS ni en Git |
| `propose_fix` | Proponer arreglo | Comprueba el fichero propuesto (ruta en la lista blanca, `terraform fmt` y `validate`) y devuelve el diff. No escribe nada |
| `get_pull_request` | Consultar Pull Request | El estado de un PR y de su CI |
| `open_pull_request` | Abrir Pull Request | **La única que escribe.** Nunca se le ofrece al modelo. La ejecuta el backend al pulsar el botón, con la propuesta guardada |

### 7.5 Las conclusiones y el riesgo

`record_finding` recibe:
- la dirección del recurso de Terraform (`aws_security_group.web`);
- qué atributo cambió, de qué valor a qué valor;
- el **riesgo**: alto, legítimo, bajo o sin decidir;
- la **decisión**: revertir, pasar al código, informar o revisar a mano;
- la **explicación** en español;
- la lista de **pruebas**, cada una con la herramienta que la mostró y el dato concreto (por ejemplo, el id del evento de CloudTrail).

El backend comprueba dos cosas antes de pintar la tarjeta:

- **Las pruebas son reales.** Cada id de evento, usuario o Issue citado tiene que haber aparecido en algún resultado de herramienta de ese escaneo. Si no, la tarjeta se marca como "pruebas no verificadas". Es la defensa contra inventos.
- **Las reglas deterministas mandan sobre lo grave.** Un conjunto pequeño de reglas en código (por ejemplo, "puerto 22 o 3389 abierto a `0.0.0.0/0` o `::/0` = alto") fija un **riesgo mínimo**. El modelo puede subirlo, pero nunca bajarlo. Se aplican al JSON del plan, no al texto del modelo.

### 7.6 Los arreglos, el orden y la lista blanca

- **Rutas permitidas** en `sextant-infra`: los `.tf` del entorno de demo (por ejemplo `envs/demo/`) y la carpeta de protecciones (por ejemplo `guardrails/`). Nada más. Como en oncall-agent, `open_pull_request` se niega si el fichero cambió en `main` desde la propuesta, y trabaja siempre en una rama nueva.
- **`apply` es todo o nada.** **Cualquier** `apply`, venga del PR que venga, deshace **todo** el drift que no esté en el código. Si se fusiona primero el PR del caso 1, su `apply` desactivaría también el versionado legítimo del caso 2. Por eso:
  - sextant **detecta estas interacciones** y las pone en las tarjetas: *"cualquier apply desactivará el versionado de `datos` mientras no esté en el código: fusiona antes este PR"*;
  - la **CI comenta el plan completo en cada PR**, para que la persona que fusiona vea todo lo que hará el `apply`;
  - el orden de la demo es: **primero el PR del caso 2**. Su `apply` ya quita la regla SSH del caso 1 y devuelve la etiqueta del caso 3, y sextant lo cuenta así al volver a escanear. Después se fusiona el PR del caso 1, que solo añade la protección para que no vuelva a pasar.
- **La protección del caso 1** es un fichero nuevo en `guardrails/` que la CI evalúa contra el JSON del plan en cada PR. La herramienta concreta queda a criterio del constructor (sección 9).
- **Restaurar la demo (Claude).** El repositorio tiene una etiqueta Git `demo-baseline` con el estado inicial: sin protección SSH, versionado `Suspended` y `owner = equipo-a`. El script de restaurar abre un PR que devuelve `envs/demo/` y `guardrails/` a esa etiqueta. Javier lo fusiona y el `apply` de la CI deja AWS como al principio. Así hasta restaurar pasa por Git, y el ruleset de `main` no necesita excepciones.

### 7.6 bis Terraform solo ve lo que gestiona (Claude)

Es una trampa que hay que evitar al escribir el Terraform del entorno de demo, y un buen punto para la charla. **Un cambio hecho a mano solo es drift si Terraform gestiona ese atributo:**
- **Grupo de seguridad `web`:** las reglas se declaran **dentro del propio `aws_security_group`**, con `ingress = []` si no hay ninguna. Si se gestionaran con recursos sueltos (`aws_vpc_security_group_ingress_rule`), una regla nueva creada a mano **no aparecería como drift**, porque Terraform no la conoce.
- **Versionado de `datos`:** se declara un `aws_s3_bucket_versioning` con `status = "Suspended"` desde el principio. Sin ese recurso, Terraform no vigila el versionado y el caso 2 no se detectaría. `Suspended` y no `Disabled`, porque un bucket con el versionado activado ya no puede volver a `Disabled`, y restaurar sería imposible.
- **Etiquetas:** en el `tags` del `aws_s3_bucket`.

El plan de la fase 1 debe comprobar en la cuenta real que cada cambio a mano aparece en `resource_drift` (sección 10).

### 7.7 Seguridad e identidades en AWS

Todo lo de IAM se define como código en `sextant-infra/bootstrap/`. Javier lo aplica una sola vez con sus propias credenciales de administrador.

| Identidad | Quién la usa | Puede |
|---|---|---|
| `sextant-readonly` (rol) | El agente, desde el portátil, asumiéndolo desde el perfil de Javier | Leer la configuración de EC2 y S3 que hace falta, `cloudtrail:LookupEvents` y leer el objeto del state. **Nada de escritura**, ni siquiera el bloqueo del state (por eso `-lock=false`) |
| `sextant-ci-plan` (rol, OIDC) | La CI de `sextant-infra` en los PRs | Lo mismo que el anterior (con `plan -lock=false`), solo desde ese repositorio y desde PRs |
| `sextant-ci-apply` (rol, OIDC) | La CI de `sextant-infra` al hacer push a `main` | Escribir **solo** en los recursos del entorno de demo y en el state. Solo desde la rama `main` |
| Javier (administrador) | Javier, para el bootstrap y los scripts de romper | Todo. El agente no la usa nunca |

Además:
- **`main` de `sextant-infra` estará protegida** con un *ruleset* que exija PR. Sin revisión obligatoria, porque Javier trabaja solo y no podría aprobarse a sí mismo: queda documentado como limitación.
- **El token de GitHub del agente:** fine-grained, solo sobre `sextant-infra`, con *Contents* y *Pull requests* de escritura e *Issues* de lectura. Tiene la misma limitación que en oncall-agent (actúa como Javier), documentada con la mejora de producción: una GitHub App.
- **Secretos:** `.env` local ignorado por Git y `.env.example` con los nombres. La CI no guarda claves de AWS: usa OIDC.
- **Valores sensibles:** `check_drift` oculta cualquier valor que el JSON del plan marque como sensible, y el contenido completo del state nunca se envía al modelo.

### 7.8 La bancada de evaluación

- **Casos en ficheros** (por ejemplo `bench/cases/*.yaml`): qué se rompe, y qué recurso, riesgo y decisión se esperan.
- **Modo en vivo:**
  1. rompe todos los casos a la vez;
  2. espera a que los eventos aparezcan en CloudTrail;
  3. lanza el agente N veces sobre ese estado;
  4. restaura.
- **Modo grabado:** guarda las respuestas reales de las herramientas de un escaneo y las reproduce después. Así se prueba un cambio de prompt o de modelo **sin AWS y por unos céntimos**. Es la parte que más se parece a cómo se evalúa un agente en una empresa.
- **Puntuación por caso:** recurso correcto, riesgo correcto, decisión correcta, pruebas verificadas (ninguna inventada) y arreglo válido. **Por escaneo:** pasos, segundos, tokens y coste.
- **Informe:** una tabla en Markdown o HTML con el acierto por caso y por modelo, y el coste medio. Es la frase para la charla: *"acierta X de Y, a Z céntimos el escaneo, y lo compruebo cada vez que cambio el prompt"*.

### 7.9 Tests

Como en oncall-agent, ningún test necesita AWS, GitHub ni la API de Claude:
- **AWS:** respuestas simuladas, por ejemplo con el `Stubber` de botocore;
- **Terraform:** un ejecutor falso que devuelve JSON de plan guardado;
- **GitHub:** un doble en memoria;
- **el modelo:** un doble con guion.

El modo grabado de la bancada no sustituye a los tests: mide la calidad del agente, no si el código funciona.

## 8. Fases

0. **Preparación (Javier).**
   - Cuenta de AWS con MFA en la raíz y su propio usuario administrador, alarma de presupuesto de 1 USD y comprobación de la lista de servicios del plan gratuito.
   - Repositorios `sextant` y `sextant-infra`. sextant sale del repositorio de JaviCode.
   - Clave de Claude y token de GitHub.
1. **Fase 1: el caso 1 de principio a fin.**
   - Bootstrap: state remoto, roles, OIDC y budget como código.
   - El entorno de demo: el grupo de seguridad `web` y el bucket `datos`.
   - La CI de `sextant-infra`: fmt, validate, plan comentado en el PR, protecciones y `apply` en `main`.
   - Las herramientas de lectura, el bucle, la página con su tarjeta y sus pasos, el PR con la protección y la vigilancia tras el merge.
   - El script de romper y restaurar el caso 1.
   - Javier escribe `get_security_group_usage`.
2. **Fase 2: los casos 2 y 3 y la bancada.**
   - La Issue de incidente y la detección de interacciones entre arreglos (sección 7.6).
   - Los scripts de romper y restaurar de los casos 2 y 3.
   - La bancada en vivo y en modo grabado, con comparación de modelos.
   - Javier escribe `search_incidents`.
   - *Idea (2026-12-03, tras el ensayo 2), sin compromiso:* **autofusión por política fija y aviso a una persona en lo demás.** El modelo sigue sin fusionar nunca (sección 4). Lo decide un comprobador determinista del backend, y solo fusiona si se cumple todo esto:
     - el PR lo abrió sextant;
     - solo toca ficheros de la lista blanca, como `guardrails/`;
     - la CI está en verde con «Protecciones: OK»;
     - el plan es «No changes».
     
     Lo demás manda un aviso (Slack, Teams o correo) con el resumen, el riesgo, el plan y el enlace, y fusiona una persona. Los motivos:
     - Fusionar en `main` dispara el `apply`, así que quien fusiona cambia AWS.
     - El agente lee texto que no controlamos, y eso abre la puerta a la inyección de instrucciones.
     - Revertir un arreglo manual legítimo puede tumbar el servicio.
     - Para fusionar, el token necesitaría escribir en `main`.
     
     El PR del caso 1 no se autofusionaría: su `apply` quita la regla de AWS.
3. **Fase 3: pulido para la candidatura.**
   - README con capturas y los resultados de la bancada.
   - Guion de la demo con ensayos cronometrados, como en oncall-agent.
   - Documento de preguntas de entrevista.
   - Si da tiempo, el informe nocturno en una Issue (la opción C).
   - Entrada en el portfolio.

## 9. A criterio del constructor

- La estructura de carpetas y módulos de los dos repositorios.
- **La herramienta de las protecciones** de `guardrails/`: políticas propias de Checkov, OPA/conftest, o un comprobador pequeño en Python sobre el JSON del plan. Que se pueda explicar en una frase. Si es Python, puede compartir las reglas deterministas de la sección 7.5: las mismas reglas que **clasifican** el riesgo **bloquean** el fallo en la CI. Es un buen argumento para la charla.
- El texto del *system prompt*, respetando: español, pruebas para todo, decir cuándo no lo sabe y no proponer cambios fuera de la lista blanca.
- Cómo se asume el rol `sextant-readonly` desde el portátil (perfil de AWS con `role_arn` o asunción desde el código).
- Los valores concretos de cada caso (nombres de recursos y texto de la Issue), comprobados en la cuenta real.
- Si los scripts de romper usan boto3 o la CLI de AWS.
- Cómo se detectan las interacciones entre arreglos: por ejemplo, comparando qué atributos revierte cada `apply` en el JSON del plan.
- El límite de pasos por escaneo.

## 10. Para comprobar en la cuenta real antes de dar por buena cada fase

- Que `PutBucketVersioning`, `PutBucketTagging` y `AuthorizeSecurityGroupIngress` aparecen en el historial de eventos de la región elegida, y cuánto tardan.
- Que `terraform plan -refresh-only -lock=false` funciona con el rol de solo lectura y el state en S3.
- Que el `resource_drift` del JSON del plan muestra los tres cambios tal y como se esperan.
- Que el plan gratuito permite todos los servicios usados en la región elegida.
- Que restaurar (el PR a `demo-baseline` y su `apply`) devuelve la cuenta y el repositorio al estado inicial, **incluido borrar la protección del caso 1** y volver a `Suspended`. Si la protección se quedara, el siguiente ensayo no tendría PR que proponer.
- Que los scripts de romper del caso 2 crean la Issue de incidente con las credenciales de GitHub de Javier (`gh`), no con el token del agente, que solo lee Issues.

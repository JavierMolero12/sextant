# Proyecto: sextant — un agente de IA que detecta y explica el drift de infraestructura en AWS

## Quién soy y para qué es
Soy Javier. Preparo mi candidatura a la vacante **AI & Platform Engineer** de AstroKube, que
construye agentes de IA especialistas (platform engineering, release, SRE, seguridad, FinOps)
para operar plataformas cloud native. En el proceso hay una charla técnica sobre algo que haya
construido, revisada por ingenieros.

Ya tengo **oncall-agent** (C:\Users\javi\Desktop\JaviCode\oncall-agent): un agente de guardia
para Kubernetes con GitOps. sextant es el segundo agente y debe demostrar que **el mismo patrón
sirve en otro dominio**: la nube con Terraform. Antes de nada, lee su README.md y
docs/superpowers/specs/2026-11-04-oncall-agent-design.md para entender el patrón y el estilo.

## Condición principal (no negociable)
Tengo que **entender y poder defender cada pieza** ante dos ingenieros. Por eso:
- Se construye **por piezas pequeñas**, y me explicas cada una antes de seguir.
- **Yo escribo una herramienta por fase** siguiendo el patrón de las tuyas, y tú la revisas
  conmigo.
- Una pieza solo está terminada cuando **yo la explico con mis palabras**: qué hace, por qué es
  así y qué pasaría si fallara.
- Nada de frameworks de agentes "mágicos": el bucle del agente va escrito a mano, como en
  oncall-agent.
- No delegues piezas en subagentes que las construyan sin mí.

## Qué hace sextant
1. Ejecuta `terraform plan -refresh-only` y lee el JSON del plan (`resource_drift`) para ver qué
   recursos reales de AWS ya no coinciden con el código.
2. Busca en **CloudTrail** quién hizo el cambio, cuándo y desde dónde (consola, CLI…).
3. **Clasifica el riesgo**: reglas deterministas para lo grave y el modelo para el resto.
4. **Decide una dirección** y la explica con pruebas:
   - A) revertir la nube al código (el cambio era un error o un peligro);
   - B) pasar el cambio al código (era legítimo y un `apply` lo desharía).
5. Propone el arreglo como diff. **Una persona** decide si se abre el Pull Request y lo fusiona.
   El `apply` lo hace después la CI, nunca el agente.

## Ya decidido
- **AWS** y **Terraform** (el código sería casi idéntico con OpenTofu).
- **Python**, la **API de Claude** con el SDK oficial de Anthropic y las **herramientas en un
  servidor MCP**, como en oncall-agent. Usa el modelo más capaz disponible y que sea configurable.
- **Tres casos para la demo**, solo con recursos gratuitos:
  1. Puerto 22 abierto a 0.0.0.0/0 en un grupo de seguridad → riesgo alto → **revertir**.
  2. Versionado activado a mano en un bucket S3 tras un "borrado accidental" → legítimo →
     **pasarlo al código**.
  3. Una etiqueta cambiada (owner) → riesgo bajo → **informar sin alarmas**.
- Una **bancada de evaluación** dentro del proyecto: cada caso se rompe solo, se lanza el agente
  y se puntúa (causa correcta, dirección correcta, riesgo correcto, pasos, tiempo, coste).
- Repositorio público `JavierMolero12/sextant` en `C:\Users\javi\Desktop\JaviCode\sextant`.
- Código y comentarios en inglés. README, interfaz y respuestas del agente en español.

## Seguridad (lo que más debe lucirse)
- El agente **nunca ejecuta `apply`** ni tiene permisos de escritura en AWS. Usa un rol de IAM de
  solo lectura (más lectura del state).
- El `apply` lo hace la CI tras el merge, con **otro rol**, y GitHub Actions se autentica con
  **OIDC** (sin claves guardadas).
- **El state y el plan pueden contener secretos:** oculta los valores sensibles antes de
  enviarlos al modelo.
- El backend abre el PR, nunca el modelo. Solo puede tocar una lista blanca de ficheros.
- **Yo creo la cuenta de AWS, el MFA, las claves y la alarma de presupuesto (1 €).** Tú nunca
  manejas credenciales: dime qué crear y con qué permisos.

## Entorno
Windows 10 con 16 GB de RAM, PowerShell, Python 3.13, Git, gh CLI y Docker Desktop. Todos los
comandos para PowerShell.

## Anti-objetivos (fracasaría aunque funcione si…)
- No soy capaz de explicarlo.
- El agente cambia la nube por su cuenta o se salta Git.
- Se inventa una causa sin pruebas: si no las tiene, debe decirlo.
- La demo es frágil o depende de la suerte.
- Me genera gasto en AWS sin avisar.

## Comprueba antes de decidir (no lo des por hecho)
- Las condiciones actuales de la capa gratuita de AWS para cuentas nuevas.
- **Cuánto tarda CloudTrail en mostrar un evento** (suele tardar varios minutos) y cómo afecta a
  la demo. Por ejemplo: romper con antelación o tener un plan B.
- Si ya existe un proyecto conocido llamado "sextant" en GitHub.
- Qué es mejor para la interfaz: un chat web como oncall-agent, una CLI más comentarios en el PR,
  o un informe programado en GitHub Actions. Propónmelo con pros y contras.
- Si reutilizar código de oncall-agent (copiarlo o compartir un núcleo) o empezar limpio.

## Cómo trabajamos
1. **Primero el diseño, sin código.** Hazme las preguntas que necesites, de una en una. Después
   escribe el documento de diseño en docs/superpowers/specs/ (intención, demo, objetivos, fuera
   de alcance, anti-objetivos, decisiones mías y tuyas separadas, fases) y espera mi aprobación.
2. Después el **plan de implementación por tareas pequeñas**, cada una con sus tests (que no
   necesiten AWS ni la API de Claude: usa dobles, como en oncall-agent).
3. Fases propuestas (ajústalas en el diseño):
   - Fase 1: el caso 1 de principio a fin.
   - Fase 2: los casos 2 y 3 y la bancada de evaluación.
   - Fase 3: CI con OIDC, ejecución programada, README con capturas y preguntas de entrevista.

No escribas código hasta que haya aprobado el diseño.

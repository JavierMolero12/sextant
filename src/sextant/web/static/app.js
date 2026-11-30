// The drift report page: no framework and no build step. It talks to the routes in web/app.py.
// Open it with ?demo=1 to see the look with made-up data and no backend.
"use strict";

const RISK_ORDER = ["alto", "sin_decidir", "legitimo", "bajo"];
const RISK_LABEL = {
  alto: "RIESGO ALTO",
  sin_decidir: "SIN DECIDIR",
  legitimo: "LEGÍTIMO",
  bajo: "RIESGO BAJO",
};
const DECISION_LABEL = {
  revertir: "Revertir",
  pasar_al_codigo: "Pasar al código",
  informar: "Informar",
  revisar_a_mano: "Revisar a mano",
};
// How each stage of the follow-up shows up: [title, tone].
const FOLLOW_STAGE = {
  waiting_merge: ["Esperando aprobación", ""],
  merged: ["PR fusionado", "good"],
  applied: ["Aplicado en AWS", "good"],
  apply_failed: ["Fallo al aplicar", "bad"],
  resolved: ["Drift resuelto", "good"],
  closed: ["PR cerrado sin fusionar", "warn"],
  timeout: ["Tiempo agotado", "bad"],
  error: ["Vigilancia detenida", "bad"],
};
const SERVER_DOWN = "No puedo hablar con el servidor de sextant. ¿Sigue arrancado?";
const CUT_OFF = "El escaneo se ha cortado antes de terminar. Mira la terminal donde arrancaste el servidor.";
const TICK_MS = 30000;

const $ = (id) => document.getElementById(id);
const scanButton = $("scan-button");
const alertBox = $("alert");
const countsBar = $("counts");
const summaryBox = $("summary");
const cardsBox = $("cards");
const emptyNote = $("empty");
const stepsList = $("steps-list");
const stepsEmpty = $("steps-empty");

// Everything the page shows comes from this state; render() paints it.
const state = {
  cards: [], // {finding, proposal, pr, prError, opening, follow: [{stage, message}], source}
  proposalsById: new Map(),
  steps: new Map(), // index -> {title, summary, ok, done, node}
  scanning: false,
  scanned: false, // a scan has finished at least once on this page
  lastScanAt: null,
};

// -- small helpers --------------------------------------------------------------------------

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// FastAPI sends errors as {"detail": "..."} with the Spanish message.
async function problem(response) {
  try {
    const body = await response.json();
    if (typeof body.detail === "string") return body.detail;
  } catch {
    // not JSON: fall through to the generic message
  }
  return `El servidor ha respondido con un error (${response.status}). Mira la terminal donde lo arrancaste.`;
}

function showAlert(message) {
  alertBox.textContent = message;
  alertBox.hidden = false;
}

function hideAlert() {
  alertBox.hidden = true;
}

// -- the agent's text: **bold**, `code` and "-" lists ---------------------------------------
// Built from DOM nodes with textContent, never innerHTML: nothing the model writes can run as HTML.

function renderText(text) {
  const fragment = document.createDocumentFragment();
  let paragraph = null;
  let list = null;
  for (const line of text.split("\n")) {
    const item = line.match(/^\s*[-*•]\s+(.*)$/);
    const heading = line.match(/^#{1,6}\s+(.*)$/);
    if (item) {
      paragraph = null;
      if (!list) fragment.append((list = el("ul")));
      const entry = el("li");
      inline(entry, item[1]);
      list.append(entry);
    } else if (!line.trim()) {
      paragraph = list = null;
    } else if (heading) {
      paragraph = list = null;
      const bold = el("b");
      inline(bold, heading[1]);
      const title = el("p");
      title.append(bold);
      fragment.append(title);
    } else {
      list = null;
      if (paragraph) paragraph.append(el("br"));
      else fragment.append((paragraph = el("p")));
      inline(paragraph, line);
    }
  }
  return fragment;
}

// One pass over the line: `code` is taken as it is, **bold** may contain `code`. A marker with
// no partner stays as plain text.
function inline(parent, text) {
  let plain = "";
  const flush = () => {
    if (plain) parent.append(plain); // a string becomes a text node, never HTML
    plain = "";
  };
  let i = 0;
  while (i < text.length) {
    if (text[i] === "`") {
      const end = text.indexOf("`", i + 1);
      if (end > i + 1) {
        flush();
        parent.append(el("code", null, text.slice(i + 1, end)));
        i = end + 1;
        continue;
      }
    } else if (text.startsWith("**", i)) {
      const end = closingBold(text, i + 2);
      if (end > i + 2) {
        flush();
        const bold = el("b");
        inline(bold, text.slice(i + 2, end));
        parent.append(bold);
        i = end + 2;
        continue;
      }
    }
    plain += text[i];
    i += 1;
  }
  flush();
}

// Where the "**" that closes a bold run starts, skipping `code` inside it; -1 if there is none.
function closingBold(text, from) {
  let i = from;
  while (i < text.length) {
    if (text[i] === "`") {
      const end = text.indexOf("`", i + 1);
      i = end === -1 ? i + 1 : end + 1;
    } else if (text.startsWith("**", i)) {
      return i;
    } else {
      i += 1;
    }
  }
  return -1;
}

// -- SSE from a POST ------------------------------------------------------------------------
// EventSource only does GET, so the scan (a POST) is read by hand: blocks of "event: name" and
// "data: {json}" lines separated by a blank line.

async function* readEvents(response) {
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  let held = ""; // a trailing "\r" waits for the next chunk: it may be half of a "\r\n"
  while (true) {
    const { value, done } = await reader.read();
    if (done) {
      buffer = (buffer + held).replace(/\r\n?/g, "\n");
      const last = parseEvent(buffer); // a stream that ends without a blank line
      if (last) yield last;
      return;
    }
    const text = held + value;
    held = text.endsWith("\r") ? "\r" : "";
    buffer += text.slice(0, text.length - held.length);
    buffer = buffer.replace(/\r\n?/g, "\n"); // the whole buffer, not each chunk
    let end;
    while ((end = buffer.indexOf("\n\n")) !== -1) {
      const event = parseEvent(buffer.slice(0, end));
      buffer = buffer.slice(end + 2);
      if (event) yield event;
    }
  }
}

function parseEvent(block) {
  let name = "message";
  const data = [];
  for (const line of block.split("\n")) {
    if (line.startsWith("event:")) name = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
  }
  if (!data.length) return null;
  try {
    return [name, JSON.parse(data.join("\n"))];
  } catch {
    return null; // a bad event is skipped; the rest of the scan still counts
  }
}

// -- header ---------------------------------------------------------------------------------

async function loadInfo() {
  try {
    const response = await fetch("/api/info");
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    showInfo(await response.json());
  } catch {
    showInfo({ account_hint: null, region: null });
  }
}

function showInfo(info) {
  $("account").textContent = info.account_hint ? `cuenta …${info.account_hint}` : "cuenta desconocida";
  $("region").textContent = info.region || "";
}

function ago(date) {
  const seconds = Math.max(0, Math.round((Date.now() - date.getTime()) / 1000));
  if (seconds < 10) return "hace unos segundos";
  if (seconds < 60) return `hace ${seconds} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `hace ${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `hace ${hours} h`;
  return `hace ${Math.floor(hours / 24)} d`;
}

function renderLastScan() {
  const when = state.lastScanAt ? ago(state.lastScanAt) : "aún no";
  $("last-scan").textContent = `Último escaneo: ${when}`;
}

// -- cards ----------------------------------------------------------------------------------

function sortedCards() {
  const rank = (card) => {
    const index = RISK_ORDER.indexOf(card.finding.risk);
    return index === -1 ? RISK_ORDER.length : index;
  };
  // Array.sort is stable, so cards of the same risk keep the order they arrived in.
  return [...state.cards].sort((a, b) => rank(a) - rank(b));
}

function renderCounts() {
  const total = state.cards.length;
  const count = (risk) => state.cards.filter((c) => c.finding.risk === risk).length;
  countsBar.replaceChildren();
  if (!state.scanned && total === 0) return;
  const pill = (text, risk) => countsBar.append(el("span", `pill${risk ? ` ${risk}` : ""}`, text));
  pill(`${total} ${total === 1 ? "diferencia" : "diferencias"}`);
  pill(`${count("alto")} riesgo alto`, "alto");
  if (count("sin_decidir")) pill(`${count("sin_decidir")} sin decidir`, "sin_decidir");
  pill(`${count("legitimo")} ${count("legitimo") === 1 ? "legítima" : "legítimas"}`, "legitimo");
  pill(`${count("bajo")} riesgo bajo`);
}

function renderDiff(diff) {
  const pre = el("pre", "diff");
  for (const line of diff.replace(/\n$/, "").split("\n")) {
    let kind = "";
    if (line.startsWith("+++") || line.startsWith("---")) kind = "file";
    else if (line.startsWith("+")) kind = "add";
    else if (line.startsWith("-")) kind = "del";
    else if (line.startsWith("@@")) kind = "hunk";
    pre.append(el("span", kind, line || " "));
  }
  return pre;
}

function renderEvidence(evidence) {
  const list = el("ul", "evidence");
  for (const item of evidence) {
    const row = el("li");
    row.append(el("span", "tool", item.tool || "herramienta"), item.detail || "");
    if (item.ref) row.append(" ", el("code", null, item.ref));
    list.append(row);
  }
  return list;
}

// The follow list is created once per card and updated in place: rebuilding it on every event
// would drop the focus and the screen reader would not announce the new stage (aria-live).
function syncFollow(card) {
  if (!card.followList) {
    card.followList = el("ul", "follow");
    card.followList.setAttribute("aria-live", "polite");
    card.followRows = new Map();
  }
  for (const step of card.follow) {
    const [title, tone] = FOLLOW_STAGE[step.stage] || [step.stage, ""];
    let row = card.followRows.get(step.stage);
    if (!row) {
      row = { node: el("li", tone), text: el("span") };
      row.node.append(el("span", "dot"), row.text);
      card.followRows.set(step.stage, row);
      card.followList.append(row.node);
    }
    row.text.replaceChildren(el("span", "stage", `${title}. `), step.message || "");
  }
  return card.followList;
}

function renderProposal(card) {
  const { proposal } = card;
  const box = el("div", "proposal");
  const title = el("p", "proposal-title");
  title.append(el("b", null, "Propuesta: "), proposal.title, " · ");
  title.append(el("code", null, proposal.file_path));
  box.append(title, renderDiff(proposal.diff));
  if (card.pr) {
    // Only ever link to GitHub, whatever the server says.
    if (String(card.pr.url ?? "").startsWith("https://github.com/")) {
      const link = el("a", "pr-link", `Ver PR #${card.pr.number} en GitHub`);
      link.href = card.pr.url;
      link.target = "_blank";
      link.rel = "noopener";
      box.append(link);
    } else {
      box.append(el("span", "tag", `PR #${card.pr.number} abierto`));
    }
  } else {
    const button = el("button", "btn", card.opening ? "Abriendo Pull Request…" : "Abrir Pull Request");
    button.type = "button";
    button.disabled = card.opening || state.scanning;
    button.addEventListener("click", () => openPullRequest(card));
    box.append(button);
  }
  if (card.prError) box.append(el("p", "pr-error", card.prError));
  if (card.follow.length) box.append(syncFollow(card));
  return box;
}

// A card is rebuilt only when what it shows changes. The follow list is not part of that: it is
// updated in place, so a follow event does not touch the card's button or link.
function renderCard(card) {
  const sig = JSON.stringify([card.proposal?.id, card.pr, card.prError, card.opening, state.scanning]);
  if (card.node && card.sig === sig) {
    if (card.follow.length) {
      const list = syncFollow(card);
      // The first stage can arrive after the card was built without a list: attach it now.
      if (!list.parentNode) card.node.querySelector(".proposal")?.append(list);
    }
    return card.node;
  }
  card.sig = sig;
  card.node = buildCard(card);
  return card.node;
}

function buildCard(card) {
  const { finding } = card;
  const node = el("article", `card ${finding.risk}`);
  const head = el("div", "card-head");
  const label = RISK_LABEL[finding.risk] || String(finding.risk).toUpperCase();
  const decision = DECISION_LABEL[finding.decision] || finding.decision;
  head.append(el("span", "tag", `${label} · ${decision}`), el("code", null, finding.address));
  node.append(head);

  const change = el("p", "change");
  change.append(el("code", null, finding.attribute), ": ", el("code", null, finding.before));
  change.append(el("span", "arrow", "→"), el("code", null, finding.after));
  node.append(change, el("p", "explanation", finding.explanation));

  if (finding.evidence && finding.evidence.length) node.append(renderEvidence(finding.evidence));
  if (finding.verified === false) {
    node.append(el("p", "warning", "Pruebas no verificadas: revisa los pasos"));
  }
  if (finding.rule_note) {
    const note = el("p", "rule-note");
    // The backend's note already starts with "Regla fija:"; add it only if it is missing.
    const text = /^regla fija/i.test(finding.rule_note) ? finding.rule_note : `Regla fija: ${finding.rule_note}`;
    note.append(el("b", null, text));
    node.append(note);
  }
  if (card.proposal) node.append(renderProposal(card));
  return node;
}

function renderCleanCard() {
  const node = el("article", "card clean");
  const head = el("div", "card-head");
  head.append(el("span", "tag", "AWS coincide con el código"));
  node.append(head, el("p", "explanation", "No he encontrado diferencias entre la infraestructura real y Terraform."));
  return node;
}

function render() {
  renderCounts();
  const nodes = sortedCards().map(renderCard);
  if (state.scanned && state.cards.length === 0) nodes.push(renderCleanCard());
  // Only move a node that is out of place: replaceChildren would take the focus away from it.
  nodes.forEach((node, i) => {
    if (cardsBox.children[i] !== node) cardsBox.insertBefore(node, cardsBox.children[i] || null);
  });
  while (cardsBox.children.length > nodes.length) cardsBox.lastElementChild.remove();
  emptyNote.hidden = state.scanning || state.scanned || state.cards.length > 0;
  scanButton.disabled = state.scanning;
  scanButton.textContent = state.scanning ? "Escaneando…" : "Escanear ahora";
}

// -- linking findings and proposals ---------------------------------------------------------
// fix_proposed can arrive before or after its finding. A finding is linked by proposal_id, or,
// failing that, by address; a proposal belongs to one card only. By address, only revertir and
// pasar_al_codigo findings can take one, so a tag change on the same resource gets no diff.

function linkProposals() {
  const taken = new Set(state.cards.filter((c) => c.proposal).map((c) => c.proposal.id));
  for (const card of state.cards) {
    if (card.proposal) continue;
    const { proposal_id: id, address, decision } = card.finding;
    let found = id ? state.proposalsById.get(id) : undefined;
    // The model may record the finding before it calls propose_fix: fall back to the address.
    if (!found && !id && (decision === "pasar_al_codigo" || decision === "revertir")) {
      found = [...state.proposalsById.values()].reverse().find((p) => p.address === address && !taken.has(p.id));
    }
    if (found && !taken.has(found.id)) {
      card.proposal = found;
      taken.add(found.id);
    }
  }
}

// -- steps panel ----------------------------------------------------------------------------

function renderStep(step) {
  step.node.className = step.done ? (step.ok ? "good" : "bad") : "running";
  step.node.replaceChildren(
    el("div", "step-title", step.title),
    el("div", "step-result", step.done ? step.summary : "…"),
  );
}

function stepFor(index, title) {
  let step = state.steps.get(index);
  if (!step) {
    step = { title, summary: "", ok: true, done: false, node: el("li") };
    state.steps.set(index, step);
    stepsList.append(step.node);
    stepsEmpty.hidden = true;
  }
  return step;
}

// -- events from the scan -------------------------------------------------------------------

function onScanEvent(name, data) {
  switch (name) {
    case "step_started": {
      const step = stepFor(data.index, data.title);
      renderStep(step);
      break;
    }
    case "step_finished": {
      const step = stepFor(data.index, data.title);
      Object.assign(step, { title: data.title, summary: data.summary, ok: data.ok, done: true });
      renderStep(step);
      break;
    }
    case "finding":
      state.cards.push({ finding: data, proposal: null, pr: null, prError: "", opening: false, follow: [], source: null });
      linkProposals();
      render();
      break;
    case "fix_proposed":
      state.proposalsById.set(data.id, data);
      linkProposals();
      render();
      break;
    case "scan_finished":
      state.scanned = true;
      state.lastScanAt = new Date(data.finished_at);
      if (Number.isNaN(state.lastScanAt.getTime())) state.lastScanAt = new Date();
      if (data.text) {
        $("summary-text").replaceChildren(renderText(data.text));
        summaryBox.hidden = false;
      }
      renderLastScan();
      render();
      break;
    case "error":
      showAlert(data.message);
      break;
  }
}

function resetReport() {
  for (const card of state.cards) card.source?.close();
  state.cards = [];
  state.proposalsById.clear();
  state.steps.clear();
  state.scanned = false;
  stepsList.replaceChildren();
  stepsEmpty.hidden = false;
  summaryBox.hidden = true;
  $("summary-text").replaceChildren();
  hideAlert();
}

async function scan() {
  if (state.scanning) return;
  if (DEMO) return playDemo(DEMO_PACE_MS);
  state.scanning = true;
  render();
  let finished = false;
  try {
    const response = await fetch("/api/scan", { method: "POST" });
    const isStream = (response.headers.get("content-type") || "").startsWith("text/event-stream");
    if (!response.ok || !isStream) {
      showAlert(await problem(response)); // e.g. 409: a scan is already running; keep the report
      return;
    }
    resetReport();
    render();
    for await (const [name, data] of readEvents(response)) {
      if (name === "scan_finished") finished = true;
      onScanEvent(name, data);
    }
    if (!finished && alertBox.hidden) showAlert(CUT_OFF);
  } catch {
    showAlert(SERVER_DOWN);
  } finally {
    state.scanning = false;
    render();
  }
}

// -- the pull request and its follow-up -----------------------------------------------------

async function openPullRequest(card) {
  card.opening = true;
  card.prError = "";
  render();
  try {
    const response = await fetch(`/api/proposals/${encodeURIComponent(card.proposal.id)}/pull-request`, {
      method: "POST",
    });
    if (!response.ok) {
      const message = await problem(response); // shown in the card; the button can be tried again
      if (state.cards.includes(card)) card.prError = message;
      return;
    }
    const pr = await response.json();
    if (!state.cards.includes(card)) return; // a new scan replaced this report meanwhile
    card.pr = pr;
    followPullRequest(card);
  } catch {
    if (state.cards.includes(card)) card.prError = SERVER_DOWN;
  } finally {
    card.opening = false;
    render();
  }
}

function addFollowStage(card, stage, message) {
  const known = card.follow.find((s) => s.stage === stage);
  if (known) known.message = message; // a repeated stage updates its line instead of adding one
  else card.follow.push({ stage, message });
}

// EventSource is the browser's own SSE client (GET only). When the follow-up ends the page closes
// it; otherwise the browser would reconnect and the server would start watching all over again.
function followPullRequest(card) {
  const query = new URLSearchParams({ address: card.proposal.address });
  const source = new EventSource(`/api/pull-requests/${card.pr.number}/follow?${query}`);
  card.source = source;
  let ended = false;
  const stop = () => {
    ended = true;
    source.close();
    card.source = null;
  };
  source.addEventListener("follow", (event) => {
    let update;
    try {
      update = JSON.parse(event.data);
    } catch {
      return;
    }
    addFollowStage(card, update.stage, update.message);
    if (update.done) stop();
    render();
  });
  source.onerror = () => {
    if (ended) return;
    stop(); // never let the browser reconnect: that would restart the watch
    addFollowStage(card, "error", "He perdido la conexión con el servidor y he dejado de vigilar el PR.");
    render();
  };
}


// -- demo mode (?demo=1): the three cases of the design (spec 3.1), no backend --------------

const DEMO = new URLSearchParams(location.search).get("demo") === "1";
const DEMO_PACE_MS = 450;

const SG_FILE = "guardrails/no-ssh-from-internet.yaml";
const SG_DIFF = [
  "--- /dev/null",
  `+++ b/${SG_FILE}`,
  "@@ -0,0 +1,5 @@",
  "+id: no-ssh-from-internet",
  "+kind: deny_security_group_ingress",
  "+ports: [22]",
  '+cidrs: ["0.0.0.0/0", "::/0"]',
  "+message: No se permite abrir el puerto 22 (SSH) a todo Internet. Usa una IP concreta o un bastión.",
  "",
].join("\n");

const S3_DIFF = [
  "--- a/envs/demo/main.tf",
  "+++ b/envs/demo/main.tf",
  "@@ -12,5 +12,5 @@",
  ' resource "aws_s3_bucket_versioning" "datos" {',
  "   bucket = aws_s3_bucket.datos.id",
  "   versioning_configuration {",
  '-    status = "Suspended"',
  '+    status = "Enabled"',
  "   }",
  "",
].join("\n");

const demoStep = (index, title, summary) => [
  ["step_started", { index, title }],
  ["step_finished", { index, title, ok: true, summary }],
];

const DEMO_EVENTS = [
  ...demoStep(1, "Comprobar drift", "3 diferencias en 2 recursos"),
  ...demoStep(2, "Buscar en CloudTrail", "AuthorizeSecurityGroupIngress, demo-user, 10:42"),
  ...demoStep(3, "Ver a qué está conectado", "sg-0a1b2c3d4e5f60718: 0 interfaces de red"),
  ...demoStep(4, "Buscar en CloudTrail", "PutBucketVersioning y PutBucketTagging, ambos de javier"),
  ...demoStep(5, "Buscar incidentes", "Issue #7 «Borrado accidental en el bucket datos», de javier, 09:12"),
  ...demoStep(6, "Revisar historial de Git", "envs/demo/main.tf: status = Suspended desde el primer commit"),
  ...demoStep(7, "Proponer arreglo", `${SG_FILE} (fichero nuevo)`),
  [
    "fix_proposed",
    {
      id: "demo-sg",
      address: "aws_security_group.web",
      file_path: SG_FILE,
      title: "Rechazar SSH abierto a Internet",
      explanation: "Protección en la CI: ningún grupo de seguridad puede abrir el 22 a todo Internet.",
      diff: SG_DIFF,
      is_new_file: true,
    },
  ],
  ...demoStep(8, "Registrar conclusión", "aws_security_group.web: riesgo alto, revertir"),
  [
    "finding",
    {
      address: "aws_security_group.web",
      attribute: "ingress",
      before: "(sin esta regla)",
      after: "nueva regla TCP 22 desde 0.0.0.0/0",
      risk: "alto",
      decision: "revertir",
      explanation:
        "Alguien abrió SSH a todo Internet desde la consola y el código no tiene esa regla. El grupo no está conectado a ninguna máquina: riesgo latente, aún sin exposición. El siguiente apply la quita; la protección propuesta impide que se repita.",
      evidence: [
        {
          tool: "get_resource_events",
          detail: "AuthorizeSecurityGroupIngress por demo-user, desde la consola, 10:42 (evento 6f1c2e9a-3b7d-4c55-9a1e-0d2f8b7c1e44)",
          ref: "6f1c2e9a-3b7d-4c55-9a1e-0d2f8b7c1e44",
        },
        {
          tool: "get_security_group_usage",
          detail: "El grupo no está conectado a ninguna interfaz de red",
          ref: "sg-0a1b2c3d4e5f60718",
        },
      ],
      verified: true,
      rule_note: "Regla fija: puerto 22 abierto a 0.0.0.0/0",
      proposal_id: "demo-sg",
    },
  ],
  ...demoStep(9, "Proponer arreglo", "envs/demo/main.tf: status Suspended → Enabled"),
  [
    "fix_proposed",
    {
      id: "demo-s3",
      address: "aws_s3_bucket_versioning.datos",
      file_path: "envs/demo/main.tf",
      title: "Versionado del bucket datos activado en el código",
      explanation:
        "Cambia status a Enabled para que el siguiente apply no deshaga el cambio. Fusiona este PR antes que cualquier otro: mientras no esté en el código, cualquier apply desharía el cambio.",
      diff: S3_DIFF,
      is_new_file: false,
    },
  ],
  ...demoStep(10, "Registrar conclusión", "aws_s3_bucket_versioning.datos: legítimo, pasar al código"),
  [
    "finding",
    {
      address: "aws_s3_bucket_versioning.datos",
      attribute: "versioning_configuration.status",
      before: "Suspended",
      after: "Enabled",
      risk: "legitimo",
      decision: "pasar_al_codigo",
      explanation:
        "javier activó el versionado a mano justo después de abrir una Issue de incidente por un borrado accidental. Es un cambio de urgencia que conviene conservar. Fusiona este PR primero: cualquier apply anterior lo desharía.",
      evidence: [
        {
          tool: "get_resource_events",
          detail: "PutBucketVersioning por javier, desde la consola, 09:15",
          ref: "PutBucketVersioning",
        },
        {
          tool: "search_incidents",
          detail: "Issue «Borrado accidental en el bucket datos», etiqueta incidente, abierta por javier a las 09:12",
          ref: "7",
        },
      ],
      verified: true,
      proposal_id: "demo-s3",
    },
  ],
  ...demoStep(11, "Registrar conclusión", "aws_s3_bucket.datos: riesgo bajo, informar"),
  [
    "finding",
    {
      address: "aws_s3_bucket.datos",
      attribute: "tags.owner",
      before: "equipo-a",
      after: "equipo-b",
      risk: "bajo",
      decision: "informar",
      explanation:
        "Etiqueta owner cambiada a mano. Sin impacto en seguridad ni coste. No propongo cambios: el próximo apply devolverá la etiqueta a su valor del código (equipo-a).",
      evidence: [
        {
          tool: "get_resource_events",
          detail: "PutBucketTagging por javier, desde la consola, 09:20",
          ref: "PutBucketTagging",
        },
      ],
      verified: true,
    },
  ],
  [
    "scan_finished",
    {
      count: 3,
      text:
        "He encontrado **3 diferencias** entre el código y AWS.\n- **Riesgo alto:** `aws_security_group.web` tiene el puerto 22 abierto a Internet. Se revierte con el siguiente apply y propongo una protección en la CI.\n- **Legítimo:** el versionado de `aws_s3_bucket_versioning.datos` se activó por un incidente. **Fusiona primero este PR**, porque cualquier apply lo desharía.\n- **Riesgo bajo:** etiqueta `owner` de `aws_s3_bucket.datos`. Solo informo.",
      finished_at: null,
    },
  ],
];

// The PR of case 2 opens right after the scan; these are Task 13's messages, in its order.
const DEMO_PR_NUMBER = 1;
const DEMO_PR_EVENTS = [
  ["waiting_merge", `Esperando a que revises y fusiones el PR #${DEMO_PR_NUMBER} en GitHub.`],
  ["merged", `PR #${DEMO_PR_NUMBER} fusionado. Esperando a que la CI ejecute terraform apply…`],
  ["applied", "La CI ha aplicado el commit 3fa9c1e."],
  ["resolved", "Resuelto. AWS vuelve a coincidir con el código en aws_s3_bucket_versioning.datos."],
];

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function playDemo(pace) {
  state.scanning = true;
  try {
    resetReport();
    render();
    for (const [name, data] of DEMO_EVENTS) {
      if (pace) await wait(pace);
      onScanEvent(name, name === "scan_finished" ? { ...data, finished_at: new Date().toISOString() } : data);
    }
    const card = state.cards.find((c) => c.proposal && c.proposal.id === "demo-s3");
    if (card) {
      card.pr = { number: DEMO_PR_NUMBER, url: `https://github.com/JavierMolero12/sextant-infra/pull/${DEMO_PR_NUMBER}` };
      for (const [stage, message] of DEMO_PR_EVENTS) {
        if (pace) await wait(pace * 2);
        addFollowStage(card, stage, message);
        render();
      }
    }
  } finally {
    state.scanning = false;
    render();
  }
}

// -- start ----------------------------------------------------------------------------------

scanButton.addEventListener("click", scan);
setInterval(renderLastScan, TICK_MS);
renderLastScan();
render();
if (DEMO) {
  showInfo({ account_hint: "4821", region: "eu-north-1" });
  playDemo(0); // painted at once, so the look can be reviewed; the button replays it step by step
} else {
  loadInfo();
}

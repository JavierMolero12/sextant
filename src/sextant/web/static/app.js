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
  while (true) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += value.replace(/\r\n/g, "\n");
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
  return data.length ? [name, JSON.parse(data.join("\n"))] : null;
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
  if (count("alto")) pill(`${count("alto")} riesgo alto`, "alto");
  if (count("sin_decidir")) pill(`${count("sin_decidir")} sin decidir`, "sin_decidir");
  if (count("legitimo")) pill(`${count("legitimo")} ${count("legitimo") === 1 ? "legítima" : "legítimas"}`, "legitimo");
  if (count("bajo")) pill(`${count("bajo")} riesgo bajo`);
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

function renderFollow(steps) {
  const list = el("ul", "follow");
  list.setAttribute("aria-live", "polite");
  for (const step of steps) {
    const [title, tone] = FOLLOW_STAGE[step.stage] || [step.stage, ""];
    const row = el("li", tone);
    const text = el("span");
    text.append(el("span", "stage", `${title}. `), step.message || "");
    row.append(el("span", "dot"), text);
    list.append(row);
  }
  return list;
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
    if (card.pr.url.startsWith("https://github.com/")) {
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
    button.disabled = card.opening;
    button.addEventListener("click", () => openPullRequest(card));
    box.append(button);
  }
  if (card.prError) box.append(el("p", "pr-error", card.prError));
  if (card.follow.length) box.append(renderFollow(card.follow));
  return box;
}

function renderCard(card) {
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
    note.append(el("b", null, "Regla fija: "), finding.rule_note);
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
  cardsBox.replaceChildren(...nodes);
  emptyNote.hidden = state.scanning || state.scanned || state.cards.length > 0;
  scanButton.disabled = state.scanning;
  scanButton.textContent = state.scanning ? "Escaneando…" : "Escanear ahora";
}

// -- linking findings and proposals ---------------------------------------------------------
// fix_proposed can arrive before or after its finding. A finding is linked by proposal_id, or,
// failing that, by address; a proposal belongs to one card only. By address, only a finding that
// is to be moved into the code can take it, so a tag change on the same resource gets no diff.

function linkProposals() {
  const taken = new Set(state.cards.filter((c) => c.proposal).map((c) => c.proposal.id));
  for (const card of state.cards) {
    if (card.proposal) continue;
    const { proposal_id: id, address, decision } = card.finding;
    let found = id ? state.proposalsById.get(id) : undefined;
    if (!found && !id && decision === "pasar_al_codigo") {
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
      card.prError = await problem(response); // shown in the card; the button can be tried again
      return;
    }
    card.pr = await response.json();
    followPullRequest(card);
  } catch {
    card.prError = SERVER_DOWN;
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
    const update = JSON.parse(event.data);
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

// -- demo mode (?demo=1): the mockup's three cards, no backend ------------------------------

const DEMO = new URLSearchParams(location.search).get("demo") === "1";
const DEMO_PACE_MS = 450;

const DEMO_EVENTS = [
  ["step_started", { index: 1, title: "Comprobar drift" }],
  ["step_finished", { index: 1, title: "Comprobar drift", ok: true, summary: "3 recursos con diferencias" }],
  ["step_started", { index: 2, title: "Buscar en CloudTrail (grupo de seguridad)" }],
  ["step_finished", { index: 2, title: "Buscar en CloudTrail (grupo de seguridad)", ok: true, summary: "demo-user, 10:42, AuthorizeSecurityGroupIngress" }],
  ["step_started", { index: 3, title: "Ver a qué está conectado" }],
  ["step_finished", { index: 3, title: "Ver a qué está conectado", ok: true, summary: "0 máquinas" }],
  ["step_started", { index: 4, title: "Buscar en CloudTrail (bucket)" }],
  ["step_finished", { index: 4, title: "Buscar en CloudTrail (bucket)", ok: true, summary: "DeleteObject + versionado, javier, 09:15" }],
  ["step_started", { index: 5, title: "Leer código s3.tf" }],
  ["step_finished", { index: 5, title: "Leer código s3.tf", ok: true, summary: "aws_s3_bucket.datos sin versionado" }],
  [
    "finding",
    {
      address: "aws_security_group.web",
      attribute: "ingress",
      before: "(sin regla SSH)",
      after: "SSH (22) desde 0.0.0.0/0",
      risk: "alto",
      decision: "revertir",
      explanation:
        "Permite SSH (22) desde cualquier IP y el código no tiene esa regla. Está conectado a ninguna máquina: riesgo latente, aún sin exposición.",
      evidence: [
        { tool: "CloudTrail", detail: "demo-user, desde la consola, 10:42: AuthorizeSecurityGroupIngress", ref: "AuthorizeSecurityGroupIngress" },
        { tool: "Interfaces de red", detail: "El grupo no está conectado a ninguna máquina", ref: "0" },
      ],
      verified: true,
      rule_note: "Una regla SSH abierta a 0.0.0.0/0 siempre es riesgo alto y se revierte.",
    },
  ],
  [
    "finding",
    {
      address: "aws_s3_bucket.datos",
      attribute: "versioning",
      before: "desactivado",
      after: "Enabled",
      risk: "legitimo",
      decision: "pasar_al_codigo",
      explanation:
        "Versionado activado a mano, 3 minutos después de un DeleteObject. Parece una reacción razonable y un apply lo quitaría.",
      evidence: [
        { tool: "CloudTrail", detail: "javier, consola, 09:15, PutBucketVersioning", ref: "PutBucketVersioning" },
        { tool: "CloudTrail", detail: "DeleteObject 3 min antes", ref: "DeleteObject" },
      ],
      verified: true,
      proposal_id: "demo-1",
    },
  ],
  [
    "fix_proposed",
    {
      id: "demo-1",
      address: "aws_s3_bucket.datos",
      file_path: "envs/demo/s3.tf",
      title: "Activar versionado en el bucket datos",
      explanation: "Declara el versionado en el código para que un apply no lo quite.",
      diff:
        '+resource "aws_s3_bucket_versioning" "datos" {\n+  bucket = aws_s3_bucket.datos.id\n+  versioning_configuration { status = "Enabled" }\n+}\n',
      is_new_file: false,
    },
  ],
  [
    "finding",
    {
      address: "aws_s3_bucket.datos",
      attribute: "tags.owner",
      before: "equipo-a",
      after: "equipo-b",
      risk: "bajo",
      decision: "informar",
      explanation: "Etiqueta owner cambiada. Sin impacto en seguridad ni coste.",
      evidence: [{ tool: "check_drift", detail: "Cambio de etiqueta", ref: "equipo-b" }],
      verified: true,
    },
  ],
  [
    "scan_finished",
    {
      count: 3,
      text:
        "He encontrado **3 diferencias** entre el código y AWS.\n- **Riesgo alto:** `aws_security_group.web` permite SSH desde cualquier IP.\n- **Legítimo:** versionado de `aws_s3_bucket.datos` activado tras un borrado.\n- **Riesgo bajo:** etiqueta `owner` cambiada.",
      finished_at: null,
    },
  ],
];

// The PR of the demo opens right after the scan, with its follow-up stages.
const DEMO_PR_EVENTS = [
  ["waiting_merge", "Esperando a que alguien apruebe y fusione el PR."],
  ["merged", "PR fusionado en main."],
  ["applied", "El workflow de apply ha terminado bien."],
];

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function playDemo(pace) {
  state.scanning = true;
  resetReport();
  render();
  for (const [name, data] of DEMO_EVENTS) {
    if (pace) await wait(pace);
    onScanEvent(name, name === "scan_finished" ? { ...data, finished_at: new Date().toISOString() } : data);
  }
  const card = state.cards.find((c) => c.proposal);
  if (card) {
    card.pr = { number: 1, url: "https://github.com/JavierMolero12/sextant-infra/pull/1" };
    for (const [stage, message] of DEMO_PR_EVENTS) {
      if (pace) await wait(pace * 2);
      addFollowStage(card, stage, message);
      render();
    }
  }
  state.scanning = false;
  render();
}

// -- start ----------------------------------------------------------------------------------

scanButton.addEventListener("click", scan);
setInterval(renderLastScan, TICK_MS);
renderLastScan();
render();
if (DEMO) {
  showInfo({ account_hint: "4821", region: "eu-west-1" });
  playDemo(0); // painted at once, so the look can be reviewed; the button replays it step by step
} else {
  loadInfo();
}

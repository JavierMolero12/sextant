// The drift report page: no framework and no build step. It talks to the routes in web/app.py.
// Open it with ?demo=1 for a demo: the server replays a recorded scan (see sextant/demo).
"use strict";

const RISK_ORDER = ["alto", "sin_decidir", "legitimo", "bajo"];
const RISK_LABEL = { alto: "Alto", sin_decidir: "Sin decidir", legitimo: "Legítimo", bajo: "Bajo" };
const DECISION_LABEL = {
  revertir: "Revertir",
  pasar_al_codigo: "Pasar al código",
  informar: "Solo informar",
  revisar_a_mano: "Revisar a mano",
};
// Risk is never colour alone: each one has its own shape too.
const RISK_ICON = {
  alto: '<path d="M9 1.5 17 15H1Z" fill="none" stroke="currentColor" stroke-width="2"/><path d="M9 6v4.5M9 12v1" stroke="currentColor" stroke-width="2"/>',
  sin_decidir: '<path d="M8 1.5 14.5 8 8 14.5 1.5 8Z" fill="none" stroke="currentColor" stroke-width="2"/>',
  legitimo: '<path d="M2 8.5 6.5 13 14 3.5" fill="none" stroke="currentColor" stroke-width="2.2"/>',
  bajo: '<circle cx="8" cy="8" r="6.5" fill="none" stroke="currentColor" stroke-width="2"/>',
};
// Where each piece of evidence comes from, in words a person reads (not the tool's name).
const SOURCE = {
  get_resource_events: "cloudtrail",
  get_security_group_usage: "exposición",
  list_recent_commits: "git",
  read_terraform_file: "código",
  check_drift: "terraform",
  search_incidents: "incidentes",
  get_pull_request: "github",
};
// The follow-up of a PR, as four fixed stages. Each server stage says which are done, which one
// is happening now, and which one failed.
const TRACK = [
  ["opened", "Abierto"],
  ["merged", "Fusionado"],
  ["applied", "Aplicado"],
  ["resolved", "Resuelto"],
];
const FOLLOW = {
  waiting_merge: { done: 1, now: "merged", say: "Esperando a que lo fusiones" },
  merged: { done: 2, now: "applied", say: "Fusionado: esperando a que la CI aplique" },
  applied: { done: 3, now: "resolved", say: "Aplicado: comprobando que AWS coincide" },
  resolved: { done: 4, say: "Resuelto: AWS vuelve a coincidir" },
  closed: { done: 1, failed: "merged", say: "Cerrado sin fusionar" },
  apply_failed: { done: 2, failed: "applied", say: "Fallo al aplicar" },
};
const SERVER_DOWN = "No puedo hablar con el servidor de sextant. ¿Sigue arrancado?";
const CUT_OFF = "El escaneo se ha cortado antes de terminar. Mira la terminal donde arrancaste el servidor.";
const STALE = "Hay un escaneo más reciente (desde otra pestaña o ventana). Este informe ya no es el actual: vuelve a escanear para ver el último.";
const TICK_MS = 30000;
const DEMO_QUERY = new URLSearchParams(location.search).get("demo") === "1";

const $ = (id) => document.getElementById(id);
const scanButton = $("scan-button");
const alertBox = $("alert");
const cardsBox = $("cards");
const summaryBox = $("summary");
const stepsList = $("steps-list");

// Everything the page shows comes from this state; render() paints it.
const state = {
  cards: [], // {finding, proposal, pr, prError, opening, follow: {stage, message}|null, source}
  proposalsById: new Map(),
  steps: new Map(), // index -> {title, summary, ok, tone, done, at, node}
  scanning: false,
  scanned: false, // a scan has finished at least once on this page
  startedAt: null, // when this page saw scan_started (for the +x s of each step)
  lastScanAt: null,
  duration: null, // seconds the last scan took
  usage: null,
  scanId: null, // the scan this page shows; the server's latest may be a newer one
  stale: false, // a newer scan replaced this one: its proposals can no longer become PRs
  demo: DEMO_QUERY, // the server is replaying a recorded scan
};

// -- small helpers --------------------------------------------------------------------------

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function plural(n, one, many) {
  return `${n.toLocaleString("es-ES")} ${n === 1 ? one : many}`;
}

function seconds(value) {
  return `${value.toLocaleString("es-ES", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} s`;
}

// One short sentence for screen readers: a single live region, not every list on the page.
function announce(text) {
  const box = $("announcer");
  box.textContent = "";
  requestAnimationFrame(() => (box.textContent = text));
}

// A long id is shortened for the eye; the full one stays in the title (hover) and for copying.
function shortRef(ref) {
  const text = String(ref);
  if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(text)) return `${text.slice(0, 8)}…${text.slice(-6)}`;
  if (/^[0-9a-f]{40}$/i.test(text)) return text.slice(0, 7);
  return text;
}

// What a scan cost, from the usage of scan_finished. Unknown when a model has no price.
function costText(usage, demo) {
  if (!usage) return "";
  const calls = plural(usage.requests, "llamada al modelo", "llamadas al modelo");
  const tokens = usage.input_tokens + usage.output_tokens + usage.cache_write_tokens + usage.cache_read_tokens;
  let money;
  if (usage.cost_usd === null || usage.cost_usd === undefined) money = "desconocido (un modelo sin precio en la tabla)";
  else if (usage.cost_usd < 0.01) money = "menos de 0,01 US$";
  else money = usage.cost_usd.toLocaleString("es-ES", { style: "currency", currency: "USD", maximumFractionDigits: 3 });
  const note = demo ? "cifras ilustrativas" : `precios de ${usage.prices_checked}`;
  return `coste ${money} · ${calls} · ${plural(tokens, "token", "tokens")} · ${note}`;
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

// A failed first try (the server still starting) is retried a couple of times before giving up.
async function loadInfo(tries = 3) {
  try {
    const response = await fetch("/api/info");
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    showInfo(await response.json());
  } catch {
    if (tries > 1) setTimeout(() => loadInfo(tries - 1), 2000);
    else showInfo({});
  }
}

function showInfo(info) {
  $("account").textContent = info.account_hint ? `…${info.account_hint}` : "desconocida";
  $("region").textContent = info.region || "—";
  $("repo").textContent = info.infra_repo || "—";
  $("model").textContent = info.model || "—";
  if (info.infra_repo) $("lead-repo").textContent = info.infra_repo;
  if (info.demo) state.demo = true;
  renderDemo();
}

function renderDemo() {
  $("demo-banner").hidden = !state.demo;
}

// Another tab may have scanned since: then this report's proposals are gone on the server.
async function checkStale() {
  if (!state.scanId || state.scanning || state.stale) return;
  try {
    const response = await fetch("/api/scan/latest");
    if (!response.ok) return;
    const latest = await response.json();
    if (latest.scan_id && latest.scan_id !== state.scanId) {
      state.stale = true;
      $("stale").textContent = STALE;
      $("stale").hidden = false;
      render();
    }
  } catch {
    // the server is down: the next scan will say so
  }
}

function ago(date) {
  const secs = Math.max(0, Math.round((Date.now() - date.getTime()) / 1000));
  if (secs < 10) return "hace unos segundos";
  if (secs < 60) return `hace ${secs} s`;
  const minutes = Math.floor(secs / 60);
  if (minutes < 60) return `hace ${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `hace ${hours} h`;
  return `hace ${Math.floor(hours / 24)} d`;
}

function renderLastScan() {
  $("last-scan").textContent = state.lastScanAt ? ago(state.lastScanAt) : "aún no";
}

// -- the status: the verdict before anything else -------------------------------------------

function countOf(risk) {
  return state.cards.filter((c) => c.finding.risk === risk).length;
}

function headline() {
  const high = countOf("alto");
  if (high) return high === 1 ? "Revisa primero la diferencia de riesgo alto." : `Revisa primero las ${high} diferencias de riesgo alto.`;
  if (countOf("sin_decidir")) return "Hay diferencias que el agente no ha sabido clasificar: decídelas tú.";
  if (countOf("legitimo")) return "Hay cambios legítimos: conviene pasarlos al código antes del próximo apply.";
  return "Solo hay diferencias de riesgo bajo: no hace falta actuar.";
}

function renderStatus() {
  const status = $("status");
  const big = $("big");
  const title = $("status-title");
  const lead = $("status-lead");
  const meter = $("meter");
  const total = state.cards.length;
  status.classList.toggle("scanning", state.scanning);

  if (state.scanning && !state.scanned) {
    big.hidden = true;
    status.classList.remove("has-big");
    title.textContent = "Escaneando…";
    lead.textContent = "El agente compara AWS con el código y busca quién cambió qué. Cada paso aparece en el registro del agente.";
    meter.hidden = true;
    return;
  }
  if (!state.scanned) return; // the first-visit text of index.html stays

  big.hidden = false;
  status.classList.add("has-big");
  big.className = `big ${countOf("alto") ? "alto" : total ? "" : "clean"}`;
  big.replaceChildren(String(total), el("small", "caps", total === 1 ? "diferencia" : "diferencias"));

  if (total) {
    title.textContent = headline();
    const resources = [...new Set(sortedCards().map((c) => c.finding.address))];
    lead.replaceChildren("En ", ...resources.flatMap((r, i) => [i ? ", " : "", el("code", null, r)]), ".");
  } else {
    title.textContent = "AWS coincide con el código.";
    const at = state.lastScanAt.toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" });
    const how = state.duration === null ? "" : `, en ${seconds(state.duration)}`;
    lead.textContent = `Comprobado a las ${at}${how} y ${plural(state.steps.size, "paso", "pasos")} del agente. No hay nada que revisar.`;
  }

  meter.replaceChildren();
  for (const risk of RISK_ORDER) {
    const n = countOf(risk);
    if (!n) continue; // no zeros: they only add noise
    const item = el("span");
    item.append(el("b", null, String(n)), ` ${RISK_LABEL[risk].toLowerCase()}`);
    meter.append(item);
  }
  if (state.usage) meter.append(el("span", "cost", costText(state.usage, state.demo)));
  meter.hidden = !meter.childElementCount;
}

// -- the findings ---------------------------------------------------------------------------

function sortedCards() {
  const rank = (card) => {
    const index = RISK_ORDER.indexOf(card.finding.risk);
    return index === -1 ? RISK_ORDER.length : index;
  };
  // Array.sort is stable, so cards of the same risk keep the order they arrived in.
  return [...state.cards].sort((a, b) => rank(a) - rank(b));
}

function riskIcon(risk) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("width", "18");
  svg.setAttribute("height", "16");
  svg.setAttribute("viewBox", "0 0 18 16");
  svg.setAttribute("aria-hidden", "true");
  svg.innerHTML = RISK_ICON[risk] || RISK_ICON.sin_decidir; // our own constant, never page data
  return svg;
}

function renderDiff(diff) {
  const pre = el("pre", "diff");
  pre.tabIndex = 0; // it scrolls sideways: keyboard users must be able to reach it
  pre.setAttribute("aria-label", "Cambio propuesto");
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
  const table = el("table", "ev");
  const head = el("tr");
  for (const name of ["Fuente", "Prueba", "Referencia"]) {
    const th = el("th", "caps", name);
    th.scope = "col";
    head.append(th);
  }
  table.append(el("thead"));
  table.tHead.append(head);
  const body = el("tbody");
  for (const item of evidence) {
    const row = el("tr");
    row.append(el("td", "src", SOURCE[item.tool] || item.tool || "—"), el("td", null, item.detail || ""));
    const ref = el("td", "ref", item.ref ? shortRef(item.ref) : "");
    if (item.ref) ref.title = item.ref;
    row.append(ref);
    body.append(row);
  }
  table.append(body);
  return table;
}

// The track is redrawn in place on every follow event; it holds nothing that takes the focus.
function syncTrack(card) {
  if (!card.trackNode) {
    card.trackNode = el("div", "follow");
    card.trackList = el("ol", "track");
    card.trackList.setAttribute("aria-label", "Seguimiento del Pull Request");
    card.trackSay = el("p", "pr-note");
    card.trackNode.append(card.trackList, card.trackSay);
  }
  const step = card.follow ? FOLLOW[card.follow.stage] : null;
  if (step) card.trackBase = step;
  // timeout or error: the stage that was happening is the one that failed
  const known = step || card.trackBase || FOLLOW.waiting_merge;
  const failed = step ? step.failed : card.follow ? known.now : null;
  card.trackList.replaceChildren(
    ...TRACK.map(([key, label], i) => {
      let tone = "";
      let word = "pendiente";
      if (i < known.done) [tone, word] = ["done", "hecho"];
      else if (key === failed) [tone, word] = ["failed", "falló"];
      else if (key === known.now && !failed) [tone, word] = ["now", "en curso"];
      const item = el("li", tone);
      item.append(el("b", null, label), el("span", "sr", `: ${word}`));
      return item;
    }),
  );
  card.trackSay.textContent = card.follow ? card.follow.message || (step && step.say) || "" : "";
  return card.trackNode;
}

function renderProposal(card) {
  const { proposal } = card;
  const box = el("div", "prop");
  const head = el("div", "prop-h");
  head.append(el("span", "caps", proposal.is_new_file ? "Propuesta · fichero nuevo" : "Propuesta · cambio"), el("span", "mono", proposal.file_path));
  box.append(head, el("p", "prop-title", proposal.title), renderDiff(proposal.diff));

  const actions = el("div", "prop-actions");
  if (card.pr) {
    // Only ever link to GitHub, whatever the server says.
    if (String(card.pr.url ?? "").startsWith("https://github.com/")) {
      const link = el("a", "pr-link", `Ver PR #${card.pr.number} en GitHub`);
      link.href = card.pr.url;
      link.target = "_blank";
      link.rel = "noopener";
      actions.append(link);
    } else {
      const what = state.demo ? `PR #${card.pr.number} simulado: en la demostración no existe en GitHub.` : `PR #${card.pr.number} abierto.`;
      actions.append(el("span", "pr-note", what));
    }
  } else {
    const button = el("button", "btn", card.opening ? "Abriendo…" : "Abrir Pull Request");
    button.type = "button";
    button.disabled = card.opening || state.scanning || state.stale;
    button.addEventListener("click", () => openPullRequest(card));
    actions.append(button);
    const why = state.stale ? "Esta propuesta es de un escaneo antiguo." : "Nada cambia en AWS hasta que fusiones el PR.";
    actions.append(el("span", "pr-note", why));
  }
  box.append(actions);
  if (card.prError) box.append(el("p", "pr-error", card.prError));
  if (card.pr) box.append(syncTrack(card));
  return box;
}

// A card is rebuilt only when what it shows changes; the follow track is updated in place.
function renderCard(card) {
  const sig = JSON.stringify([card.proposal?.id, card.pr, card.prError, card.opening, state.scanning, state.stale, state.demo]);
  if (card.node && card.sig === sig) {
    if (card.pr) syncTrack(card);
    return card.node;
  }
  card.sig = sig;
  card.node = buildCard(card);
  return card.node;
}

function buildCard(card) {
  const { finding } = card;
  const risk = RISK_LABEL[finding.risk] ? finding.risk : "sin_decidir";
  const node = el("article", `row ${risk}`);
  const rail = el("div", "rail");
  rail.append(riskIcon(risk), el("span", "risk", RISK_LABEL[risk]), el("span", "decision", DECISION_LABEL[finding.decision] || finding.decision));
  node.append(rail);

  const body = el("div", "body");
  const title = el("h3");
  // The heading carries the verdict too, so a screen reader can jump from card to card.
  title.append(el("span", "sr", `Riesgo ${RISK_LABEL[risk].toLowerCase()}, ${(DECISION_LABEL[finding.decision] || finding.decision).toLowerCase()}: `), finding.address);
  body.append(title);
  const change = el("p", "change");
  change.append(finding.attribute, " ", finding.before, el("span", "arrow", "→"), finding.after);
  body.append(change, el("p", "why", finding.explanation));
  if (finding.rule_note) {
    const note = el("p", "rule");
    note.append(el("b", null, "Regla fija"), finding.rule_note.replace(/^regla fija:\s*/i, ""));
    body.append(note);
  }
  if (finding.verified === false) {
    body.append(el("p", "unverified", "Pruebas sin verificar: alguna referencia no aparece en lo que devolvieron las herramientas. Revisa el registro."));
  }
  if (finding.evidence && finding.evidence.length) body.append(renderEvidence(finding.evidence));
  if (card.proposal) body.append(renderProposal(card));
  node.append(body);
  return node;
}

function render() {
  renderStatus();
  const nodes = sortedCards().map(renderCard);
  // Only move a node that is out of place: replaceChildren would take the focus away from it.
  nodes.forEach((node, i) => {
    if (cardsBox.children[i] !== node) cardsBox.insertBefore(node, cardsBox.children[i] || null);
  });
  while (cardsBox.children.length > nodes.length) cardsBox.lastElementChild.remove();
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

// -- the agent's log ------------------------------------------------------------------------

const MARK = {
  running: ["·", "en curso"],
  good: ["✓", "correcto"],
  neutral: ["–", "sin resultado"],
  bad: ["✕", "error"],
};

function renderStep(step) {
  let tone = "running";
  if (step.done) tone = step.ok === false ? "bad" : step.tone === "neutral" ? "neutral" : "good";
  const [mark, word] = MARK[tone];
  step.node.className = tone;
  const time = el("time", null, step.at === null ? "" : `+${seconds(step.at)}`);
  const text = el("div");
  text.append(el("span", "title", step.title), el("span", "result", step.done ? step.summary : "trabajando…"));
  const markNode = el("span", "mark", mark);
  markNode.setAttribute("aria-hidden", "true");
  step.node.replaceChildren(time, markNode, el("span", "sr", `${word}: `), text);
}

function stepFor(index, title) {
  let step = state.steps.get(index);
  if (!step) {
    const at = state.startedAt === null ? null : (Date.now() - state.startedAt) / 1000;
    step = { title, summary: "", ok: true, tone: "ok", done: false, at, node: el("li") };
    state.steps.set(index, step);
    stepsList.append(step.node);
    $("steps-empty").hidden = true;
  }
  return step;
}

// -- events from the scan -------------------------------------------------------------------

function onScanEvent(name, data) {
  switch (name) {
    case "scan_started":
      state.scanId = data.scan_id;
      state.startedAt = Date.now();
      state.demo = state.demo || Boolean(data.demo);
      renderDemo();
      break;
    case "step_started":
      renderStep(stepFor(data.index, data.title));
      break;
    case "step_finished": {
      const step = stepFor(data.index, data.title);
      Object.assign(step, { title: data.title, summary: data.summary, ok: data.ok, tone: data.tone, done: true });
      renderStep(step);
      announce(`Paso ${data.index} terminado: ${data.title}.`);
      break;
    }
    case "finding":
      state.cards.push({ finding: data, proposal: null, pr: null, prError: "", opening: false, follow: null, source: null });
      linkProposals();
      render();
      break;
    case "fix_proposed":
      state.proposalsById.set(data.id, data);
      linkProposals();
      render();
      break;
    case "scan_finished": {
      state.scanned = true;
      state.lastScanAt = new Date(data.finished_at);
      if (Number.isNaN(state.lastScanAt.getTime())) state.lastScanAt = new Date();
      state.duration = state.startedAt === null ? null : (Date.now() - state.startedAt) / 1000;
      state.usage = data.usage || null;
      if (data.text) {
        $("summary-text").replaceChildren(renderText(data.text));
        summaryBox.hidden = false;
      }
      renderLastScan();
      const n = state.cards.length;
      announce(n ? `Escaneo terminado: ${plural(n, "diferencia", "diferencias")}.` : "Escaneo terminado: AWS coincide con el código.");
      render();
      break;
    }
    case "error":
      showAlert(data.message);
      break;
  }
}

function resetReport() {
  for (const card of state.cards) card.source?.close();
  Object.assign(state, { cards: [], scanned: false, startedAt: null, duration: null, usage: null, scanId: null, stale: false });
  state.proposalsById.clear();
  state.steps.clear();
  stepsList.replaceChildren();
  $("steps-empty").hidden = false;
  summaryBox.hidden = true;
  summaryBox.open = false;
  $("summary-text").replaceChildren();
  $("stale").hidden = true;
  hideAlert();
}

async function scan() {
  if (state.scanning) return;
  state.scanning = true;
  render();
  let finished = false;
  try {
    const response = await fetch(DEMO_QUERY ? "/api/scan?demo=1" : "/api/scan", { method: "POST" });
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
    announce(`Pull Request ${pr.number} abierto.`);
    followPullRequest(card);
  } catch {
    if (state.cards.includes(card)) card.prError = SERVER_DOWN;
  } finally {
    card.opening = false;
    render();
  }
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
    card.follow = { stage: update.stage, message: update.message };
    announce(`PR ${card.pr.number}: ${(FOLLOW[update.stage] || {}).say || update.message}.`);
    if (update.done) stop();
    render();
  });
  source.onerror = () => {
    if (ended) return;
    stop(); // never let the browser reconnect: that would restart the watch
    card.follow = { stage: "error", message: "He perdido la conexión con el servidor y he dejado de vigilar el PR." };
    render();
  };
}

// -- start ----------------------------------------------------------------------------------

scanButton.addEventListener("click", scan);
setInterval(() => {
  renderLastScan();
  checkStale();
}, TICK_MS);
window.addEventListener("focus", checkStale);
renderLastScan();
renderDemo();
render();
loadInfo();

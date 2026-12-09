// «Cómo funciona»: six guided steps over a 3D scene, or over the 2D plan when there is no WebGL.
// The text lives in the HTML; this module only moves between steps and tells the view which
// pieces take part. Three.js is imported on demand, so the 2D path never downloads it.

// Each step: the pieces that take part, the beams drawn, the state of the security group,
// per-step captions for the 3D labels (subs), and (for the 3D view) the direction the camera looks from;
// the scene frames the pieces and beams of the step on its own.
export const STEPS = [
  {
    name: "Romper",
    pieces: ["person", "sg", "aws"],
    beams: ["manual"],
    sg: "drift",
    subs: { person: "abre el puerto 22 a mano" },
    view: [0.35, 0.62, 1],
  },
  {
    name: "Detectar",
    pieces: ["agent", "aws", "sg", "repo"],
    beams: ["read-aws", "read-git"],
    sg: "drift",
    view: [0, 0.75, 1],
  },
  {
    name: "Investigar",
    pieces: ["agent", "trail", "sg", "repo"],
    beams: ["read-aws", "read-trail", "read-git"],
    sg: "drift",
    view: [-0.3, 0.65, 1],
  },
  {
    name: "Proponer",
    pieces: ["person", "agent", "pr", "ci", "repo"],
    beams: ["click", "open-pr", "ci-comment"],
    sg: "drift",
    view: [0.3, 0.62, 1],
  },
  {
    name: "Fusionar",
    pieces: ["person", "pr", "ci", "aws", "sg"],
    beams: ["merge", "apply"],
    sg: "fixed",
    view: [0.1, 0.8, 1],
  },
  {
    name: "Las cuatro identidades",
    pieces: ["agent", "ci", "person"],
    beams: ["read-aws", "read-trail", "read-git"],
    sg: "fixed",
    tags: true,
    subs: {
      agent: "sextant-readonly · solo lectura",
      ci: ["sextant-ci-plan · solo lectura", "sextant-ci-apply · escrituras acotadas"].join("\n"),
      person: "sextant-admin · administrador",
    },
    view: [0, 0.85, 1],
  },
];

export const LAST = STEPS.length;

/** The step asked for in the URL (?paso=N), kept between 1 and the last step. */
export function stepFromQuery(search) {
  const raw = new URLSearchParams(search).get("paso");
  const n = Number.parseInt(raw ?? "", 10);
  return Number.isFinite(n) ? Math.min(Math.max(n, 1), LAST) : 1;
}

/** The step a key leads to from step `n`, or null if the key does not move. */
export function stepForKey(key, n) {
  if (key === "ArrowRight" || key === "PageDown") return Math.min(n + 1, LAST);
  if (key === "ArrowLeft" || key === "PageUp") return Math.max(n - 1, 1);
  if (key === "Home") return 1;
  if (key === "End") return LAST;
  if (/^[1-9]$/.test(key) && Number(key) <= LAST) return Number(key);
  return null;
}

function hasWebGL() {
  try {
    const canvas = document.createElement("canvas");
    return Boolean(canvas.getContext("webgl2") || canvas.getContext("webgl"));
  } catch {
    return false;
  }
}

/** The 2D view: the SVG plan, with the same pieces and beams as the 3D scene. */
function plan2d(svg) {
  svg.classList.add("live");
  return {
    mode: "2d",
    show(step) {
      for (const g of svg.querySelectorAll("[data-piece]")) {
        const on = step.pieces.includes(g.dataset.piece);
        g.classList.toggle("on", on);
        g.classList.toggle("off", !on);
      }
      for (const beam of svg.querySelectorAll("[data-beam]")) {
        beam.classList.toggle("on", step.beams.includes(beam.dataset.beam));
      }
      const sg = svg.querySelector('[data-piece="sg"]');
      sg.classList.toggle("drift", step.sg === "drift");
      sg.classList.toggle("fixed", step.sg === "fixed");
      svg.classList.toggle("show-tags", Boolean(step.tags));
    },
  };
}

async function pickView(stage, reducedMotion) {
  const svg = document.getElementById("plan2d");
  const note = document.getElementById("stage-note");
  const forced2d = new URLSearchParams(location.search).get("modo") === "2d";
  if (forced2d) return plan2d(svg);
  if (!hasWebGL()) {
    note.hidden = false;
    return plan2d(svg);
  }
  try {
    const { createScene } = await import("./como-funciona-3d.js");
    return createScene(stage, { reducedMotion });
  } catch (error) {
    console.warn("La escena 3D no ha podido arrancar; se muestra la versión 2D.", error);
    note.hidden = false;
    return plan2d(svg);
  }
}

async function start() {
  document.body.classList.add("js");
  const stage = document.getElementById("stage");
  const items = [...document.querySelectorAll(".step")];
  const prev = document.getElementById("prev");
  const next = document.getElementById("next");
  const progress = document.getElementById("progress");
  const bar = document.getElementById("progress-bar");
  const progressText = document.getElementById("progress-text");
  const announcer = document.getElementById("announcer");
  const motion = window.matchMedia("(prefers-reduced-motion: reduce)");

  let current = stepFromQuery(location.search);
  let view = plan2d(document.getElementById("plan2d")); // usable at once; replaced by 3D below

  function go(n, { instant = false, announce = true } = {}) {
    current = n;
    items.forEach((item, i) => item.classList.toggle("is-current", i === n - 1));
    prev.disabled = n === 1;
    next.disabled = n === LAST;
    bar.style.width = `${(n / LAST) * 100}%`;
    progress.setAttribute("aria-valuenow", String(n));
    progress.setAttribute("aria-valuetext", `Paso ${n} de ${LAST}: ${STEPS[n - 1].name}`);
    progressText.textContent = `Paso ${n} de ${LAST}`;
    const url = new URL(location.href);
    url.searchParams.set("paso", String(n));
    history.replaceState(null, "", url);
    view.show(STEPS[n - 1], { instant: instant || motion.matches });
    if (announce) announcer.textContent = `Paso ${n} de ${LAST}: ${STEPS[n - 1].name}`;
  }

  prev.addEventListener("click", () => go(Math.max(current - 1, 1)));
  next.addEventListener("click", () => go(Math.min(current + 1, LAST)));
  document.addEventListener("keydown", (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    const n = stepForKey(event.key, current);
    if (n === null) return;
    event.preventDefault();
    if (n !== current) go(n);
  });

  go(current, { instant: true, announce: false });
  view = await pickView(stage, () => motion.matches);
  go(current, { instant: true, announce: false });
  // The step is in place: tells capture scripts (and tests) which view is showing.
  document.documentElement.dataset.ready = view.mode;
}

start();

// The 3D view of «Cómo funciona»: simple, well-lit pieces in the colours of the report page.
// Loaded on demand by como-funciona.js, only when the browser has WebGL. Three.js is vendored
// (static/vendor/three-0.187.0, MIT licence), so nothing is fetched from a CDN.

import * as THREE from "./vendor/three-0.187.0/three.module.js";

// Where each label sits, with its default caption. Steps may override the caption.
const LABELS = {
  aws: { name: "Cuenta de AWS", sub: "lo que está desplegado", at: [-7.2, 0.4, 2.6] },
  sg: { name: "Grupo de seguridad", sub: "web", at: [-5.3, 1.65, -0.8] },
  trail: { name: "CloudTrail", sub: "quién · cuándo · desde dónde", at: [-3.3, 1.25, 1.3] },
  agent: { name: "Agente sextant", sub: "solo lectura", at: [0, 2.55, 0] },
  repo: { name: "Repositorio Terraform", sub: "sextant-infra", at: [4.6, 1.35, -1.4] },
  pr: { name: "Pull Request", sub: "el arreglo propuesto", at: [3.4, 1.55, 2.0] },
  ci: { name: "CI", sub: "plan · guardrails", at: [5.9, 1.4, 2.0] },
  person: { name: "Persona", sub: "pulsa y fusiona", at: [0, 1.95, 3.8] },
};
const SG_SUB = { drift: "web · :22 abierto a Internet", fixed: "web · coincide con el código" };

// Beams run from → to; for the read-only ones, that is from what is read to the agent.
const BEAMS = {
  manual: { from: [-0.3, 1.2, 3.6], to: [-4.2, 1.0, -0.2], kind: "break", lift: 1.8 },
  click: { from: [0, 1.25, 3.5], to: [0, 1.05, 0.65], kind: "act", lift: 0.5 },
  "read-aws": { from: [-4.2, 1.0, -0.6], to: [-0.65, 1.5, 0], kind: "read", lift: 1.0 },
  "read-trail": { from: [-2.3, 0.8, 1.3], to: [-0.55, 1.3, 0.35], kind: "read", lift: 0.6 },
  "read-git": { from: [3.2, 1.0, -1.3], to: [0.6, 1.5, -0.1], kind: "read", lift: 1.0 },
  "open-pr": { from: [0.6, 1.3, 0.45], to: [2.6, 0.9, 1.95], kind: "act", lift: 0.8 },
  "ci-comment": { from: [5.0, 0.95, 2.0], to: [4.2, 0.95, 2.0], kind: "act", lift: 0.35 },
  merge: { from: [0.35, 1.2, 3.6], to: [2.7, 0.75, 2.1], kind: "act", lift: 0.8 },
  apply: { from: [5.9, 1.15, 1.6], to: [-5.0, 1.4, -0.8], kind: "apply", lift: 3.2 },
};

const MOVE_MS = 1100;
const DIM = 0.16; // opacity of a piece that does not take part in the step

function palette() {
  const style = getComputedStyle(document.documentElement);
  const v = (name) => style.getPropertyValue(name).trim();
  const light = window.matchMedia("(prefers-color-scheme: light)").matches;
  return {
    light,
    ground: v("--bg"),
    grid: v("--line"),
    plate: light ? v("--bg-3") : v("--line"),
    body: light ? v("--line") : v("--text-3"),
    person: v("--text"),
    accent: v("--signal-fill"),
    edge: v("--signal"),
    edgeOff: v("--line"),
    alto: v("--alto"),
    legit: v("--legit"),
    read: v("--legit"),
    act: v("--text"),
    break: v("--alto"),
    apply: v("--signal-fill"),
  };
}

const ease = (k) => (k < 0.5 ? 4 * k * k * k : 1 - (-2 * k + 2) ** 3 / 2);

export function createScene(stage, { reducedMotion }) {
  const canvas = document.createElement("canvas");
  canvas.className = "scene";
  canvas.setAttribute("aria-hidden", "true");
  let renderer;
  try {
    renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: "high-performance" });
  } catch (error) {
    canvas.remove();
    throw error;
  }
  stage.prepend(canvas);
  stage.classList.add("is-3d");
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.setClearColor(0x000000, 0);
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFShadowMap;

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(36, 1, 0.1, 200);

  // -- light and ground ---------------------------------------------------------------------
  const hemi = new THREE.HemisphereLight(0xffffff, 0x000000, 1.8);
  scene.add(hemi);
  const sun = new THREE.DirectionalLight(0xffffff, 2.4);
  sun.position.set(6, 11, 8);
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  Object.assign(sun.shadow.camera, { left: -11, right: 11, top: 11, bottom: -11, near: 1, far: 40 });
  sun.shadow.bias = -0.0005;
  sun.shadow.normalBias = 0.02;
  scene.add(sun);
  const fill = new THREE.DirectionalLight(0xffffff, 0.6);
  fill.position.set(-8, 4, 6);
  scene.add(fill);

  const groundMaterial = new THREE.ShadowMaterial({ opacity: 0.35 });
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(60, 60), groundMaterial);
  ground.rotation.x = -Math.PI / 2;
  ground.receiveShadow = true;
  scene.add(ground);
  const grid = new THREE.GridHelper(30, 30);
  grid.material.transparent = true;
  grid.material.opacity = 0.5;
  grid.position.y = 0.002;
  scene.add(grid);

  // -- pieces ---------------------------------------------------------------------------------
  // A piece is a group of meshes, each with a colour role; it fades in or out as a whole.
  const pieces = {};
  function part(geometry, role, [x, y, z], { edges = true, rotate } = {}) {
    const material = new THREE.MeshStandardMaterial({ roughness: 0.72, metalness: 0.05, flatShading: true, transparent: true });
    const mesh = new THREE.Mesh(geometry, material);
    mesh.position.set(x, y, z);
    if (rotate) mesh.rotation.set(...rotate);
    mesh.castShadow = true;
    mesh.receiveShadow = true;
    mesh.userData.role = role;
    if (edges) {
      const lines = new THREE.LineSegments(new THREE.EdgesGeometry(geometry, 30), new THREE.LineBasicMaterial({ transparent: true }));
      mesh.add(lines);
    }
    return mesh;
  }
  function piece(id, meshes) {
    const group = new THREE.Group();
    meshes.forEach((mesh) => group.add(mesh));
    scene.add(group);
    pieces[id] = { group, level: 1, target: 1 };
  }
  const box = (w, h, d) => new THREE.BoxGeometry(w, h, d);

  piece("aws", [part(box(5.8, 0.24, 5.2), "plate", [-4.7, 0.12, 0.3])]);
  piece("sg", [part(box(2.2, 1.1, 1.3), "sg", [-5.3, 0.79, -0.8])]);
  piece("trail", [0, 1, 2, 3].map((i) => part(box(1.9, 0.13, 1.2), "body", [-3.3 + i * 0.06, 0.33 + i * 0.19, 1.3])));
  piece("agent", [
    part(new THREE.IcosahedronGeometry(0.72, 0), "accent", [0, 1.55, 0]),
    part(new THREE.CylinderGeometry(0.5, 0.66, 0.3, 6), "body", [0, 0.15, 0]),
    part(new THREE.TorusGeometry(1.05, 0.045, 8, 72), "accent", [0, 0.34, 0], { edges: false, rotate: [Math.PI / 2, 0, 0] }),
  ]);
  piece("repo", [
    part(box(4.2, 0.24, 2.6), "plate", [4.6, 0.12, -1.4]),
    part(box(1.0, 0.7, 1.6), "body", [3.3, 0.59, -1.4]),
    part(box(1.0, 0.95, 1.6), "body", [4.6, 0.715, -1.4]),
    part(box(1.0, 0.55, 1.6), "body", [5.9, 0.515, -1.4]),
  ]);
  piece("pr", [
    part(box(1.5, 1.2, 0.14), "body", [3.4, 0.72, 2.0]),
    part(box(1.0, 0.09, 0.03), "legit", [3.3, 0.98, 2.085], { edges: false }),
    part(box(0.75, 0.09, 0.03), "alto", [3.18, 0.8, 2.085], { edges: false }),
    part(box(0.9, 0.09, 0.03), "legit", [3.25, 0.62, 2.085], { edges: false }),
  ]);
  piece("ci", [
    part(box(1.7, 1.0, 1.2), "body", [5.9, 0.62, 2.0]),
    part(new THREE.SphereGeometry(0.11, 12, 8), "legit", [5.6, 0.78, 2.62], { edges: false }),
    part(new THREE.SphereGeometry(0.11, 12, 8), "accent", [6.2, 0.78, 2.62], { edges: false }),
  ]);
  piece("person", [
    part(new THREE.CapsuleGeometry(0.3, 0.6, 4, 12), "person", [0, 0.62, 3.8], { edges: false }),
    part(new THREE.SphereGeometry(0.24, 16, 12), "person", [0, 1.42, 3.8], { edges: false }),
  ]);
  const spinner = pieces.agent.group.children[0];

  // -- beams ------------------------------------------------------------------------------------
  const beams = {};
  for (const [id, spec] of Object.entries(BEAMS)) {
    const from = new THREE.Vector3(...spec.from);
    const to = new THREE.Vector3(...spec.to);
    const mid = from.clone().lerp(to, 0.5);
    mid.y += spec.lift;
    const curve = new THREE.QuadraticBezierCurve3(from, mid, to);
    // WebGL lines are always 1px wide, so beams are thin tubes. Read-only beams are mostly a
    // dense run of dots flowing to the agent; actions are a solid tube with a few dots.
    const read = spec.kind === "read";
    const line = new THREE.Mesh(
      new THREE.TubeGeometry(curve, 64, read ? 0.012 : 0.028, 6, false),
      new THREE.MeshBasicMaterial({ transparent: true, depthWrite: false }),
    );
    const count = Math.max(4, Math.round(curve.getLength() * (read ? 4.5 : 1.6)));
    const dotGeometry = new THREE.BufferGeometry();
    dotGeometry.setAttribute("position", new THREE.BufferAttribute(new Float32Array(count * 3), 3));
    const dots = new THREE.Points(dotGeometry, new THREE.PointsMaterial({ size: read ? 0.14 : 0.2, transparent: true }));
    scene.add(line, dots);
    beams[id] = { ...spec, curve, line, dots, count, level: 0, target: 0 };
  }

  // -- labels (HTML, so they use the page fonts and stay sharp) ------------------------------
  const layer = document.createElement("div");
  layer.className = "labels";
  layer.setAttribute("aria-hidden", "true");
  const labels = {};
  for (const [id, spec] of Object.entries(LABELS)) {
    const el = document.createElement("div");
    el.className = "label";
    const name = document.createElement("span");
    name.className = "name";
    name.textContent = spec.name;
    el.append(name);
    layer.append(el);
    labels[id] = { el, anchor: new THREE.Vector3(...spec.at), subs: [] };
  }
  const legend = document.createElement("ul");
  legend.className = "legend3d";
  legend.setAttribute("aria-hidden", "true");
  legend.innerHTML = '<li><i class="read"></i>solo lectura</li><li><i></i>acción de una persona o de la CI</li>';
  stage.append(layer, legend);

  function setSub(id, text) {
    const label = labels[id];
    if (label.text === text) return;
    label.text = text;
    label.width = 0;
    label.subs.forEach((el) => el.remove());
    label.subs = text.split("\n").map((line) => {
      const el = document.createElement("span");
      el.className = "sub";
      el.textContent = line;
      label.el.append(el);
      return el;
    });
  }

  // -- colours ----------------------------------------------------------------------------------
  let colors = palette();
  let sgState = "drift";
  function paint() {
    colors = palette();
    hemi.groundColor.set(colors.ground);
    groundMaterial.opacity = colors.light ? 0.16 : 0.35;
    grid.material.color.set(colors.grid);
    for (const [id, { group }] of Object.entries(pieces)) {
      group.traverse((object) => {
        const role = object.userData.role;
        if (role) object.material.color.set(role === "sg" ? colors[sgState === "drift" ? "alto" : "legit"] : colors[role]);
        if (object.isLineSegments) object.material.color.set(id === "aws" || id === "repo" ? colors.edgeOff : colors.edge);
      });
    }
    for (const beam of Object.values(beams)) {
      beam.line.material.color.set(colors[beam.kind]);
      beam.dots.material.color.set(colors[beam.kind]);
    }
  }
  paint();
  window.matchMedia("(prefers-color-scheme: light)").addEventListener("change", paint);

  // -- camera -----------------------------------------------------------------------------------
  // Each step frames its own pieces, beams and labels: the camera looks from the step's direction
  // at the centre of that set, just far enough back for all of it to fit the stage, whatever its
  // shape. The distance is worked out every frame, so a resize keeps the framing.
  const UP = new THREE.Vector3(0, 1, 0);
  const MARGIN = 0.88; // share of the view the set may fill
  const look = new THREE.Vector3();
  const dir = new THREE.Vector3(0, 0.8, 1).normalize();
  let from = { look: look.clone(), dir: dir.clone(), points: [] };
  let to = from;
  let moveStart = -Infinity;
  const rel = new THREE.Vector3();

  function basis(direction) {
    const forward = direction.clone().negate();
    const right = new THREE.Vector3().crossVectors(forward, UP).normalize();
    return { forward, right, up: new THREE.Vector3().crossVectors(right, forward) };
  }
  function frameFor(step) {
    const points = [];
    const corners = (box) => [0, 1, 2, 3, 4, 5, 6, 7].map((i) => new THREE.Vector3(
      i & 1 ? box.max.x : box.min.x, i & 2 ? box.max.y : box.min.y, i & 4 ? box.max.z : box.min.z));
    for (const id of step.pieces) {
      points.push(...corners(new THREE.Box3().setFromObject(pieces[id].group)));
      points.push(labels[id].anchor.clone().add(new THREE.Vector3(0, 0.7, 0))); // the label sits above
    }
    for (const id of step.beams) points.push(...beams[id].curve.getPoints(12));
    const direction = new THREE.Vector3(...step.view).normalize();
    const { right, up } = basis(direction);
    const centre = new THREE.Box3().setFromPoints(points).getCenter(new THREE.Vector3());
    let [minX, maxX, minY, maxY] = [Infinity, -Infinity, Infinity, -Infinity];
    for (const point of points) {
      rel.subVectors(point, centre);
      const x = rel.dot(right);
      const y = rel.dot(up);
      [minX, maxX, minY, maxY] = [Math.min(minX, x), Math.max(maxX, x), Math.min(minY, y), Math.max(maxY, y)];
    }
    centre.addScaledVector(right, (minX + maxX) / 2).addScaledVector(up, (minY + maxY) / 2);
    return { look: centre, dir: direction, points };
  }
  function distanceFor({ look: target, dir: direction, points }) {
    const { forward, right, up } = basis(direction);
    const tanV = Math.tan(THREE.MathUtils.degToRad(camera.fov) / 2) * MARGIN;
    const tanH = tanV * camera.aspect;
    let distance = 1;
    for (const point of points) {
      rel.subVectors(point, target);
      const depth = rel.dot(forward);
      distance = Math.max(distance, Math.abs(rel.dot(right)) / tanH - depth, Math.abs(rel.dot(up)) / tanV - depth);
    }
    return distance;
  }

  function resize() {
    const { clientWidth: w, clientHeight: h } = stage;
    if (!w || !h) return;
    renderer.setSize(w, h, false);
    Object.values(labels).forEach((label) => { label.width = 0; }); // fonts may change with the width
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
  }
  new ResizeObserver(resize).observe(stage);
  resize();

  // -- one frame ----------------------------------------------------------------------------------
  const projected = new THREE.Vector3();
  let last = performance.now();
  let time = 0;
  function frame(now) {
    const dt = Math.min((now - last) / 1000, 0.1);
    last = now;
    const still = reducedMotion();
    time += still ? 0 : dt;

    const k = ease(Math.min(Math.max((now - moveStart) / MOVE_MS, 0), 1));
    look.lerpVectors(from.look, to.look, k);
    dir.lerpVectors(from.dir, to.dir, k).normalize();
    const distance = k < 1 ? distanceFor(from) + (distanceFor(to) - distanceFor(from)) * k : distanceFor(to);
    camera.position.copy(look).addScaledVector(dir, distance);
    camera.lookAt(look);

    const blend = still ? 1 : 1 - Math.exp(-dt * 7);
    for (const p of Object.values(pieces)) {
      p.level += (p.target - p.level) * blend;
      const opacity = DIM + (1 - DIM) * p.level;
      p.group.traverse((object) => {
        if (object.material) {
          object.material.opacity = object.isLineSegments ? p.level * 0.9 : opacity;
          object.material.depthWrite = opacity > 0.6;
        }
      });
    }
    for (const beam of Object.values(beams)) {
      beam.level += (beam.target - beam.level) * blend;
      const visible = beam.level > 0.01;
      beam.line.visible = beam.dots.visible = visible;
      if (!visible) continue;
      beam.line.material.opacity = beam.level * (beam.kind === "read" ? 0.3 : 0.85);
      beam.dots.material.opacity = beam.level;
      const positions = beam.dots.geometry.attributes.position;
      for (let i = 0; i < beam.count; i++) {
        const u = still ? (i + 0.5) / beam.count : (time * 0.35 + i / beam.count) % 1;
        const point = beam.curve.getPoint(u);
        positions.setXYZ(i, point.x, point.y, point.z);
      }
      positions.needsUpdate = true;
    }
    if (!still) spinner.rotation.y += dt * 0.45;

    renderer.render(scene, camera);

    const w = stage.clientWidth;
    const h = stage.clientHeight;
    for (const label of Object.values(labels)) {
      projected.copy(label.anchor).project(camera);
      // Measured once per caption (and per resize), then kept inside the stage.
      if (!label.width) [label.width, label.height] = [label.el.offsetWidth, label.el.offsetHeight];
      const half = label.width / 2 + 6;
      const x = Math.min(Math.max((projected.x + 1) / 2 * w, half), Math.max(w - half, half));
      const y = Math.max((1 - projected.y) / 2 * h, label.height + 6);
      label.el.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px) translate(-50%, -100%)`;
      label.el.classList.toggle("hidden", projected.z > 1);
    }
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);

  return {
    mode: "3d",
    show(step, { instant = false } = {}) {
      for (const [id, p] of Object.entries(pieces)) {
        p.target = step.pieces.includes(id) ? 1 : 0;
        if (instant) p.level = p.target;
      }
      for (const [id, beam] of Object.entries(beams)) {
        beam.target = step.beams.includes(id) ? 1 : 0;
        if (instant) beam.level = beam.target;
      }
      sgState = step.sg;
      paint();
      for (const [id, label] of Object.entries(labels)) {
        const on = step.pieces.includes(id);
        label.el.classList.toggle("on", on);
        label.el.classList.toggle("off", !on);
        setSub(id, step.subs?.[id] ?? (id === "sg" ? SG_SUB[step.sg] : LABELS[id].sub));
      }
      // Start from where the camera is now (mid-move too), keeping the points it was framing.
      from = { look: look.clone(), dir: dir.clone(), points: to.points };
      to = frameFor(step);
      moveStart = instant ? -Infinity : performance.now();
    },
  };
}

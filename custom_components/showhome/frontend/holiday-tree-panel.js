// Holiday Tree panel: draw on the tree (Draw) and teach HA where each bulb is (Map).
// Plain web component (no build step). HA sets `hass`, `narrow` and `panel` on it.

const BLACK = [0, 0, 0];
const SWATCHES = [
  ["Red", [255, 0, 0]], ["Green", [0, 200, 0]], ["Blue", [0, 0, 255]], ["White", [255, 255, 255]],
  ["Warm", [255, 150, 60]], ["Yellow", [255, 200, 0]], ["Orange", [255, 80, 0]],
  ["Purple", [150, 0, 255]], ["Pink", [255, 40, 150]], ["Cyan", [0, 220, 220]], ["Off", BLACK],
];
const SEND_EVERY_MS = 110; // the tree takes ~8 full frames a second
const MAP_SETTLE_MS = 220; // camera latency after a bulb changes
const MAP_THRESHOLD = 30; // green rise (0-255) that counts as "this bulb lit up"
const MAP_COLOR = [0, 254, 0]; // bulbs light green: tinsel glints and room light are white, so they barely score

const css = `
  :host { display:block; height:100%; background:var(--primary-background-color); color:var(--primary-text-color);
          font-family:var(--paper-font-body1_-_font-family, Roboto, sans-serif); }
  .wrap { max-width:900px; margin:0 auto; padding:12px 16px 32px; box-sizing:border-box; }
  header { display:flex; align-items:center; gap:12px; flex-wrap:wrap; margin-bottom:12px; }
  h1 { font-size:22px; font-weight:500; margin:0; flex:1; }
  .menu { background:none; border:0; color:inherit; font-size:24px; cursor:pointer; }
  .tabs { display:flex; gap:6px; }
  .tab, button.b { border:1px solid var(--divider-color); background:var(--card-background-color);
          color:inherit; border-radius:18px; padding:8px 16px; font-size:15px; cursor:pointer; }
  .tab.on { background:var(--primary-color); color:var(--text-primary-color, #fff); border-color:transparent; }
  button.b.primary { background:var(--primary-color); color:var(--text-primary-color,#fff); border-color:transparent; }
  button.b:disabled { opacity:.5; }
  .card { background:var(--card-background-color); border-radius:12px; padding:12px; margin-bottom:12px; }
  .stage { position:relative; width:100%; touch-action:none; border-radius:10px; overflow:hidden; background:#000; }
  .stage canvas, .stage video { display:block; width:100%; }
  .stage canvas.overlay { position:absolute; inset:0; height:100%; }
  .row { display:flex; gap:8px; flex-wrap:wrap; align-items:center; margin-top:10px; }
  .sw { width:38px; height:38px; border-radius:50%; border:3px solid transparent; cursor:pointer; padding:0; }
  .sw.on { border-color:var(--primary-text-color); }
  .sw.off { background:repeating-linear-gradient(45deg,#333 0 6px,#555 6px 12px) !important; }
  label { display:flex; align-items:center; gap:8px; font-size:14px; }
  .muted { color:var(--secondary-text-color); font-size:14px; line-height:1.45; }
  .bar { height:8px; background:var(--divider-color); border-radius:4px; overflow:hidden; margin-top:10px; }
  .bar > div { height:100%; background:var(--primary-color); width:0; transition:width .2s; }
  select { padding:6px; border-radius:8px; }
  .err { color:var(--error-color); }
`;

class HolidayTreePanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.tab = "draw";
    this.trees = [];
    this.mac = null;
    this.map = null;
    this.colors = [];
    this.brush = [255, 0, 0];
    this.radius = 0.05;
    this.showBack = false;
    this._sending = false;
    this._dirty = false;
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._init();
  }

  set narrow(v) { this._narrow = v; }

  async _init() {
    this._render();
    try {
      this.trees = await this._hass.callWS({ type: "showhome/trees" });
    } catch (e) {
      return this._fail(`Couldn't load trees: ${e.message || e}`);
    }
    if (!this.trees.length) return this._fail("No Holiday ShowHome Wi-Fi tree found yet.");
    this.mac = this.trees[0].mac;
    await this._loadMap();
  }

  async _loadMap() {
    this.map = await this._hass.callWS({ type: "showhome/tree/map", mac: this.mac });
    const n = this.map.lights || 301;
    if (this.colors.length !== n) this.colors = Array.from({ length: n }, () => BLACK.slice());
    this.points = combine(this.map, n);
    this._render();
  }

  _fail(text) {
    this._error = text;
    this._render();
  }

  // ---------- rendering ----------
  _render() {
    const s = this.shadowRoot;
    s.innerHTML = `<style>${css}</style><div class="wrap">
      <header>
        <button class="menu" id="menu" title="Menu">☰</button>
        <h1>Holiday Tree</h1>
        ${this.trees.length > 1 ? `<select id="tree">${this.trees.map(t =>
          `<option value="${t.mac}" ${t.mac === this.mac ? "selected" : ""}>${t.name}</option>`).join("")}</select>` : ""}
        <div class="tabs">
          <button class="tab ${this.tab === "draw" ? "on" : ""}" data-tab="draw">Draw</button>
          <button class="tab ${this.tab === "map" ? "on" : ""}" data-tab="map">Map</button>
        </div>
      </header>
      ${this._error ? `<div class="card err">${this._error}</div>` : ""}
      <div id="body"></div></div>`;
    s.getElementById("menu").onclick = () =>
      this.dispatchEvent(new Event("hass-toggle-menu", { bubbles: true, composed: true }));
    s.querySelectorAll(".tab").forEach(b => b.onclick = () => { this._stopCamera(); this.tab = b.dataset.tab; this._render(); });
    const sel = s.getElementById("tree");
    if (sel) sel.onchange = async () => { this.mac = sel.value; await this._loadMap(); };
    if (!this.map) return;
    if (this.tab === "draw") this._renderDraw(); else this._renderMap();
  }

  // ---------- Draw ----------
  _renderDraw() {
    const body = this.shadowRoot.getElementById("body");
    const mapped = this.points.filter(p => p).length;
    if (!mapped) {
      body.innerHTML = `<div class="card"><p class="muted">Map the tree first, so I know where each bulb is.
        Open the <b>Map</b> tab on your phone, standing in front of the tree.</p>
        <button class="b primary" id="gomap">Map the tree</button></div>`;
      body.querySelector("#gomap").onclick = () => { this.tab = "map"; this._render(); };
      return;
    }
    body.innerHTML = `
      <div class="card">
        <div class="stage" id="stage"><canvas id="bg"></canvas><canvas class="overlay" id="ov"></canvas></div>
        <div class="row" id="sw">${SWATCHES.map(([name, c], i) =>
          `<button class="sw ${name === "Off" ? "off" : ""} ${same(c, this.brush) ? "on" : ""}" title="${name}"
             data-i="${i}" style="background:rgb(${c})"></button>`).join("")}
          <input type="color" id="custom" title="Any colour" value="${hex(this.brush)}">
        </div>
        <div class="row">
          <label>Brush <input type="range" id="radius" min="0.015" max="0.2" step="0.005" value="${this.radius}"></label>
          <label><input type="checkbox" id="back" ${this.showBack ? "checked" : ""}> Back bulbs</label>
        </div>
        <div class="row">
          <button class="b" id="fill">Fill all</button>
          <button class="b" id="clear">All off</button>
          <button class="b" id="resume">Back to effects</button>
        </div>
        <p class="muted">Paint on the photo; the tree follows. ${mapped} of ${this.points.length} bulbs mapped.</p>
      </div>`;
    body.querySelectorAll(".sw").forEach(b => b.onclick = () => { this.brush = SWATCHES[+b.dataset.i][1]; this._renderDraw(); });
    body.querySelector("#custom").oninput = e => { this.brush = unhex(e.target.value); };
    body.querySelector("#radius").oninput = e => { this.radius = +e.target.value; };
    body.querySelector("#back").onchange = e => { this.showBack = e.target.checked; this._paintOverlay(); };
    body.querySelector("#fill").onclick = () => { this.colors = this.colors.map(() => this.brush.slice()); this._changed(); };
    body.querySelector("#clear").onclick = () => { this.colors = this.colors.map(() => BLACK.slice()); this._changed(); };
    body.querySelector("#resume").onclick = () => this._hass.callWS({ type: "showhome/tree/resume", mac: this.mac });
    this._drawBackground();
    const ov = body.querySelector("#ov");
    let down = false;
    const paint = ev => {
      const r = ov.getBoundingClientRect();
      this._paintAt((ev.clientX - r.left) / r.width, (ev.clientY - r.top) / r.height, r.height / r.width);
    };
    ov.onpointerdown = ev => { down = true; ov.setPointerCapture(ev.pointerId); paint(ev); };
    ov.onpointermove = ev => { if (down) paint(ev); };
    ov.onpointerup = ov.onpointercancel = () => { down = false; };
  }

  _drawBackground() {
    const bg = this.shadowRoot.getElementById("bg");
    const photo = this.map.front?.photo;
    const done = (w, h) => {
      const ov = this.shadowRoot.getElementById("ov");
      ov.width = w; ov.height = h;
      this._paintOverlay();
    };
    if (photo) {
      const img = new Image();
      img.onload = () => {
        bg.width = img.width; bg.height = img.height;
        const g = bg.getContext("2d");
        g.filter = "brightness(0.55)";
        g.drawImage(img, 0, 0);
        done(img.width, img.height);
      };
      img.src = photo;
    } else {
      bg.width = 600; bg.height = 800;
      done(600, 800);
    }
  }

  _paintOverlay() {
    const ov = this.shadowRoot.getElementById("ov");
    if (!ov) return;
    const g = ov.getContext("2d");
    g.clearRect(0, 0, ov.width, ov.height);
    const dot = Math.max(4, ov.width / 90);
    this.points.forEach((p, i) => {
      if (!p || (p.back && !this.showBack)) return;
      const c = this.colors[i];
      const x = p.x * ov.width, y = p.y * ov.height;
      g.beginPath();
      g.arc(x, y, dot, 0, Math.PI * 2);
      if (same(c, BLACK)) {
        g.strokeStyle = p.back ? "rgba(255,255,255,.25)" : "rgba(255,255,255,.55)";
        g.setLineDash(p.back ? [2, 2] : []);
        g.lineWidth = 1.5; g.stroke();
      } else {
        g.fillStyle = `rgb(${c})`;
        g.shadowColor = `rgb(${c})`; g.shadowBlur = dot * 2;
        g.globalAlpha = p.back ? 0.5 : 1;
        g.fill();
        g.shadowBlur = 0; g.globalAlpha = 1;
      }
    });
  }

  _paintAt(x, y, aspect) {
    let hit = false;
    this.points.forEach((p, i) => {
      if (!p || (p.back && !this.showBack)) return;
      const dx = p.x - x, dy = (p.y - y) * aspect;
      if (dx * dx + dy * dy <= this.radius * this.radius && !same(this.colors[i], this.brush)) {
        this.colors[i] = this.brush.slice();
        hit = true;
      }
    });
    if (hit) this._changed();
  }

  _changed() {
    this._paintOverlay();
    this._dirty = true;
    this._flush();
  }

  async _flush() {
    if (this._sending || !this._dirty) return;
    this._sending = true;
    this._dirty = false;
    const t = Date.now();
    try {
      await this._hass.callWS({ type: "showhome/tree/pixels", mac: this.mac, colors: this.colors });
    } catch (e) { /* a dropped frame is fine; the next stroke resends everything */ }
    await sleep(Math.max(0, SEND_EVERY_MS - (Date.now() - t)));
    this._sending = false;
    this._flush();
  }

  // ---------- Map ----------
  _renderMap() {
    const body = this.shadowRoot.getElementById("body");
    const side = this._side || "front";
    const have = s => (this.map[s]?.points || []).filter(p => p).length;
    body.innerHTML = `
      <div class="card">
        <p class="muted">Stand back so the <b>whole tree</b> fits in the picture and hold the phone
          <b>still</b> (lean it on something). Dim the room lights if you can. I'll light the bulbs one
          at a time and watch where each one is. Do the <b>front</b>, then walk around and do the <b>back</b>.</p>
        <div class="row">
          <label>Side <select id="side">
            <option value="front" ${side === "front" ? "selected" : ""}>Front (${have("front")} mapped)</option>
            <option value="back" ${side === "back" ? "selected" : ""}>Back (${have("back")} mapped)</option>
          </select></label>
          <button class="b" id="cam">${this._stream ? "Camera on" : "Start camera"}</button>
          <button class="b primary" id="go" ${this._stream && !this._mapping ? "" : "disabled"}>Map this side</button>
          ${this._mapping ? `<button class="b" id="stop">Stop</button>` : ""}
        </div>
        <div class="stage" style="margin-top:10px"><video id="video" playsinline muted></video>
          <canvas class="overlay" id="mov"></canvas></div>
        <div class="bar"><div id="prog"></div></div>
        <p class="muted" id="status">${this._mapStatus || ""}</p>
      </div>`;
    body.querySelector("#side").onchange = e => { this._side = e.target.value; };
    body.querySelector("#cam").onclick = () => this._startCamera();
    body.querySelector("#go").onclick = () => this._runMapping();
    const stop = body.querySelector("#stop");
    if (stop) stop.onclick = () => { this._abort = true; };
    if (this._stream) this._attachVideo();
  }

  async _startCamera() {
    try {
      this._stream = await navigator.mediaDevices.getUserMedia({
        video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 960 } },
        audio: false,
      });
    } catch (e) {
      this._mapStatus = `Camera blocked: ${e.message || e}. Open HA over its https:// (Tailscale) address.`;
      return this._renderMap();
    }
    this._mapStatus = "Point the camera at the tree, then tap Map this side.";
    this._renderMap();
  }

  _attachVideo() {
    const v = this.shadowRoot.getElementById("video");
    v.srcObject = this._stream;
    v.play();
  }

  _stopCamera() {
    if (this._stream) this._stream.getTracks().forEach(t => t.stop());
    this._stream = null;
    this._abort = true;
  }

  async _lights(colors) { // one colour per bulb: the tree's multi-range "sections" command only applies its first range
    await this._hass.callWS({ type: "showhome/tree/pixels", mac: this.mac, colors });
  }

  async _runMapping() {
    const n = this.map.lights || 301;
    const side = this._side || "front";
    this._mapping = true; this._abort = false;
    this._renderMap(); // re-creates the video element; grab it after this
    const video = this.shadowRoot.getElementById("video");
    await sleep(300);
    const mov = this.shadowRoot.getElementById("mov");
    const W = 320, H = Math.round(W * video.videoHeight / video.videoWidth);
    const work = document.createElement("canvas");
    work.width = W; work.height = H;
    const g = work.getContext("2d", { willReadFrequently: true });
    mov.width = W; mov.height = H;
    const og = mov.getContext("2d");
    const grab = () => { g.drawImage(video, 0, 0, W, H); return g.getImageData(0, 0, W, H).data.slice(); };
    const status = t => { this._mapStatus = t; const el = this.shadowRoot.getElementById("status"); if (el) el.textContent = t; };
    const prog = f => { const el = this.shadowRoot.getElementById("prog"); if (el) el.style.width = `${Math.round(f * 100)}%`; };

    const points = new Array(n).fill(null);
    const all = c => new Array(n).fill(c);
    const only = i => { const f = all(BLACK); f[i] = MAP_COLOR; return f; };
    try {
      status("Turning everything off…");
      await this._lights(all(BLACK));
      await sleep(900);
      let dark = average([grab(), (await sleep(80), grab()), (await sleep(80), grab())]);
      for (let i = 0; i < n; i++) {
        if (this._abort) throw new Error("stopped");
        await this._lights(only(i));
        await sleep(MAP_SETTLE_MS);
        const f = grab();
        const hit = brightest(greenRise(f, dark), W, H);
        if (hit) {
          points[i] = [hit.x / W, hit.y / H, Math.round(hit.strength)];
          og.fillStyle = "#4f4"; og.beginPath(); og.arc(hit.x, hit.y, 2.5, 0, 7); og.fill();
        }
        if (i % 50 === 49) { // the camera's exposure drifts; refresh the dark reference now and then
          await this._lights(all(BLACK));
          await sleep(MAP_SETTLE_MS);
          dark = grab();
        }
        prog((i + 1) / n);
        status(`Bulb ${i + 1} of ${n} — found ${points.filter(p => p).length}`);
      }
      status("Taking a photo of the tree…");
      await this._lights(all([90, 60, 25]));
      await sleep(1200);
      const photo = snapshot(video, 900);
      await this._hass.callWS({ type: "showhome/tree/map/save", mac: this.mac, side, points, photo });
      const found = points.filter(p => p).length;
      status(`Saved: ${found} of ${n} bulbs found on the ${side}.` +
        (side === "front" ? " Now walk around and map the back." : " All done — try the Draw tab."));
      await this._loadMap();
    } catch (e) {
      status(e.message === "stopped" ? "Stopped." : `Mapping failed: ${e.message || e}`);
    } finally {
      this._mapping = false;
      this._hass.callWS({ type: "showhome/tree/resume", mac: this.mac }).catch(() => {});
      if (this.tab === "map") this._renderMap();
    }
  }

  disconnectedCallback() { this._stopCamera(); }
}

// ---------- helpers ----------
const sleep = ms => new Promise(r => setTimeout(r, ms));
const same = (a, b) => a[0] === b[0] && a[1] === b[1] && a[2] === b[2];
const hex = c => "#" + c.map(v => v.toString(16).padStart(2, "0")).join("");
const unhex = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));

function average(frames) {
  const out = new Uint8ClampedArray(frames[0].length);
  for (let i = 0; i < out.length; i++) { let s = 0; for (const f of frames) s += f[i]; out[i] = s / frames.length; }
  return out;
}

// How much greener each pixel got than in the dark frame (white changes add to every channel and cancel out).
function greenRise(f, dark) {
  const out = new Float32Array(f.length / 4);
  for (let i = 0, j = 0; i < f.length; i += 4, j++) {
    const r = f[i] - dark[i], g = f[i + 1] - dark[i + 1], b = f[i + 2] - dark[i + 2];
    out[j] = g - (Math.max(r, 0) + Math.max(b, 0)) / 2;
  }
  return out;
}

// Where did it get greener? Weighted centre of the pixels near the strongest rise, or null.
function brightest(rise, W, H) {
  let best = 0, bi = -1;
  for (let i = 0; i < rise.length; i++) if (rise[i] > best) { best = rise[i]; bi = i; }
  if (best < MAP_THRESHOLD) return null;
  const bx = bi % W, by = (bi / W) | 0, cut = best * 0.6;
  let sx = 0, sy = 0, sw = 0;
  for (let y = Math.max(0, by - 8); y < Math.min(H, by + 9); y++)
    for (let x = Math.max(0, bx - 8); x < Math.min(W, bx + 9); x++) {
      const d = rise[y * W + x];
      if (d >= cut) { sx += x * d; sy += y * d; sw += d; }
    }
  return { x: sx / sw, y: sy / sw, strength: best };
}

function snapshot(video, maxW) {
  const w = Math.min(maxW, video.videoWidth), h = Math.round(w * video.videoHeight / video.videoWidth);
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  c.getContext("2d").drawImage(video, 0, 0, w, h);
  return c.toDataURL("image/jpeg", 0.72);
}

// One position per bulb on the front photo. Front bulbs as seen; back-only bulbs mirrored onto the front
// (scaled by each side's spread of bulbs); bulbs nobody saw are placed between their string neighbours.
function combine(map, n) {
  const front = map.front?.points || [], back = map.back?.points || [];
  const box = pts => {
    const v = pts.filter(p => p);
    if (!v.length) return null;
    const xs = v.map(p => p[0]), ys = v.map(p => p[1]);
    const x0 = Math.min(...xs), y0 = Math.min(...ys);
    return { x0, y0, w: Math.max(...xs) - x0 || 1, h: Math.max(...ys) - y0 || 1 };
  };
  const fb = box(front) || box(back), bb = box(back);
  const out = new Array(n).fill(null);
  // Seen from both sides? It's on the side that saw it brighter (shining through the branches is dimmer).
  const backWins = (f, b) => f && b && f[2] != null && b[2] != null && b[2] > f[2];
  for (let i = 0; i < n; i++) {
    if (front[i] && !backWins(front[i], back[i])) out[i] = { x: front[i][0], y: front[i][1], back: false };
    else if (back[i] && fb && bb) out[i] = {
      x: fb.x0 + (1 - (back[i][0] - bb.x0) / bb.w) * fb.w,
      y: fb.y0 + ((back[i][1] - bb.y0) / bb.h) * fb.h, back: true };
  }
  for (let i = 0; i < n; i++) {
    if (out[i]) continue;
    let a = i - 1, b = i + 1;
    while (a >= 0 && !out[a]) a--;
    while (b < n && !out[b]) b++;
    if (a >= 0 && b < n && b - a < 12) {
      const t = (i - a) / (b - a);
      out[i] = { x: out[a].x + (out[b].x - out[a].x) * t, y: out[a].y + (out[b].y - out[a].y) * t,
                 back: out[a].back && out[b].back, guess: true };
    }
  }
  return out;
}

customElements.define("holiday-tree-panel", HolidayTreePanel);

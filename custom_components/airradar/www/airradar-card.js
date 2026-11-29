const TILE = 256;
const EARTH_KM = 40075.017;
const MAX_LATITUDE = 85.05112878;
const LABELS = {
  fr: {
    radar: "Radar aérien", map: "Carte des avions autour du domicile",
    live: "En direct", degraded: "Flux perturbé", unavailable: "Flux indisponible",
    settings: "Entité radar introuvable", home: "Domicile", ring: "Zone d’alerte",
    in: "Agrandir", out: "Réduire", tracks: "Avions visibles",
    none: "Aucun avion dans le dernier relevé", waiting: "En attente d’une position récente",
    recent: "Derniers passages", count: "Aujourd’hui", closest: "Au plus près",
    noPass: "Aucun passage enregistré", local: "Passages du CYD", since: "Dernier relevé",
    noMap: "Fond de carte indisponible", nice: "Nom de l’entité AirRadar requis",
  },
  en: {
    radar: "Air radar", map: "Aircraft map around home",
    live: "Live", degraded: "Feed interrupted", unavailable: "Feed unavailable",
    settings: "Radar entity not found", home: "Home", ring: "Alert zone",
    in: "Zoom in", out: "Zoom out", tracks: "Visible aircraft",
    none: "No aircraft in the latest update", waiting: "Waiting for a fresh position",
    recent: "Recent passages", count: "Today", closest: "Closest passage",
    noPass: "No recorded passages", local: "CYD passages", since: "Last update",
    noMap: "Basemap unavailable", nice: "An AirRadar entity is required",
  },
};

function worldPoint(latitude, longitude, zoom) {
  const scale = TILE * 2 ** zoom;
  const radians = Math.max(-MAX_LATITUDE, Math.min(MAX_LATITUDE, latitude)) * Math.PI / 180;
  return [
    (longitude + 180) / 360 * scale,
    (1 - Math.asinh(Math.tan(radians)) / Math.PI) / 2 * scale,
  ];
}

function appendText(parent, tag, className, text) {
  const item = document.createElement(tag);
  item.className = className;
  item.textContent = text;
  parent.append(item);
  return item;
}

function validPoint(latitude, longitude) {
  return Number.isFinite(latitude) && Math.abs(latitude) <= 90
    && Number.isFinite(longitude) && Math.abs(longitude) <= 180;
}

class AirRadarCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `
      <style>
        :host { display: block; color: var(--primary-text-color, #20323a); }
        ha-card { display: block; overflow: hidden; background: var(--ha-card-background, var(--card-background-color, #fff)); }
        h2, h3, p { margin: 0; }
        header, footer { padding: 16px; }
        header { display: flex; gap: 12px; align-items: flex-start; justify-content: space-between; flex-wrap: wrap; }
        h2 { font-size: 1.2rem; font-weight: 600; }
        h3 { font-size: 1rem; font-weight: 600; }
        .caption, .summary { color: var(--secondary-text-color, #4e626b); font-size: .85rem; }
        .status { display: inline-flex; align-items: center; gap: 6px; font-size: .85rem; }
        .status::before { content: ""; width: 8px; height: 8px; border-radius: 50%; background: #ba4a36; }
        .status[data-state="live"]::before { background: #22865c; }
        .status[data-state="degraded"]::before { background: #b36c11; }
        #map { position: relative; isolation: isolate; height: clamp(280px, 62vw, 450px); overflow: hidden; background: #152f3e; }
        #map.offline { background: radial-gradient(ellipse at center, #224a56, #112531); }
        .layer, #tiles::after { position: absolute; inset: 0; }
        #tiles::after { content: ""; background: #14394326; pointer-events: none; }
        #tiles img { position: absolute; width: 256px; height: 256px; max-width: none; }
        #targets { pointer-events: none; }
        #ring { position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%); box-sizing: border-box;
          border: 2px dashed #007c80; border-radius: 50%; background: #33b9b123; box-shadow: 0 0 0 1px #ffffffb3; }
        #home { position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%); display: grid; place-items: center;
          border: 2px solid white; border-radius: 50%; width: 16px; height: 16px; background: #007577; color: #fff; }
        .target, .zoom { font: inherit; color: #153743; background: #fff; border: 1px solid #69858c; cursor: pointer; }
        .target { position: absolute; transform: translate(-50%, -50%); border-radius: 50%; width: 34px; height: 34px;
          display: grid; place-items: center; pointer-events: auto; box-shadow: 0 1px 4px #15313a80; }
        .target:hover, .target[aria-pressed="true"] { background: #006e73; color: #fff; z-index: 1; }
        .target:focus-visible, .zoom:focus-visible { outline: 3px solid #f1a734; outline-offset: 2px; z-index: 2; }
        .arrow { font-size: 1.05rem; line-height: 1; }
        .controls { position: absolute; z-index: 2; top: 10px; right: 10px; display: flex; gap: 4px; }
        .zoom { width: 38px; height: 38px; border-radius: 5px; font-size: 1.2rem; }
        #attribution, #range, #map-note { position: absolute; padding: 4px 7px; border-radius: 3px; font-size: .72rem;
          color: #203943; background: #ffffffed; }
        #attribution { bottom: 6px; right: 6px; }
        #attribution a { color: inherit; }
        #range { bottom: 6px; left: 6px; }
        #map-note { top: 10px; left: 10px; }
        [hidden] { display: none !important; }
        footer { display: grid; gap: 11px; }
        #selected { min-height: 1lh; overflow-wrap: anywhere; }
        .flight { font-variant-numeric: tabular-nums; }
        ol { display: grid; gap: 7px; list-style: none; margin: 0; padding: 0; }
        li { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 10px; font-size: .9rem; }
        li > span:first-child { overflow-wrap: anywhere; }
        @media (pointer: coarse) { .target, .zoom { width: 44px; height: 44px; } }
      </style>
      <ha-card>
        <header>
          <div><h2></h2><p class="caption" id="feed"></p></div>
          <p class="status" role="status"></p>
        </header>
        <div id="map" role="region">
          <div id="tiles" class="layer" aria-hidden="true"></div>
          <div id="ring" aria-hidden="true"></div>
          <div id="home" aria-hidden="true"></div>
          <div id="targets" class="layer"></div>
          <div class="controls">
            <button type="button" class="zoom" id="less">−</button>
            <button type="button" class="zoom" id="more">+</button>
          </div>
          <span id="map-note" hidden></span>
          <span id="range"></span>
          <span id="attribution"><a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">© OpenStreetMap</a></span>
        </div>
        <footer>
          <p id="selected" class="flight" aria-live="polite"></p>
          <h3></h3>
          <p class="summary" id="summary"></p>
          <ol id="passages"></ol>
        </footer>
      </ha-card>
    `;
    this.el = Object.fromEntries(
      [...this.shadowRoot.querySelectorAll("[id], h2, h3, .status")]
        .map(node => [node.id || node.className || node.tagName, node])
    );
    this.markers = new Map();
    this.resize = new ResizeObserver(() => this.drawMap());
    this.el.less.addEventListener("click", () => this.changeZoom(-1));
    this.el.more.addEventListener("click", () => this.changeZoom(1));
  }

  setConfig(config) {
    if (!config?.entity) throw new Error(LABELS.en.nice);
    this.config = config;
    this.render();
  }

  set hass(hass) {
    const entity = this.config && hass.states[this.config.entity];
    const changed = entity !== this.entity || hass.language !== this.app?.language;
    this.entity = entity;
    this.app = hass;
    if (changed) this.render();
  }

  connectedCallback() {
    this.resize.observe(this.el.map);
    this.render();
  }

  disconnectedCallback() {
    this.resize.disconnect();
  }

  getCardSize() { return 8; }

  render() {
    if (!this.config || !this.app) return;
    const entity = this.app.states[this.config.entity];
    this.data = entity?.attributes || {};
    this.text = LABELS[this.app.language?.split("-")[0]] || LABELS.en;
    this.locale = this.app.language || "en";
    const state = ["live", "degraded"].includes(entity?.state) ? entity.state : "unavailable";
    this.el.H2.textContent = this.config.title || this.text.radar;
    this.el.H3.textContent = this.text.recent;
    this.el.map.setAttribute("aria-label", this.text.map);
    this.el.targets.setAttribute("aria-label", this.text.tracks);
    this.el.less.setAttribute("aria-label", this.text.out);
    this.el.more.setAttribute("aria-label", this.text.in);
    this.el.status.dataset.state = state;
    this.el.status.textContent = entity ? this.text[state] : this.text.settings;
    this.el.status.title = this.data.last_error || "";
    this.el.feed.textContent = [
      this.data.adsb_provider,
      this.data.last_success && `${this.text.since} ${this.formatTime(this.data.last_success)}`,
      this.data.passage_source === "cyd" && this.text.local,
    ].filter(Boolean).join(" · ");
    this.planes = state === "unavailable" || !Array.isArray(this.data.aircraft) ? [] : this.data.aircraft;
    this.el.attribution.hidden = this.config.tiles !== true;
    this.drawPassages();
    this.drawMap();
    this.drawSelection();
  }

  formatTime(timestamp) {
    const date = new Date(timestamp);
    if (!Number.isFinite(date.getTime())) return "";
    return new Intl.DateTimeFormat(this.locale, {
      hour: "2-digit", minute: "2-digit", timeZone: this.app.config?.time_zone,
    }).format(date);
  }

  km(value) {
    return Number.isFinite(value)
      ? `${new Intl.NumberFormat(this.locale, { maximumFractionDigits: 2 }).format(value)} km`
      : "—";
  }

  drawPassages() {
    const passages = Array.isArray(this.data.recent_passages) ? this.data.recent_passages.slice(0, 5) : [];
    this.el.passages.replaceChildren();
    for (const passage of passages) {
      const row = document.createElement("li");
      appendText(row, "span", "flight", [passage.callsign, passage.route].filter(Boolean).join(" · "));
      appendText(row, "span", "caption", [this.km(passage.min_distance_km), this.formatTime(passage.detected_at)].join(" · "));
      this.el.passages.append(row);
    }
    this.el.summary.textContent = [
      this.text.count, this.data.passages_today ?? 0,
      this.data.closest_today ? `${this.text.closest} ${this.km(this.data.closest_today.min_distance_km)}` : this.text.noPass,
    ].join(" · ");
  }

  changeZoom(delta) {
    this.manualZoom = Math.max(2, Math.min(16, this.zoom + delta));
    this.drawMap();
    this.drawSelection();
  }

  drawMap() {
    if (!this.data || !this.text) return;
    const [latitude, longitude] = this.data.center || [];
    const width = this.el.map.clientWidth;
    const height = this.el.map.clientHeight;
    if (!width || !height) return;
    if (!validPoint(latitude, longitude)) {
      this.el.map.classList.add("offline");
      this.el.home.hidden = true;
      this.el.ring.hidden = true;
      this.el.less.disabled = this.el.more.disabled = true;
      this.el.range.textContent = "";
      this.el.tiles.replaceChildren();
      this.tilesKey = null;
      this.drawTargets(() => null, width, height);
      return;
    }

    const radius = Number(this.data.distance_limit_km) || 2;
    const circumference = EARTH_KM * Math.cos(Math.min(MAX_LATITUDE, Math.abs(latitude)) * Math.PI / 180);
    const zoom = this.manualZoom ?? Math.floor(Math.log2(Math.min(width, height) * 0.43 * circumference / (radius + 4) / TILE));
    this.zoom = Math.max(2, Math.min(16, zoom));
    const pixelsPerKm = TILE * 2 ** this.zoom / circumference;
    const [centerX, centerY] = worldPoint(latitude, longitude, this.zoom);
    const world = TILE * 2 ** this.zoom;

    this.el.home.hidden = false;
    this.el.home.title = this.text.home;
    this.el.ring.hidden = false;
    this.el.ring.title = this.text.ring;
    this.el.ring.style.width = this.el.ring.style.height = `${2 * radius * pixelsPerKm}px`;
    this.el.range.textContent = `${this.text.ring} · ${this.km(radius)}`;
    this.el.less.disabled = this.zoom <= 2;
    this.el.more.disabled = this.zoom >= 16;

    this.drawTiles(centerX - width / 2, centerY - height / 2, width, height);
    this.drawTargets(plane => {
      if (!validPoint(plane.lat, plane.lon)) return null;
      const [x, y] = worldPoint(plane.lat, plane.lon, this.zoom);
      return [width / 2 + ((x - centerX + 1.5 * world) % world) - world / 2, height / 2 + y - centerY];
    }, width, height);
  }

  drawTiles(left, top, width, height) {
    const enabled = this.config.tiles === true;
    const key = `${enabled}/${this.zoom}/${left}/${top}/${width}/${height}`;
    if (key === this.tilesKey) return;
    this.tilesKey = key;
    this.el.tiles.replaceChildren();
    this.el.map.classList.toggle("offline", !enabled);
    this.el["map-note"].hidden = true;
    if (!enabled) return;

    const fragment = document.createDocumentFragment();
    const total = 2 ** this.zoom;
    const bottom = Math.min(total - 1, Math.floor((top + height) / TILE));
    for (let row = Math.max(0, Math.floor(top / TILE)); row <= bottom; row += 1) {
      for (let col = Math.floor(left / TILE); col <= Math.floor((left + width) / TILE); col += 1) {
        const image = document.createElement("img");
        const wrapped = ((col % total) + total) % total;
        image.alt = "";
        image.decoding = "async";
        // OpenStreetMap requires a referrer. Send only the dashboard's origin.
        image.referrerPolicy = "strict-origin-when-cross-origin";
        image.src = `https://tile.openstreetmap.org/${this.zoom}/${wrapped}/${row}.png`;
        image.style.left = `${col * TILE - left}px`;
        image.style.top = `${row * TILE - top}px`;
        image.addEventListener("error", () => {
          if (key !== this.tilesKey) return;
          this.el["map-note"].textContent = this.text.noMap;
          this.el["map-note"].hidden = false;
        });
        fragment.append(image);
      }
    }
    this.el.tiles.append(fragment);
  }

  drawTargets(project, width, height) {
    const visible = new Set();
    for (const plane of this.planes) {
      const position = project(plane);
      if (!position) continue;
      const [x, y] = position;
      if (x < 18 || y < 18 || x > width - 18 || y > height - 18) continue;
      visible.add(plane.id);

      let node = this.markers.get(plane.id);
      if (!node) {
        node = document.createElement("button");
        node.type = "button";
        node.className = "target";
        const arrow = appendText(node, "span", "arrow", "▲");
        arrow.setAttribute("aria-hidden", "true");
        node.addEventListener("click", () => {
          this.selected = plane.id;
          this.drawSelection();
        });
        this.markers.set(plane.id, node);
        this.el.targets.append(node);
      }
      node.style.left = `${x}px`;
      node.style.top = `${y}px`;
      node.firstElementChild.textContent = Number.isFinite(plane.heading_deg) ? "▲" : "●";
      node.firstElementChild.style.transform = `rotate(${Number(plane.heading_deg) || 0}deg)`;
      node.setAttribute("aria-label", `${plane.callsign} · ${this.km(plane.distance_km)}`);
      node.title = plane.callsign;
    }
    for (const [id, node] of this.markers) {
      if (visible.has(id)) continue;
      node.remove();
      this.markers.delete(id);
    }
  }

  drawSelection() {
    const selected = this.planes.find(plane => plane.id === this.selected) || this.planes[0];
    for (const [id, node] of this.markers) node.setAttribute("aria-pressed", String(id === selected?.id));
    this.el.selected.textContent = selected
      ? [selected.callsign, this.km(selected.distance_km),
        Number.isFinite(selected.altitude_m) && `${selected.altitude_m} m`,
        Number.isFinite(selected.heading_deg) && `${selected.heading_deg}°`].filter(Boolean).join(" · ")
      : this.el.status.dataset.state === "unavailable" ? this.text.waiting : this.text.none;
  }
}

if (!customElements.get("airradar-card")) {
  customElements.define("airradar-card", AirRadarCard);
  window.customCards ||= [];
  window.customCards.push({ type: "airradar-card", name: "AirRadar", description: "Nearby aircraft and flight passages" });
}

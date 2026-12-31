/* Tuya Vacuum Local — Lovelace card + sidebar panel.
 *
 *   type: custom:tuya-vacuum-card
 *   entity: vacuum.xxx          # required
 *   map_entity: image.xxx_map   # optional, auto-detected from the device
 *   title: Orsetto              # optional
 *   show_map: true              # optional
 */

const VERSION = "2.5.5";

const I18N = {
  it: {
    status: {
      charging: "In carica", charge_done: "Carico", standby: "In attesa", sleep: "Riposo",
      smart: "Pulizia", cleaning: "Pulizia", select_room: "Pulizia stanze", selectroom: "Pulizia stanze",
      zone_clean: "Pulizia zona", part_clean: "Pulizia parziale", repositing: "Mi localizzo…",
      goto_charge: "Torno alla base", paused: "In pausa", fault: "Errore",
      goto_pos: "In movimento", amicro_collect_dust: "Svuotamento", unavailable: "Non disponibile",
    },
    whole_home: "Tutta la casa", rooms_selected: (n) => `${n} ${n === 1 ? "stanza" : "stanze"}`,
    start: "Avvia", pause: "Pausa", resume: "Riprendi", dock: "Base", locate: "Trova", stop: "Stop",
    mode: "Modalità", vacuum: "Aspira", mop: "Lava", both: "Aspira + lava",
    suction: "Aspirazione", water: "Acqua", passes: "Passate",
    suction_opts: { gentle: "Eco", normal: "Normale", strong: "Alto", max: "Max" },
    water_opts: { low: "Bassa", medium: "Media", high: "Alta" },
    clear: "Deseleziona", no_map: "Mappa non ancora disponibile", area: "m²", minutes: "min",
    tap_hint: "Tocca le stanze sulla mappa per sceglierle (l'ordine conta)",
    path_from: "Percorso: ultima pulizia completata", no_path: "Nessun percorso (in pulizia o non ancora caricato)",
    live: "LIVE", live_caption: "Mappa in tempo reale", live_stale: "Live in attesa di dati", updated: "aggiornata alle",
    edit: "Modifica", water_off: "Senza acqua", water_lvl: "Acqua", passes_n: (n) => `${n}×`, reset: "Ripristina",
  },
  en: {
    status: {
      charging: "Charging", charge_done: "Charged", standby: "Idle", sleep: "Sleeping",
      smart: "Cleaning", cleaning: "Cleaning", select_room: "Cleaning rooms", selectroom: "Cleaning rooms",
      zone_clean: "Zone cleaning", part_clean: "Partial cleaning", repositing: "Locating…",
      goto_charge: "Returning", paused: "Paused", fault: "Error",
      goto_pos: "Moving", amicro_collect_dust: "Emptying", unavailable: "Unavailable",
    },
    whole_home: "Whole home", rooms_selected: (n) => `${n} room${n === 1 ? "" : "s"}`,
    start: "Start", pause: "Pause", resume: "Resume", dock: "Dock", locate: "Locate", stop: "Stop",
    mode: "Mode", vacuum: "Vacuum", mop: "Mop", both: "Vacuum + mop",
    suction: "Suction", water: "Water", passes: "Passes",
    suction_opts: { gentle: "Eco", normal: "Normal", strong: "High", max: "Max" },
    water_opts: { low: "Low", medium: "Medium", high: "High" },
    clear: "Clear", no_map: "Map not available yet", area: "m²", minutes: "min",
    tap_hint: "Tap rooms on the map to select them (order matters)",
    path_from: "Path: last completed cleaning", no_path: "No path (cleaning or not uploaded yet)",
    live: "LIVE", live_caption: "Live map", live_stale: "Live map waiting for data", updated: "updated at",
    edit: "Edit", water_off: "No water", water_lvl: "Water", passes_n: (n) => `${n}×`, reset: "Reset",
  },
};

const ROOM_COLORS = ["#7aa7f5", "#f2a37e", "#8fcf74", "#e98fc7", "#a98ff0", "#f5c95b", "#5fc9c4", "#e07f7f"];

const ICONS = {
  play: "M8,5.14V19.14L19,12.14L8,5.14Z",
  pause: "M14,19H18V5H14M6,19H10V5H6V19Z",
  home: "M10,20V14H14V20H19V12H22L12,3L2,12H5V20H10Z",
  locate: "M12,8A4,4 0 0,1 16,12A4,4 0 0,1 12,16A4,4 0 0,1 8,12A4,4 0 0,1 12,8M3.05,13H1V11H3.05C3.5,6.83 6.83,3.5 11,3.05V1H13V3.05C17.17,3.5 20.5,6.83 20.95,11H23V13H20.95C20.5,17.17 17.17,20.5 13,20.95V23H11V20.95C6.83,20.5 3.5,17.17 3.05,13M12,5A7,7 0 0,0 5,12A7,7 0 0,0 12,19A7,7 0 0,0 19,12A7,7 0 0,0 12,5Z",
  stop: "M18,18H6V6H18V18Z",
  battery: "M16,20H8V6H16M16.67,4H15V2H9V4H7.33A1.33,1.33 0 0,0 6,5.33V20.67C6,21.4 6.6,22 7.33,22H16.67A1.33,1.33 0 0,0 18,20.67V5.33C18,4.6 17.4,4 16.67,4Z",
  bolt: "M11,15H6L13,1V9H18L11,23V15Z",
  close: "M19,6.41L17.59,5L12,10.59L6.41,5L5,6.41L10.59,12L5,17.59L6.41,19L12,13.41L17.59,19L19,17.59L13.41,12L19,6.41Z",
};

const icon = (name, size = 22) =>
  `<svg viewBox="0 0 24 24" width="${size}" height="${size}" aria-hidden="true"><path fill="currentColor" d="${ICONS[name]}"/></svg>`;

const CLEANING = new Set(["smart", "cleaning", "select_room", "selectroom", "zone_clean", "part_clean", "goto_pos", "repositing"]);

class TuyaVacuumCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._selected = [];
    this._roomOpts = {};      // per-room overrides, only for rooms the user edited
    this._global = null;      // whole-home override, null = robot's current settings
    this._open = null;        // which summary row is expanded ("global" or a room id)
    this._busy = null;
    this._built = false;
  }

  static getStubConfig(hass) {
    const ent = Object.keys(hass.states).find(
      (e) => e.startsWith("vacuum.") && hass.entities?.[e]?.platform === "tuya_vacuum");
    return { entity: ent || "vacuum.robot" };
  }

  setConfig(config) {
    if (!config || !config.entity) throw new Error("entity is required");
    this._config = { show_map: true, ...config };
    this._built = false;
  }

  getCardSize() { return this._config?.show_map === false ? 4 : 9; }

  disconnectedCallback() { clearTimeout(this._staleTimer); }

  set hass(hass) {
    this._hass = hass;
    if (!this._config) return;
    if (!this._built) this._build();
    this._update();
  }

  get t() {
    const lang = (this._hass?.locale?.language || this._hass?.language || "en").slice(0, 2);
    return I18N[lang] || I18N.en;
  }

  get _mapEntityId() {
    if (this._config.map_entity) return this._config.map_entity;
    const ents = this._hass.entities || {};
    const dev = ents[this._config.entity]?.device_id;
    return Object.keys(ents).find((e) => e.startsWith("image.") && dev && ents[e].device_id === dev);
  }

  _build() {
    this._built = true;
    this.shadowRoot.innerHTML = `
      <style>${STYLE}</style>
      <ha-card>
        <div class="head">
          <div class="title">
            <div class="name"></div>
            <div class="status"><span class="dot"></span><span class="status-text"></span></div>
          </div>
          <div class="stats">
            <span class="stat area"></span>
            <span class="stat battery"></span>
          </div>
        </div>
        <div class="map-wrap">
          <div class="viewport">
            <div class="live-badge" hidden><span class="pulse"></span><span class="live-text"></span></div>
            <div class="map">
              <img alt="" draggable="false">
              <svg class="overlay" preserveAspectRatio="xMidYMid meet"></svg>
            </div>
            <div class="zoom-ctl">
              <button class="zin" aria-label="Zoom in">+</button>
              <button class="zout" aria-label="Zoom out">−</button>
              <button class="zreset" aria-label="Reset zoom">⤢</button>
            </div>
          </div>
          <div class="no-map"></div>
        </div>
        <div class="map-caption"></div>
        <div class="rooms"></div>
        <div class="hint"></div>
        <div class="options"></div>
        <div class="actions">
          <button class="act secondary dock">${icon("home")}<span></span></button>
          <button class="act primary main">${icon("play", 26)}<span></span></button>
          <button class="act secondary locate">${icon("locate")}<span></span></button>
        </div>
      </ha-card>`;
    const $ = (s) => this.shadowRoot.querySelector(s);
    this.$ = $;
    $(".main").addEventListener("click", () => this._onMain());
    $(".dock").addEventListener("click", () => this._call("vacuum", "return_to_base"));
    $(".locate").addEventListener("click", () => this._call("vacuum", "locate"));
    $(".overlay").addEventListener("click", (e) => {
      if (this._dragged) return;
      const g = e.target.closest("[data-room]");
      if (g) this._toggle(g.dataset.room);
    });
    this._initZoom();
    $(".rooms").addEventListener("click", (e) => {
      const b = e.target.closest("[data-room]");
      if (b) this._toggle(b.dataset.room);
      if (e.target.closest(".clear")) { this._selected = []; this._update(); }
    });
  }

  /* ── zoom & pan: wheel, pinch, drag, double-tap, buttons ── */
  _initZoom() {
    const vp = this.$(".viewport"), map = this.$(".map");
    this._z = { s: 1, x: 0, y: 0 };
    const pointers = new Map();
    let start = null;
    const apply = () => {
      const { s, x, y } = this._z;
      map.style.transform = `translate(${x}px, ${y}px) scale(${s})`;
      vp.classList.toggle("zoomed", s > 1.01);
    };
    const clamp = () => {
      const r = vp.getBoundingClientRect(), z = this._z;
      z.s = Math.min(6, Math.max(1, z.s));
      const maxX = 0, minX = r.width - r.width * z.s, maxY = 0, minY = r.height - r.height * z.s;
      z.x = Math.min(maxX, Math.max(minX, z.x));
      z.y = Math.min(maxY, Math.max(minY, z.y));
      if (z.s === 1) { z.x = 0; z.y = 0; }
    };
    const zoomAt = (factor, cx, cy) => {
      const r = vp.getBoundingClientRect(), z = this._z;
      const px = cx - r.left, py = cy - r.top;
      const ns = Math.min(6, Math.max(1, z.s * factor));
      z.x = px - (px - z.x) * (ns / z.s);
      z.y = py - (py - z.y) * (ns / z.s);
      z.s = ns; clamp(); apply();
    };
    this._zoomAt = zoomAt;
    vp.addEventListener("wheel", (e) => {
      e.preventDefault();
      zoomAt(Math.exp(-e.deltaY * (e.deltaMode ? 0.05 : 0.0025)), e.clientX, e.clientY);
    }, { passive: false });
    vp.addEventListener("pointerdown", (e) => {
      if (e.target.closest(".zoom-ctl")) return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      this._dragged = false;
      start = { z: { ...this._z }, pts: new Map(pointers) };
      // No pointer capture here: Chrome then retargets the click to the viewport
      // and room taps on the overlay stop working. Capture once a drag starts.
    });
    const capture = () => { for (const id of pointers.keys()) { try { vp.setPointerCapture(id); } catch (_) { /* gone */ } } };
    vp.addEventListener("pointermove", (e) => {
      if (!pointers.has(e.pointerId) || !start) return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      const pts = [...pointers.values()], init = [...start.pts.values()];
      if (pts.length >= 2 && init.length >= 2) {
        const d0 = Math.hypot(init[0].x - init[1].x, init[0].y - init[1].y) || 1;
        const d1 = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
        const cx = (pts[0].x + pts[1].x) / 2, cy = (pts[0].y + pts[1].y) / 2;
        this._z = { ...start.z };
        zoomAt(d1 / d0, cx, cy);
        if (!this._dragged) capture();
        this._dragged = true;
      } else if (pts.length === 1 && this._z.s > 1) {
        const p0 = init[0];
        const dx = pts[0].x - p0.x, dy = pts[0].y - p0.y;
        if (!this._dragged && Math.abs(dx) + Math.abs(dy) > 6) { this._dragged = true; capture(); }
        this._z.x = start.z.x + dx; this._z.y = start.z.y + dy;
        clamp(); apply();
      }
    });
    const end = (e) => {
      pointers.delete(e.pointerId);
      start = pointers.size ? { z: { ...this._z }, pts: new Map(pointers) } : null;
      if (!pointers.size) setTimeout(() => (this._dragged = false), 0);
    };
    vp.addEventListener("pointerup", end);
    vp.addEventListener("pointercancel", end);
    let lastTap = 0;
    vp.addEventListener("dblclick", (e) => { e.preventDefault(); this._z = { s: 1, x: 0, y: 0 }; apply(); });
    vp.addEventListener("touchend", (e) => {
      const now = Date.now();
      if (now - lastTap < 280 && e.changedTouches.length === 1 && !this._dragged) {
        const t = e.changedTouches[0];
        if (this._z.s > 1) { this._z = { s: 1, x: 0, y: 0 }; apply(); } else zoomAt(2.5, t.clientX, t.clientY);
      }
      lastTap = now;
    });
    const btn = (sel, f) => this.$(sel).addEventListener("click", (e) => {
      e.stopPropagation();
      const r = vp.getBoundingClientRect();
      f(r.left + r.width / 2, r.top + r.height / 2);
    });
    btn(".zin", (cx, cy) => zoomAt(1.6, cx, cy));
    btn(".zout", (cx, cy) => zoomAt(1 / 1.6, cx, cy));
    btn(".zreset", () => { this._z = { s: 1, x: 0, y: 0 }; apply(); });
  }

  /* Room settings: the user's edit if any, else the room's preference in the robot. */
  _roomPref(id) {
    const p = this._hass.states[this._config.entity]?.attributes?.room_settings?.[id] || {};
    const water = p.water || "off";
    return { mode: water === "off" ? "vacuum" : "both", suction: p.suction || "normal",
             water: water === "off" ? "medium" : water, passes: Number(p.passes) || 1 };
  }

  _opts(id) { return this._roomOpts[id] || this._roomPref(id); }

  _editOpts(id) {
    if (!this._roomOpts[id]) this._roomOpts[id] = { ...this._roomPref(id) };
    return this._roomOpts[id];
  }

  /* Whole home: robot's current global suction/water unless the user changed them. */
  _globalOpts() {
    if (this._global) return this._global;
    const a = this._hass.states[this._config.entity]?.attributes || {};
    const suction = { quiet: "gentle", normal: "normal", strong: "strong", max: "max" }[a.fan_speed] || "normal";
    const water = { closed: "off", low: "low", middle: "medium", high: "high" }[a.water_level] || "off";
    return { mode: water === "off" ? "vacuum" : "both", suction, water: water === "off" ? "medium" : water, passes: 1 };
  }

  _toggle(id) {
    const i = this._selected.indexOf(id);
    if (i >= 0) this._selected.splice(i, 1); else this._selected.push(id);
    this._update();
  }

  async _call(domain, service, data = {}, withEntity = true) {
    try {
      await this._hass.callService(domain, service, withEntity ? { entity_id: this._config.entity, ...data } : data);
    } catch (err) {
      this._toast(err.message || String(err));
    }
  }

  _toast(message) {
    this.dispatchEvent(new CustomEvent("hass-notification", { detail: { message }, bubbles: true, composed: true }));
  }

  async _onMain() {
    const st = this._hass.states[this._config.entity];
    const status = st?.attributes?.status;
    if (CLEANING.has(status)) return this._call("vacuum", "pause");
    if (status === "paused") return this._call("vacuum", "start");
    if (!this._selected.length) {
      // whole home with global settings
      await this._applyGlobal();
      return this._call("vacuum", "start");
    }
    // Always send what the card shows. Without explicit values the backend lets the
    // cleaning-mode select (e.g. "vacuum") override the room preferences shown here.
    const data = { rooms: this._selected.map((r) => this._roomName(r)) };
    const opts = this._selected.map((id) => this._opts(id));
    data.passes = opts.map((o) => o.passes);
    data.suction = opts.map((o) => (o.mode === "mop" ? "gentle" : o.suction));
    data.water = opts.map((o) => (o.mode === "vacuum" ? "off" : o.water));
    await this._call("tuya_vacuum", "clean_rooms", data);
    this._selected = [];
    this._roomOpts = {};
    this._open = null;
    this._update();
  }

  async _applyGlobal() {
    if (!this._global) return;
    const g = this._global;
    const ents = this._hass.entities || {};
    const dev = ents[this._config.entity]?.device_id;
    const find = (key) => Object.keys(ents).find((e) => e.startsWith("select.") && ents[e].device_id === dev
      && ents[e].translation_key === key);
    const suc = find("suction"), wat = find("water_level");
    const sucMap = { gentle: "gentle", normal: "normal", strong: "strong", max: "strong_plus" };
    const watMap = { off: "closed", low: "low", medium: "middle", high: "high" };
    if (suc) await this._call("select", "select_option", { entity_id: suc, option: sucMap[g.mode === "mop" ? "gentle" : g.suction] }, false);
    if (wat) await this._call("select", "select_option", { entity_id: wat, option: watMap[g.mode === "vacuum" ? "off" : g.water] }, false);
  }

  _rooms() {
    const mapSt = this._hass.states[this._mapEntityId];
    const vacRooms = this._hass.states[this._config.entity]?.attributes?.rooms || {};
    const mapRooms = mapSt?.attributes?.rooms || {};
    const ids = Object.keys(vacRooms).length ? Object.keys(vacRooms) : Object.keys(mapRooms);
    return ids.map((id) => ({ id, name: vacRooms[id] || mapRooms[id]?.name || `#${id}`, ...mapRooms[id] }));
  }

  _roomName(id) { return this._rooms().find((r) => r.id === id)?.name ?? id; }

  _update() {
    const $ = this.$;
    const t = this.t;
    const st = this._hass.states[this._config.entity];
    if (!st) { $(".name").textContent = `${this._config.entity} ?`; return; }
    const a = st.attributes;
    const status = st.state === "unavailable" ? "unavailable" : (a.status || st.state);
    const cleaning = CLEANING.has(status);
    const ents = this._hass.entities || {};
    const dev = ents[this._config.entity]?.device_id;
    const sensor = (key) => {
      const id = Object.keys(ents).find((e) => e.startsWith("sensor.") && ents[e].device_id === dev && ents[e].translation_key === key);
      const v = id ? this._hass.states[id]?.state : undefined;
      return v === undefined || v === "unavailable" || v === "unknown" ? undefined : v;
    };
    const battery = sensor("battery");
    const area = sensor("clean_area");
    const mins = sensor("clean_time");

    $(".name").textContent = this._config.title || a.friendly_name || "Robot";
    $(".status-text").textContent = t.status[status] || status;
    $(".dot").className = `dot ${cleaning ? "on" : status === "fault" ? "err" : ""}`;
    $(".battery").innerHTML = battery !== undefined
      ? `${icon(["charging", "charge_done"].includes(status) ? "bolt" : "battery", 16)}${battery}%` : "";
    $(".area").textContent = cleaning && area !== undefined ? `${area} ${t.area} · ${mins ?? 0} ${t.minutes}` : "";

    // map
    const mapSt = this._hass.states[this._mapEntityId];
    const showMap = this._config.show_map !== false;
    $(".map-wrap").style.display = showMap ? "" : "none";
    if (showMap) {
      const img = $(".map img");
      const pic = mapSt?.attributes?.entity_picture;
      const okMap = pic && mapSt.state !== "unavailable";
      $(".viewport").style.display = okMap ? "" : "none";
      $(".no-map").textContent = okMap ? "" : t.no_map;
      if (okMap && img.dataset.src !== pic + mapSt.state) {
        img.dataset.src = pic + mapSt.state;
        // the proxy URL does not change: without this the browser keeps the old picture
        img.src = `${pic}${pic.includes("?") ? "&" : "?"}state=${encodeURIComponent(mapSt.state)}`;
      }
      const pt = mapSt?.attributes?.path_time;
      const lang = this._hass?.locale?.language || "en";
      const live = okMap && mapSt.attributes.live === true;
      // The map entity's state is its last update time; >15 s without a frame = stale.
      const stale = live && Date.now() - new Date(mapSt.state).getTime() > 15000;
      const badge = $(".live-badge");
      badge.hidden = !live;
      badge.classList.toggle("stale", stale);
      $(".live-text").textContent = t.live;
      badge.title = stale ? t.live_stale : t.live_caption;
      clearTimeout(this._staleTimer);
      if (live && !stale) {
        // Re-check when the 15 s window expires even if Home Assistant sends nothing new.
        const due = new Date(mapSt.state).getTime() + 15500 - Date.now();
        this._staleTimer = setTimeout(() => this._hass && this._update(), Math.max(due, 1000));
      }
      const time = (v, opts) => new Date(v).toLocaleString(lang, opts);
      $(".map-caption").textContent = !okMap ? ""
        : live ? `${stale ? t.live_stale : t.live_caption} · ${t.updated} ${time(mapSt.state, { hour: "2-digit", minute: "2-digit", second: "2-digit" })}`
        : pt ? `${t.path_from} · ${time(pt, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}`
        : t.no_path;
      const size = mapSt?.attributes?.image_size;
      if (okMap && size) this._renderOverlay(size);
    }

    // room chips
    const rooms = this._rooms();
    $(".rooms").innerHTML = rooms.map((r, i) => {
      const idx = this._selected.indexOf(r.id);
      const color = ROOM_COLORS[Number(r.id) % ROOM_COLORS.length] || ROOM_COLORS[i % ROOM_COLORS.length];
      return `<button class="chip ${idx >= 0 ? "sel" : ""}" data-room="${r.id}" style="--c:${color}">
        ${idx >= 0 ? `<b>${idx + 1}</b>` : ""}${escapeHtml(r.name)}</button>`;
    }).join("") + (this._selected.length ? `<button class="chip clear">${icon("close", 14)}${t.clear}</button>` : "");
    $(".hint").textContent = this._selected.length ? "" : t.tap_hint;

    this._renderOptions();

    // actions
    const main = $(".main");
    main.querySelector("svg path").setAttribute("d", ICONS[cleaning ? "pause" : "play"]);
    main.querySelector("span").textContent = cleaning ? t.pause
      : status === "paused" ? t.resume
        : this._selected.length ? `${t.start} · ${t.rooms_selected(this._selected.length)}` : `${t.start} · ${t.whole_home}`;
    $(".dock span").textContent = t.dock;
    $(".locate span").textContent = t.locate;
    this.shadowRoot.querySelectorAll(".act").forEach((b) => (b.disabled = st.state === "unavailable"));
  }

  _renderOverlay([w, h]) {
    const svg = this.$(".overlay");
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`);
    const rooms = this._rooms();
    // The user's selection wins; otherwise show what the robot is cleaning now
    // (also when the run was started from Alexa, the app or an automation).
    const active = this._hass.states[this._config.entity]?.attributes?.cleaning_rooms || [];
    const order = this._selected.length ? this._selected : active;
    const mode = this._selected.length ? "sel" : "active";
    const anySel = order.length > 0;
    svg.innerHTML = rooms.filter((r) => r.outline?.length).map((r) => {
      const idx = order.indexOf(String(r.id));
      const sel = idx >= 0;
      const color = ROOM_COLORS[Number(r.id) % ROOM_COLORS.length];
      const pts = r.outline.map((p) => p.join(",")).join(" ");
      return `<g data-room="${r.id}" class="room ${sel ? mode : ""} ${anySel && !sel ? "dim" : ""}">
        <polygon points="${pts}" style="--c:${color}"></polygon>
        ${sel ? `<g class="badge ${mode}" transform="translate(${r.pixel_x},${r.pixel_y - 34})">
          <circle r="17"></circle><text dy="6">${idx + 1}</text></g>` : ""}
      </g>`;
    }).join("");
  }

  _summary(o) {
    const t = this.t;
    const mode = { vacuum: t.vacuum, both: t.both, mop: t.mop }[o.mode];
    const parts = [mode];
    if (o.mode !== "mop") parts.push(t.suction_opts[o.suction]);
    if (o.mode !== "vacuum") parts.push(`${t.water_lvl} ${t.water_opts[o.water].toLowerCase()}`);
    if (o.passes > 1) parts.push(t.passes_n(o.passes));
    return parts.join(" · ");
  }

  _editor(o, onChange) {
    const t = this.t;
    const wrap = document.createElement("div");
    wrap.className = "editor";
    const row = (label, items, cur, pick, hidden) => {
      if (hidden) return;
      const r = document.createElement("div");
      r.className = label ? "row" : "row full";
      r.innerHTML = (label ? `<span class="label">${label}</span>` : "") + `<div class="seg"></div>`;
      const seg = r.querySelector(".seg");
      seg.innerHTML = items.map(([v, l]) => `<button data-v="${v}" class="${String(v) === String(cur) ? "on" : ""}">${l}</button>`).join("");
      seg.onclick = (e) => { const b = e.target.closest("button"); if (b) { pick(b.dataset.v); onChange(); } };
      wrap.appendChild(r);
    };
    row("", [["vacuum", t.vacuum], ["both", t.both], ["mop", t.mop]], o.mode, (v) => (o.mode = v));
    row(t.suction, Object.entries(t.suction_opts), o.suction, (v) => (o.suction = v), o.mode === "mop");
    row(t.water, Object.entries(t.water_opts), o.water, (v) => (o.water = v), o.mode === "vacuum");
    if (o !== this._global) row(t.passes, [[1, "1×"], [2, "2×"], [3, "3×"]], o.passes, (v) => (o.passes = Number(v)));
    return wrap;
  }

  _renderOptions() {
    const t = this.t;
    const box = this.$(".options");
    box.innerHTML = "";
    const line = (key, num, title, o, edited, onReset) => {
      const item = document.createElement("div");
      item.className = `opt ${this._open === key ? "open" : ""} ${edited ? "edited" : ""}`;
      item.innerHTML = `<button class="sum">
          ${num ? `<b>${num}</b>` : ""}<span class="t">${escapeHtml(title)}</span>
          <span class="s">${escapeHtml(this._summary(o))}</span><span class="pen">✎</span></button>`;
      item.querySelector(".sum").onclick = () => { this._open = this._open === key ? null : key; this._renderOptions(); };
      if (this._open === key) {
        item.appendChild(this._editor(o, () => this._renderOptions()));
        if (edited) {
          const r = document.createElement("button");
          r.className = "reset"; r.textContent = t.reset;
          r.onclick = () => { onReset(); this._renderOptions(); };
          item.appendChild(r);
        }
      }
      box.appendChild(item);
    };
    if (!this._selected.length) {
      const o = this._global || this._globalOpts();
      if (this._open === "global" && !this._global) this._global = { ...o };
      line("global", "", t.whole_home, this._global || o, !!this._global, () => (this._global = null));
      return;
    }
    this._selected.forEach((id, i) => {
      if (this._open === id) this._editOpts(id);
      line(id, i + 1, this._roomName(id), this._opts(id), !!this._roomOpts[id], () => delete this._roomOpts[id]);
    });
  }

}

const escapeHtml = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const STYLE = `
  :host { display: block; }
  ha-card { padding: 16px; display: flex; flex-direction: column; gap: 14px; overflow: hidden; }
  .head { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; }
  .name { font-size: 1.25rem; font-weight: 600; color: var(--primary-text-color); line-height: 1.2; }
  .status { display: flex; align-items: center; gap: 6px; margin-top: 4px; color: var(--secondary-text-color); font-size: .9rem; }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--disabled-text-color, #9e9e9e); }
  .dot.on { background: var(--success-color, #43a047); box-shadow: 0 0 0 4px color-mix(in srgb, var(--success-color, #43a047) 25%, transparent); }
  .dot.err { background: var(--error-color, #db4437); }
  .stats { display: flex; flex-direction: column; align-items: flex-end; gap: 4px; color: var(--secondary-text-color); font-size: .9rem; white-space: nowrap; }
  .stat { display: inline-flex; align-items: center; gap: 2px; }
  .battery { color: var(--primary-text-color); font-weight: 500; }
  .map-wrap { border-radius: 14px; background: var(--secondary-background-color, rgba(127,127,127,.08)); overflow: hidden; }
  .viewport { position: relative; overflow: hidden; touch-action: none; }
  .viewport.zoomed { cursor: grab; }
  .viewport.zoomed:active { cursor: grabbing; }
  .map { position: relative; width: 100%; transform-origin: 0 0; will-change: transform; }
  .zoom-ctl { position: absolute; right: 8px; bottom: 8px; display: flex; flex-direction: column; gap: 4px; }
  .zoom-ctl button { width: 34px; height: 34px; border-radius: 10px; border: 0; cursor: pointer; font: 600 18px/1 system-ui, sans-serif;
    background: var(--card-background-color, #fff); color: var(--primary-text-color); box-shadow: 0 1px 4px rgba(0,0,0,.25); opacity: .9; }
  .viewport:not(.zoomed) .zreset { display: none; }
  .live-badge { position: absolute; top: 8px; left: 8px; z-index: 2; display: inline-flex; align-items: center; gap: 6px;
    padding: 4px 9px 4px 8px; border-radius: 999px; background: rgba(0,0,0,.62); color: #fff;
    font: 700 11px/1 system-ui, sans-serif; letter-spacing: .08em; pointer-events: none; box-shadow: 0 1px 4px rgba(0,0,0,.25); }
  .live-badge[hidden] { display: none; }
  .live-badge .pulse { width: 8px; height: 8px; border-radius: 50%; background: #e53935;
    box-shadow: 0 0 0 0 rgba(229,57,53,.7); animation: live-pulse 1.6s ease-out infinite; }
  .live-badge.stale { background: rgba(60,60,60,.62); }
  .live-badge.stale .pulse { background: #9e9e9e; animation: none; box-shadow: none; }
  @keyframes live-pulse { 0% { box-shadow: 0 0 0 0 rgba(229,57,53,.7); } 70% { box-shadow: 0 0 0 7px rgba(229,57,53,0); }
    100% { box-shadow: 0 0 0 0 rgba(229,57,53,0); } }
  @media (prefers-reduced-motion: reduce) { .live-badge .pulse, .room.active polygon { animation: none; } }
  .map img { display: block; width: 100%; height: auto; max-height: 62vh; object-fit: contain; user-select: none; }
  .overlay { position: absolute; inset: 0; width: 100%; height: 100%; }
  .room { cursor: pointer; }
  .room polygon { fill: var(--c); fill-opacity: 0; stroke: transparent; stroke-width: 4; transition: fill-opacity .15s, stroke .15s; }
  .room:hover polygon { fill-opacity: .18; }
  .room.sel polygon { fill-opacity: .35; stroke: var(--primary-color); stroke-width: 6; }
  .room.active polygon { fill-opacity: .3; stroke: var(--success-color, #43a047); stroke-width: 6; stroke-dasharray: 14 10;
    animation: march 1.2s linear infinite; }
  @keyframes march { to { stroke-dashoffset: -24; } }
  .badge.active circle { fill: var(--success-color, #43a047); }
  .room.dim polygon { fill: var(--card-background-color, #fff); fill-opacity: .45; }
  .badge circle { fill: var(--primary-color); stroke: #fff; stroke-width: 3; }
  .badge text { fill: var(--text-primary-color, #fff); font: 700 20px system-ui, sans-serif; text-anchor: middle; pointer-events: none; }
  .map-caption { font-size: .78rem; color: var(--secondary-text-color); margin-top: -8px; }
  .map-caption:empty { display: none; }
  .no-map { padding: 32px 16px; text-align: center; color: var(--secondary-text-color); }
  .no-map:empty { display: none; }
  .rooms { display: flex; flex-wrap: wrap; gap: 8px; }
  .chip { display: inline-flex; align-items: center; gap: 6px; border: 1px solid var(--divider-color, rgba(127,127,127,.3));
    background: transparent; color: var(--primary-text-color); border-radius: 999px; padding: 7px 14px; font: inherit; font-size: .92rem; cursor: pointer; }
  .chip::before { content: ""; width: 10px; height: 10px; border-radius: 50%; background: var(--c); }
  .chip.clear::before { display: none; }
  .chip.sel { border-color: var(--primary-color); background: color-mix(in srgb, var(--primary-color) 14%, transparent); }
  .chip b { background: var(--primary-color); color: var(--text-primary-color, #fff); border-radius: 50%; width: 20px; height: 20px;
    display: inline-flex; align-items: center; justify-content: center; font-size: .78rem; }
  .chip.clear { color: var(--secondary-text-color); }
  .hint { font-size: .82rem; color: var(--secondary-text-color); margin-top: -6px; }
  .hint:empty { display: none; }
  .options { display: flex; flex-direction: column; gap: 10px; }
  .options { display: flex; flex-direction: column; gap: 8px; }
  .opt { border: 1px solid var(--divider-color, rgba(127,127,127,.25)); border-radius: 14px; overflow: hidden; }
  .opt.edited { border-color: var(--primary-color); }
  .opt .sum { display: flex; align-items: center; gap: 8px; width: 100%; border: 0; background: transparent; padding: 10px 12px;
    font: inherit; color: var(--primary-text-color); cursor: pointer; text-align: left; }
  .opt .sum b { background: var(--primary-color); color: var(--text-primary-color, #fff); border-radius: 50%; min-width: 22px; height: 22px;
    display: inline-flex; align-items: center; justify-content: center; font-size: .8rem; }
  .opt .sum .t { font-weight: 600; white-space: nowrap; }
  .opt .sum .s { flex: 1; color: var(--secondary-text-color); font-size: .88rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .opt .sum .pen { color: var(--primary-color); }
  .opt .editor { display: flex; flex-direction: column; gap: 8px; padding: 0 12px 12px; }
  .opt .reset { margin: 0 12px 12px; border: 0; background: transparent; color: var(--primary-color); font: inherit; font-size: .85rem;
    cursor: pointer; align-self: flex-start; padding: 0; }
  .row.full .seg { flex: 1; }
  .row { display: flex; align-items: center; gap: 10px; }
  .per-room { display: flex; flex-direction: column; gap: 10px; }
  .room-opts { display: flex; flex-direction: column; gap: 8px; padding: 12px; border-radius: 14px;
    border: 1px solid var(--divider-color, rgba(127,127,127,.25)); }
  .room-title { display: flex; align-items: center; gap: 8px; font-weight: 600; color: var(--primary-text-color); }
  .room-title b { background: var(--primary-color); color: var(--text-primary-color, #fff); border-radius: 50%; width: 22px; height: 22px;
    display: inline-flex; align-items: center; justify-content: center; font-size: .8rem; }
  .label { width: 92px; flex: none; font-size: .88rem; color: var(--secondary-text-color); }
  .seg { display: flex; flex: 1; background: var(--secondary-background-color, rgba(127,127,127,.1)); border-radius: 10px; padding: 3px; gap: 3px; }
  .seg button { flex: 1; border: 0; background: transparent; color: var(--primary-text-color); padding: 8px 6px; border-radius: 8px;
    font: inherit; font-size: .88rem; cursor: pointer; white-space: nowrap; }
  .seg button.on { background: var(--card-background-color, #fff); box-shadow: 0 1px 3px rgba(0,0,0,.18); font-weight: 600; color: var(--primary-color); }
  

  .actions { display: grid; grid-template-columns: 1fr 2.2fr 1fr; gap: 10px; }
  .act { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 4px; border: 0; border-radius: 14px;
    padding: 12px 8px; font: inherit; font-size: .85rem; cursor: pointer; min-height: 64px; }
  .act.primary { background: var(--primary-color); color: var(--text-primary-color, #fff); font-weight: 600; flex-direction: row; gap: 8px; font-size: .95rem; }
  .act.secondary { background: var(--secondary-background-color, rgba(127,127,127,.1)); color: var(--primary-text-color); }
  .act:disabled { opacity: .45; cursor: default; }
  .act:not(:disabled):active { transform: scale(.98); }
  @media (max-width: 420px) { .label { width: 78px; } .seg button { font-size: .8rem; padding: 8px 2px; } }
`;

if (!customElements.get("tuya-vacuum-card")) customElements.define("tuya-vacuum-card", TuyaVacuumCard);

/* Full-screen sidebar panel wrapping the card. */
class TuyaVacuumPanel extends HTMLElement {
  set hass(hass) {
    this._hass = hass;
    if (!this._card) {
      this.innerHTML = `<style>
        :host, tuya-vacuum-panel { display:block; min-height:100vh; background: var(--primary-background-color); }
        .bar { display:flex; align-items:center; height:56px; padding:0 12px; gap:8px; color: var(--app-header-text-color, var(--primary-text-color));
          background: var(--app-header-background-color, var(--primary-background-color)); }
        .wrap { max-width: 720px; margin: 0 auto; padding: 12px; box-sizing: border-box; }
      </style><div class="bar"><ha-menu-button></ha-menu-button><span style="font-size:20px">${this._panelTitle()}</span></div>
      <div class="wrap"></div>`;
      this._card = document.createElement("tuya-vacuum-card");
      this._card.setConfig({ entity: this.panel?.config?.entity_id });
      this.querySelector(".wrap").appendChild(this._card);
    }
    const mb = this.querySelector("ha-menu-button");
    if (mb) { mb.hass = hass; mb.narrow = this.narrow; }
    this._card.hass = hass;
  }
  _panelTitle() { return escapeHtml(this.panel?.title || "Vacuum"); }
}
if (!customElements.get("tuya-vacuum-panel")) customElements.define("tuya-vacuum-panel", TuyaVacuumPanel);

window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === "tuya-vacuum-card")) {
  window.customCards.push({
    type: "tuya-vacuum-card",
    name: "Tuya Vacuum",
    description: "Map with clickable rooms, cleaning modes and controls for Tuya Vacuum Local.",
    preview: false,
  });
}
console.info(`%c TUYA-VACUUM-CARD %c ${VERSION} `, "background:#2b6de8;color:#fff;border-radius:3px 0 0 3px", "background:#444;color:#fff;border-radius:0 3px 3px 0");

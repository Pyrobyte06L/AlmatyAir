const get = (id) => document.getElementById(id);
const map = L.map("map", {preferCanvas: true, minZoom: 10, maxZoom: 18}).setView([43.249, 76.936], 12);
map.attributionControl.setPrefix(false);
map.attributionControl.addAttribution('© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a> · <a href="https://openaq.org/">OpenAQ</a>');
map.createPane("air").style.zIndex = 310;
map.createPane("streets").style.zIndex = 330;
map.createPane("extent").style.zIndex = 390;
map.createPane("route").style.zIndex = 450;
L.control.scale({imperial: false}).addTo(map);

const speeds = {walk: 4.5, run: 10, bike: 15};
const colors = [[10, "#2f8870"], [25, "#83a855"], [50, "#d7b344"], [100, "#d47b45"], [Infinity, "#9c4671"]];
const hours = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Almaty", day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit"
});
const points = {};
const pins = {};
let profile = "walk";
let picking = "a";
let airLayer, streetLayer, labels, extent, routes;
let profiles = [];
let streetRequestsEnabled = false;
let mapRequest = 0;
let streetRequest = 0;
let routeRequest = 0;

async function api(path, options) {
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) {
    throw new Error(typeof body.detail === "string" ? body.detail : "Check the input and try again.");
  }
  return body;
}

function status(message, error = false) {
  get("status").textContent = message;
  get("status").classList.toggle("error", error);
}

function departure() {
  return new Date(Date.parse(get("hour").value) + Number(get("minute").value) * 60_000);
}

function updateDeparture() {
  const time = departure();
  get("departure").textContent = Number.isNaN(+time) ? "" : `Departs ${hours.format(time)} · Almaty time`;
  get("build").disabled = !profiles.includes(profile) || !points.a || !points.b ||
    !get("speed").checkValidity() || !get("minute").checkValidity() || Number.isNaN(+time);
}

function pick(key) {
  picking = key;
  for (const point of ["a", "b"]) {
    get("choose-" + point).setAttribute("aria-pressed", String(point === key));
  }
}

function clearRoutes() {
  routeRequest += 1;
  if (routes) routes.remove();
  routes = null;
  get("result").hidden = true;
  get("result").replaceChildren();
}

function airStyle({properties: {pm25, coverage}}) {
  const close = map.getZoom() >= 14;
  const weak = coverage === "weak";
  return {
    stroke: close && coverage !== "missing",
    color: weak ? "#697a69" : "#f4f6ee",
    weight: weak ? 0.9 : 0.5,
    dashArray: weak ? "3 5" : undefined,
    fillColor: pm25 === null ? "#c7ced1" : colors.find(([max]) => pm25 < max)[1],
    fillOpacity: {missing: 0.08, weak: 0.19, reliable: 0.38}[coverage],
  };
}

async function loadHour(value) {
  const request = ++mapRequest;
  try {
    const data = await api("/map?time_utc=" + encodeURIComponent(value));
    if (request !== mapRequest) return;
    if (airLayer) airLayer.remove();
    airLayer = L.geoJSON(data, {
      pane: "air", style: airStyle,
      onEachFeature(feature, cell) {
        const {pm25, coverage, support} = feature.properties;
        const value = pm25 === null ? "No estimate" : `${pm25} µg/m³`;
        cell.bindTooltip(`${value} · ${coverage} · ${support} stations`);
      },
    });
    if (get("show-air").checked) airLayer.addTo(map);
  } catch (error) {
    if (request === mapRequest) get("release-type").textContent = error.message;
  }
}

async function loadStreets() {
  if (!profiles.length) return;
  const request = ++streetRequest;
  const zoom = map.getZoom();
  const detail = zoom >= 15 ? "paths" : zoom >= 13 ? "streets" : "overview";
  const box = map.getBounds().pad(0.08);
  const bounds = [box.getWest(), box.getSouth(), box.getEast(), box.getNorth()].map(n => n.toFixed(4));
  try {
    const streets = await api(`/streets?detail=${detail}&bbox=${bounds.join(",")}`);
    if (request !== streetRequest) return;
    if (streetLayer) streetLayer.remove();
    const classes = [
      {color: "#68766d", weight: zoom >= 13 ? 2.1 : 1.2, opacity: 0.83},
      {color: "#7e8880", weight: zoom >= 15 ? 1.45 : 0.8, opacity: 0.65},
      {color: "#909893", weight: 0.65, opacity: 0.6},
    ];
    streetLayer = L.geoJSON(streets, {
      pane: "streets", interactive: false,
      style: ({properties}) => classes[properties.class],
    }).addTo(map);
    if (labels) labels.remove();
    labels = L.layerGroup().addTo(map);
    const occupied = [];
    for (const label of streets.labels) {
      const [lon, lat] = label.coordinates;
      const position = [lat, lon];
      const pixel = map.latLngToContainerPoint(position);
      if (!map.getBounds().contains(position) ||
          occupied.some(other => Math.abs(other.x - pixel.x) < 120 && Math.abs(other.y - pixel.y) < 30)) {
        continue;
      }
      const text = document.createElement("span");
      text.textContent = label.name;
      const icon = L.divIcon({className: "street-label", html: text, iconAnchor: [0, 0]});
      L.marker(position, {icon, interactive: false, keyboard: false}).addTo(labels);
      occupied.push(pixel);
    }
    if (!extent) {
      extent = L.rectangle(streets.bounds, {
        pane: "extent", color: "#415e71", opacity: 0.65, weight: 1.35, dashArray: "7 6", fill: false,
        interactive: false,
      }).addTo(map);
      get("routing-area").disabled = false;
      map.fitBounds(extent.getBounds(), {padding: [22, 22], maxZoom: 13, animate: false});
      get("routing-area").addEventListener("click", () => {
        map.fitBounds(extent.getBounds(), {padding: [22, 22], maxZoom: 14});
      });
    }
  } catch {
    // Карта воздуха и маршруты остаются доступны при сбое отрисовки улиц.
  }
}

let streetTimer;
map.on("moveend", () => {
  if (!streetRequestsEnabled) return;
  clearTimeout(streetTimer);
  streetTimer = setTimeout(loadStreets, 120);
});
map.on("zoomend", () => {
  if (airLayer) airLayer.setStyle(airStyle);
});
get("show-air").addEventListener("change", (event) => {
  if (!airLayer) return;
  if (event.target.checked) airLayer.addTo(map);
  else airLayer.remove();
});
function selectionChanged() {
  clearRoutes();
  updateDeparture();
  if (points.a && points.b && profiles.includes(profile)) status("Ready to compare routes.");
}
get("hour").addEventListener("change", () => {
  selectionChanged();
  loadHour(get("hour").value);
});
for (const key of ["a", "b"]) {
  get("choose-" + key).addEventListener("click", () => {
    pick(key);
    status(`Select point ${key.toUpperCase()} on the map.`);
  });
}
map.on("click", ({latlng}) => {
  if (!picking) return;
  const key = picking;
  points[key] = {lat: latlng.lat, lon: latlng.lng};
  if (pins[key]) pins[key].remove();
  const letter = key.toUpperCase();
  const icon = L.divIcon({className: `pin pin-${key}`, html: letter, iconSize: [30, 30], iconAnchor: [15, 15]});
  pins[key] = L.marker(latlng, {icon, title: `Point ${letter}`}).addTo(map);
  get("point-" + key).textContent = `${latlng.lat.toFixed(5)}, ${latlng.lng.toFixed(5)}`;
  pick(!points.a ? "a" : !points.b ? "b" : null);
  selectionChanged();
  if (picking) status(`Select point ${picking.toUpperCase()} on the map.`);
});
for (const button of document.querySelectorAll("[data-profile]")) {
  button.addEventListener("click", () => {
    profile = button.dataset.profile;
    for (const choice of document.querySelectorAll("[data-profile]")) {
      choice.setAttribute("aria-pressed", String(button === choice));
    }
    get("speed").value = speeds[profile];
    selectionChanged();
  });
}
for (const field of ["speed", "minute"]) {
  get(field).addEventListener("input", selectionChanged);
}
get("reset").addEventListener("click", () => {
  clearRoutes();
  for (const key of ["a", "b"]) {
    if (pins[key]) pins[key].remove();
    delete points[key];
  }
  get("point-a").textContent = "Choose start on map";
  get("point-b").textContent = "Choose destination on map";
  pick("a");
  updateDeparture();
  status("Select points A and B inside the routing area.");
});

function routeCard(kind, title, properties) {
  const card = document.createElement("div");
  card.className = "comparison " + kind;
  const heading = document.createElement("h3");
  heading.textContent = title;
  const {distance_m, duration_s, mean_pm25, exposure, reliable_pct} = properties;
  const distance = distance_m < 1000 ? `${Math.round(distance_m)} m` : `${(distance_m / 1000).toFixed(2)} km`;
  const duration = duration_s < 60 ? `${duration_s} s` : `${Math.round(duration_s / 60)} min`;
  const summary = document.createElement("p");
  summary.className = "summary";
  summary.textContent = `${distance} · ${duration} · ${reliable_pct.toFixed(0)}% reliable coverage`;
  const air = document.createElement("p");
  air.textContent = exposure === null ? "PM₂.₅ estimate incomplete for this route." :
    `Mean ${mean_pm25.toFixed(1)} µg/m³ · Exposure ${exposure.toFixed(1)} µg·min/m³`;
  card.append(heading, summary, air);
  if (properties.hours.length > 1) {
    const timing = document.createElement("p");
    timing.textContent = `Uses ${properties.hours.length} map hours.`;
    card.append(timing);
  }
  get("result").append(card);
}

get("build").addEventListener("click", async () => {
  clearRoutes();
  const request = routeRequest;
  get("build").disabled = true;
  status("Comparing routes…");
  try {
    const result = await api("/route/compare", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        start: points.a, end: points.b, profile, speed_kmh: Number(get("speed").value),
        departure_utc: departure().toISOString(),
      }),
    });
    if (request !== routeRequest) return;
    const shortest = L.geoJSON(result.shortest, {
      pane: "route", interactive: false,
      style: {color: "#384788", weight: 6.5, opacity: 0.95, dashArray: result.cleaner ? "8 8" : null},
    });
    routes = L.featureGroup([shortest]).addTo(map);
    routeCard("shortest", "Shortest route", result.shortest.properties);
    if (result.cleaner) {
      routes.addLayer(L.geoJSON(result.cleaner, {
        pane: "route", interactive: false, style: {color: "#087b5b", weight: 5.5, opacity: 0.95},
      }));
      routeCard("cleaner", "Lower-exposure route", result.cleaner.properties);
      status(`${result.reduction_pct.toFixed(1)}% lower estimated exposure than the shortest route.`);
    } else if (result.status === "insufficient_coverage") {
      status("Reliable PM₂.₅ coverage is incomplete along the shortest route.");
    } else {
      status(`No clear exposure reduction found within a ${result.max_detour_pct}% detour.`);
    }
    get("result").hidden = false;
    if (window.matchMedia("(min-width: 731px)").matches) {
      get("result").scrollIntoView({block: "nearest"});
    }
    const bounds = routes.getBounds().extend(pins.a.getLatLng()).extend(pins.b.getLatLng());
    map.fitBounds(bounds, {padding: [36, 36], maxZoom: 16});
  } catch (error) {
    if (request === routeRequest) status(error.message, true);
  } finally {
    if (request === routeRequest) updateDeparture();
  }
});

async function start() {
  try {
    const release = await api("/health");
    get("release-type").textContent = release.kind === "forecast"
      ? `Forecast issued ${hours.format(new Date(release.issue))}`
      : "Historical observations · AirGradient and IDW";
    for (const hour of release.hours) get("hour").add(new Option(hours.format(new Date(hour)), hour));
    get("hour").value = release.hours[Math.max(0, release.hours.length - 2)];
    get("hour").disabled = release.hours.length < 2;
    profiles = release.profiles;
    for (const button of document.querySelectorAll("[data-profile]")) {
      button.disabled = !profiles.includes(button.dataset.profile);
    }
    if (!profiles.includes(profile) && profiles.length) {
      document.querySelector(`[data-profile="${profiles[0]}"]`).click();
    }
    if (!profiles.length) status("The local street graph is unavailable.");
    map.fitBounds(release.map_bounds, {padding: [16, 16], maxZoom: 12, animate: false});
    streetRequestsEnabled = true;
    updateDeparture();
    await Promise.all([loadHour(get("hour").value), loadStreets()]);
  } catch (error) {
    get("release-type").textContent = error.message;
  }
}
start();

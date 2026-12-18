const get = (id) => document.getElementById(id);
const map = L.map("map", {preferCanvas: true, maxZoom: 19}).setView([43.249, 76.936], 14);
map.attributionControl.setPrefix(false);
map.attributionControl.addAttribution('© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a> · <a href="https://openaq.org/">OpenAQ</a>');
map.createPane("air").style.zIndex = 310;
map.createPane("streets").style.zIndex = 330;
map.createPane("route").style.zIndex = 450;
L.control.scale({imperial: false}).addTo(map);

const speeds = {walk: 4.5, run: 10, bike: 15};
const colors = [[10, "#238477"], [25, "#80aa58"], [50, "#e0bb4f"], [100, "#d87543"], [Infinity, "#9c4671"]];
const hours = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Almaty", day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit"
});
const points = {};
const pins = {};
let profile = "walk";
let picking = "a";
let layer, route;
let routesAvailable = false;
let mapRequest = 0;
let routeRequest = 0;

async function api(path, options) {
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) {
    const message = typeof body.detail === "string" ? body.detail : "Check the input and try again.";
    throw new Error(message);
  }
  return body;
}

function status(message, error = false) {
  get("status").textContent = message;
  get("status").classList.toggle("error", error);
}

function buildEnabled() {
  get("build").disabled = !routesAvailable || !points.a || !points.b || !get("speed").checkValidity();
}

function pick(key) {
  picking = key;
  for (const point of ["a", "b"]) {
    get("choose-" + point).setAttribute("aria-pressed", String(point === key));
  }
}

function clearRoute() {
  routeRequest += 1;
  if (route) route.remove();
  route = null;
  get("result").hidden = true;
}

function color(value) {
  return value === null ? "#d5dcde" : colors.find(([max]) => value < max)[1];
}

async function loadHour(value) {
  const request = ++mapRequest;
  try {
    const data = await api("/map?time_utc=" + encodeURIComponent(value));
    if (request !== mapRequest) return;
    if (layer) layer.remove();
    layer = L.geoJSON(data, {
      pane: "air",
      style(feature) {
        const {pm25, coverage} = feature.properties;
        return {
          color: coverage === "weak" ? "#52695d" : "#f6f9f4",
          weight: coverage === "weak" ? 1.1 : 0.7,
          opacity: 0.8,
          dashArray: coverage === "weak" ? "3 4" : undefined,
          fillColor: color(pm25),
          fillOpacity: {missing: 0.25, weak: 0.37, reliable: 0.61}[coverage],
        };
      },
      onEachFeature(feature, cell) {
        const {pm25, coverage, support} = feature.properties;
        const value = pm25 === null ? "No estimate" : `${pm25} µg/m³`;
        cell.bindTooltip(`${value} · ${coverage} · ${support} stations`);
      },
    }).addTo(map);
  } catch (error) {
    if (request === mapRequest) get("release-type").textContent = error.message;
  }
}

get("hour").addEventListener("change", () => loadHour(get("hour").value));
for (const key of ["a", "b"]) {
  get("choose-" + key).addEventListener("click", () => {
    pick(key);
    status(`Select point ${key.toUpperCase()} on the map.`);
  });
}

map.on("click", ({latlng}) => {
  if (!picking) return;
  const key = picking;
  clearRoute();
  points[key] = {lat: latlng.lat, lon: latlng.lng};
  if (pins[key]) pins[key].remove();
  const letter = key.toUpperCase();
  const icon = L.divIcon({className: `pin pin-${key}`, html: letter, iconSize: [30, 30], iconAnchor: [15, 15]});
  pins[key] = L.marker(latlng, {icon, title: `Point ${letter}`}).addTo(map);
  get("point-" + key).textContent = `${latlng.lat.toFixed(5)}, ${latlng.lng.toFixed(5)}`;
  pick(!points.a ? "a" : !points.b ? "b" : null);
  buildEnabled();
  status(picking ? `Select point ${picking.toUpperCase()} on the map.` : "Ready to find the shortest route.");
});

for (const button of document.querySelectorAll("[data-profile]")) {
  button.addEventListener("click", () => {
    profile = button.dataset.profile;
    for (const choice of document.querySelectorAll("[data-profile]")) {
      choice.setAttribute("aria-pressed", String(button === choice));
    }
    get("speed").value = speeds[profile];
    clearRoute();
    buildEnabled();
    if (points.a && points.b) status("Ready to find the shortest route.");
  });
}
get("speed").addEventListener("input", () => {
  clearRoute();
  buildEnabled();
  if (points.a && points.b) status("Ready to find the shortest route.");
});
get("reset").addEventListener("click", () => {
  clearRoute();
  for (const key of ["a", "b"]) {
    if (pins[key]) pins[key].remove();
    delete points[key];
  }
  get("point-a").textContent = "Choose start on map";
  get("point-b").textContent = "Choose destination on map";
  pick("a");
  buildEnabled();
  status("Select points A and B on the map.");
});

get("build").addEventListener("click", async () => {
  clearRoute();
  const request = routeRequest;
  get("build").disabled = true;
  status("Finding the shortest route…");
  try {
    const feature = await api("/route", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({start: points.a, end: points.b, profile, speed_kmh: Number(get("speed").value)}),
    });
    if (request !== routeRequest) return;
    route = L.geoJSON(feature, {
      pane: "route", interactive: false, style: {color: "#303ba0", weight: 6, opacity: 0.95}
    }).addTo(map);
    const {distance_m, duration_s, start_snap_m, end_snap_m} = feature.properties;
    const bounds = route.getBounds().extend(pins.a.getLatLng()).extend(pins.b.getLatLng());
    map.fitBounds(bounds, {padding: [34, 34], maxZoom: 16});
    status("Shortest route by distance");
    get("distance").textContent = distance_m < 1000 ? `${Math.round(distance_m)} m` : `${(distance_m / 1000).toFixed(2)} km`;
    get("duration").textContent = duration_s < 60 ? `${duration_s} s` : `${Math.round(duration_s / 60)} min`;
    get("snap").textContent = `Distance from clicks to the street · A ${start_snap_m} m · B ${end_snap_m} m`;
    get("result").hidden = false;
  } catch (error) {
    if (request === routeRequest) status(error.message, true);
  } finally {
    if (request === routeRequest) buildEnabled();
  }
});

async function start() {
  try {
    const release = await api("/health");
    get("release-type").textContent = release.kind === "forecast"
      ? `Forecast issued ${hours.format(new Date(release.issue))}`
      : "Historical snapshot · AirGradient and IDW";
    for (const hour of release.hours) {
      get("hour").add(new Option(hours.format(new Date(hour)), hour));
    }
    get("hour").disabled = release.hours.length < 2;
    routesAvailable = release.profiles.length > 0;
    for (const button of document.querySelectorAll("[data-profile]")) {
      button.disabled = !release.profiles.includes(button.dataset.profile);
    }
    if (!release.profiles.includes(profile) && routesAvailable) {
      document.querySelector(`[data-profile="${release.profiles[0]}"]`).click();
    }
    if (!routesAvailable) status("The local street graph is unavailable.");
    await loadHour(release.hours[0]);
  } catch (error) {
    get("release-type").textContent = error.message;
  }
  try {
    const streets = await api("/streets");
    const background = L.geoJSON(streets, {
      pane: "streets", interactive: false,
      style: ({properties}) => ({color: properties.main ? "#fbfcf8" : "#f9faf6", weight: properties.main ? 2.4 : 1.35, opacity: 0.86})
    }).addTo(map);
    if (background.getBounds().isValid()) map.fitBounds(background.getBounds(), {padding: [16, 16], maxZoom: 14});
  } catch {
    // Слой PM2.5 остаётся доступен без графа улиц.
  }
}

start();

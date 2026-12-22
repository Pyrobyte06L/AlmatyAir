const get = (id) => document.getElementById(id);
const map = L.map("map", {preferCanvas: true, minZoom: 10, maxZoom: 18}).setView([43.249, 76.936], 12);
map.attributionControl.setPrefix(false);
map.attributionControl.addAttribution('© <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a> · <a href="https://openaq.org/">OpenAQ</a>');
map.createPane("air").style.zIndex = 310;
map.createPane("street-casing").style.zIndex = 326;
map.createPane("streets").style.zIndex = 330;
map.createPane("extent").style.zIndex = 390;
map.createPane("route").style.zIndex = 450;
L.control.scale({imperial: false}).addTo(map);

const speeds = {walk: 4.5, run: 10, bike: 15};
// Непрерывная шкала PM2.5: опорные точки (мкг/м³, цвет RGB).
// Между точками цвет смешивается линейно, поэтому внутри 50–100 видна разница между районами.
const colorStops = [
  [0, [26, 152, 80]],     // зелёный
  [10, [145, 207, 96]],   // салатовый
  [25, [254, 224, 90]],   // жёлтый
  [50, [253, 141, 60]],   // оранжевый
  [75, [227, 26, 28]],    // красный
  [100, [150, 20, 100]],  // малиновый
  [150, [73, 0, 106]],    // тёмно-фиолетовый, всё выше 150 тоже им
];

// Превращает массив [r, g, b] в строку для Leaflet
function rgb(c) {
  return `rgb(${c.map(Math.round).join(",")})`;
}

// Цвет для значения PM2.5: ищем отрезок между опорными точками и смешиваем их цвета
function pmColor(pm25) {
  if (pm25 <= colorStops[0][0]) return rgb(colorStops[0][1]);
  for (let i = 1; i < colorStops.length; i++) {
    const [hi, cHi] = colorStops[i];
    if (pm25 <= hi) {
      const [lo, cLo] = colorStops[i - 1];
      const t = (pm25 - lo) / (hi - lo);  // доля пути от lo до hi, от 0 до 1
      return rgb(cLo.map((c, k) => c + t * (cHi[k] - c)));
    }
  }
  return rgb(colorStops[colorStops.length - 1][1]);
}

const hours = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Almaty", day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit"
});
const bestTimeMode = () => get("schedule-mode").value === "best";
const points = {};
const pins = {};
let profile = "walk";
let mode = "point-to-point";
let picking = "a";
let airLayer, streetLayer, casingLayer, labels, extent, routes;
let profiles = [];
let activeRelease;
let streetRequestsEnabled = false;
let mapRequest = 0;
let streetRequest = 0;
let routeRequest = 0;

async function api(path, options) {
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) {
    const error = new Error(typeof body.detail === "string" ? body.detail : "Check the input and try again.");
    error.status = response.status;
    throw error;
  }
  return body;
}

function status(message, error = false) {
  get("status").textContent = message;
  get("status").classList.toggle("error", error);
}

function departure() {
  return new Date(Date.parse(get("departure-hour").value) + Number(get("minute").value) * 60_000);
}

function minimumMinute() {
  if (!activeRelease?.earliest_start || !get("departure-hour").value) return 0;
  return Math.max(0, Math.ceil((Date.parse(activeRelease.earliest_start) -
    Date.parse(get("departure-hour").value)) / 60_000));
}

function updateDeparture() {
  get("minute").min = minimumMinute();
  const time = departure();
  get("departure").textContent = Number.isNaN(+time) ? "" : `Departs ${hours.format(time)} · Almaty time`;
  const enoughPoints = points.a && (mode === "loop" || points.b);
  const distanceValid = mode === "loop"
    ? get("distance-target").checkValidity()
    : get("distance-mode").value === "auto" || get("route-distance").checkValidity();
  const best = bestTimeMode();
  get("departure-field").hidden = best;
  get("departure-minute-field").hidden = best;
  get("departure").hidden = best;
  get("best-time-fields").hidden = !best;
  get("build").textContent = best ? "Find best times" : mode === "loop" ? "Find loop" : "Compare routes";
  const departureValid = best ? activeRelease?.forecast_mode === "live" :
    get("minute").checkValidity() && !Number.isNaN(+time);
  get("build").disabled = !profiles.includes(profile) || !enoughPoints || !distanceValid ||
    !get("speed").checkValidity() || !departureValid;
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
    fillColor: pm25 === null ? "#c7ced1" : pmColor(pm25),
    fillOpacity: {missing: 0.08, weak: 0.25, reliable: 0.6}[coverage],
  };
}

async function loadHour(value) {
  const request = ++mapRequest;
  try {
    const query = new URLSearchParams({time_utc: value, run_id: activeRelease.run_id});
    const data = await api("/map?" + query);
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
    if (request !== mapRequest) return;
    if (error.status === 409) await refreshRelease();
    else get("release-type").textContent = error.message;
  }
}

function streetStyle({properties}, casing = false) {
  const zoom = map.getZoom();
  const {class: rank, structure} = properties;
  const weights = [
    [0.95, 0.7, 0.48, 0.25], [1.2, 0.95, 0.55, 0.35],
    [1.6, 1.3, 0.65, 0.44], [2.2, 1.8, 0.95, 0.55],
    [2.8, 2.3, 1.25, 0.72], [3.7, 3.1, 1.8, 1.0],
    [5.2, 4.4, 2.6, 1.45], [7.5, 6.4, 4.0, 2.05], [10, 8.5, 5.5, 2.8],
  ];
  const weight = weights[Math.max(0, Math.min(weights.length - 1, Math.round(zoom) - 10))][rank];
  const tunnel = structure === "tunnel";
  if (casing) {
    return {color: "#f8f8ef", weight: weight + (structure === "bridge" ? 2.6 : 1.8),
            opacity: zoom >= 15 && !tunnel && rank < 3 ? 0.94 : 0, lineCap: "round", lineJoin: "round"};
  }
  return {
    color: ["#515f62", "#68766d", "#7d8a81", "#9aa39b"][rank],
    weight, opacity: tunnel ? 0.63 : [0.92, 0.87, 0.76, 0.66][rank],
    dashArray: tunnel ? `${Math.max(4, weight * 1.35)} ${Math.max(2, weight * 0.85)}` : null,
    lineCap: "round", lineJoin: "round",
  };
}

async function loadStreets() {
  const request = ++streetRequest;
  const zoom = map.getZoom();
  const detail = zoom >= 15 ? "paths" : zoom >= 13 ? "streets" : "overview";
  const box = map.getBounds().pad(0.08);
  const bounds = [box.getWest(), box.getSouth(), box.getEast(), box.getNorth()].map(n => n.toFixed(4));
  try {
    const streets = await api(`/streets?detail=${detail}&bbox=${bounds.join(",")}`);
    if (request !== streetRequest) return;
    if (streetLayer) streetLayer.remove();
    if (casingLayer) casingLayer.remove();
    casingLayer = L.geoJSON(streets, {
      pane: "street-casing", interactive: false, style: (feature) => streetStyle(feature, true),
    }).addTo(map);
    streetLayer = L.geoJSON(streets, {
      pane: "streets", interactive: false, style: streetStyle,
    }).addTo(map);
    get("map-status").hidden = true;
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
    if (!extent && streets.bounds) {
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
  } catch (error) {
    if (request !== streetRequest) return;
    get("map-status").textContent = error.message;
    get("map-status").hidden = false;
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
  if (streetLayer) streetLayer.setStyle(streetStyle);
  if (casingLayer) casingLayer.setStyle((feature) => streetStyle(feature, true));
});
get("show-air").addEventListener("change", (event) => {
  if (!airLayer) return;
  if (event.target.checked) airLayer.addTo(map);
  else airLayer.remove();
});
function selectionChanged() {
  clearRoutes();
  updateDeparture();
  if (points.a && (mode === "loop" || points.b) && profiles.includes(profile)) {
    status(mode === "loop" ? "Ready to find a loop." : "Ready to compare routes.");
  }
}
for (const button of document.querySelectorAll("[data-mode]")) {
  button.addEventListener("click", () => {
    mode = button.dataset.mode;
    const loop = mode === "loop";
    for (const choice of document.querySelectorAll("[data-mode]")) {
      choice.setAttribute("aria-pressed", String(button === choice));
    }
    get("choose-b").hidden = loop;
    get("loop-fields").hidden = !loop;
    get("distance-fields").hidden = loop;
    if (points.b && pins.b) {
      if (loop) pins.b.remove();
      else pins.b.addTo(map);
    }
    pick(!points.a ? "a" : !loop && !points.b ? "b" : null);
    status(loop ? "Choose a start and a total distance." : "Select points A and B inside the routing area.");
    selectionChanged();
  });
}

for (const id of ["schedule-mode", "route-day", "include-overnight"]) {
  get(id).addEventListener("change", selectionChanged);
}
get("hour").addEventListener("change", () => loadHour(get("hour").value));
get("departure-hour").addEventListener("change", () => {
  get("minute").value = minimumMinute();
  selectionChanged();
  if (get("hour").value !== get("departure-hour").value) {
    get("hour").value = get("departure-hour").value;
    loadHour(get("hour").value);
  }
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
  pick(!points.a ? "a" : mode !== "loop" && !points.b ? "b" : null);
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
function distanceFieldsChanged() {
  const rule = get("distance-mode").value;
  const input = get("route-distance");
  get("distance-value").hidden = rule === "auto";
  const km = Number(input.value);
  get("distance-hint").textContent = !input.checkValidity() ? "" : rule === "around"
    ? `Allowed range: ${formatKm(km * 900)}–${formatKm(km * 1100)} km`
    : `Maximum: ${formatKm(km * 1000)} km`;
  selectionChanged();
}
get("distance-mode").addEventListener("change", distanceFieldsChanged);
get("route-distance").addEventListener("input", distanceFieldsChanged);

for (const field of ["speed", "minute", "distance-target", "max-laps"]) {
  get(field).addEventListener("input", selectionChanged);
}
get("reset").addEventListener("click", () => {
  clearRoutes();
  for (const key of ["a", "b"]) {
    if (pins[key]) pins[key].remove();
    delete points[key];
    delete pins[key];
  }
  get("point-a").textContent = "Choose start on map";
  get("point-b").textContent = "Choose destination on map";
  pick("a");
  updateDeparture();
  status(mode === "loop" ? "Choose a start and a total distance." : "Select points A and B inside the routing area.");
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
  if (properties.laps) {
    const laps = document.createElement("p");
    const deviation = properties.deviation_pct;
    laps.textContent = `${properties.laps} × ${(properties.lap_distance_m / 1000).toFixed(2)} km · ${deviation > 0 ? "+" : ""}${deviation.toFixed(1)}% vs target`;
    card.append(laps);
    if (Number.isInteger(properties.turns)) {
      const turns = document.createElement("p");
      turns.textContent = `${properties.turns} significant ${properties.turns === 1 ? "turn" : "turns"}`;
      card.append(turns);
    }
  }
  if (properties.hours.length > 1) {
    const timing = document.createElement("p");
    timing.textContent = `Uses ${properties.hours.length} map hours.`;
    card.append(timing);
  }
  get("result").append(card);
}

function displayBestTimes(result) {
  const panel = get("result");
  panel.hidden = false;
  if (result.status === "too_late") {
    status(result.day === "today" ? "There is not enough time left today to finish this route." :
      "This route does not fit within tomorrow’s allowed hours.");
    if (result.suggested_day) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "point try-tomorrow";
      button.textContent = "Try tomorrow";
      button.addEventListener("click", () => {
        get("route-day").value = "tomorrow";
        get("build").click();
      });
      panel.append(button);
    }
    return;
  }
  if (!result.options.length) {
    status(result.status === "insufficient_forecast" ? "The current forecast ends too early for this trip." :
      "No route with reliable PM₂.₅ coverage throughout the trip was found.");
    return;
  }
  const methods = result.methods.join(" / ");
  const details = [methods ? methods + " forecast" : "Forecast", "Almaty time"];
  if (result.methods.includes("E3")) details.push("E3 fallback");
  if (result.partial_forecast) details.push("Forecast through " + hours.format(new Date(result.forecast_end_utc)));
  status(details.join(" · "));
  const choices = document.createElement("div");
  choices.className = "time-options profiles";
  choices.setAttribute("role", "group");
  choices.setAttribute("aria-label", "Recommended times and routes");
  const timeOnly = new Intl.DateTimeFormat("en-GB", {timeZone: "Asia/Almaty", timeStyle: "short"});
  const show = (option, button) => {
    for (const choice of choices.children) choice.setAttribute("aria-pressed", String(choice === button));
    if (routes) routes.remove();
    routes = L.geoJSON(option.route, {
      pane: "route", interactive: false, style: {color: "#087b5b", weight: 6, opacity: 0.95},
    }).addTo(map);
    while (panel.lastChild !== choices) panel.lastChild.remove();
    routeCard("cleaner", mode === "loop" ? "Loop" : "Route", option.route.properties);
    const departureHour = new Date(option.departure_utc);
    departureHour.setUTCMinutes(0, 0, 0);
    const hour = [...get("hour").options].find(item => Date.parse(item.value) === +departureHour);
    if (hour && hour.value !== get("hour").value) {
      get("hour").value = hour.value;
      loadHour(hour.value);
    }
    map.fitBounds(routes.getBounds(), {padding: [36, 36], maxZoom: 16});
  };
  for (const option of result.options) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = hours.format(new Date(option.departure_utc)) + " → " +
      timeOnly.format(new Date(option.arrival_utc));
    const detail = document.createElement("small");
    detail.textContent = formatKm(option.route.properties.distance_m) + " km · " +
      option.route.properties.exposure.toFixed(1) + " µg·min/m³";
    button.append(detail);
    button.addEventListener("click", () => show(option, button));
    choices.append(button);
  }
  panel.append(choices);
  show(result.options[0], choices.firstElementChild);
}

function displayLoop(result) {
  routes = L.featureGroup([L.geoJSON(result.route, {
    pane: "route", interactive: false,
    style: {color: "#087b5b", weight: 6, opacity: 0.95},
  })]).addTo(map);
  routeCard("cleaner", "Loop", result.route.properties);
  status(result.status === "optimized"
    ? "Fewer turns among loops with similar estimated exposure."
    : "Loop found with incomplete reliable PM₂.₅ coverage.");
}

function displayComparison(result) {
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
}

function formatKm(metres) {
  return Number((metres / 1000).toFixed(3)).toString();
}

function displayLimited(result) {
  const {distance, selected, shortest, shortest_in_range, selected_is_shortest} = result;
  const range = distance.mode === "around"
    ? `${formatKm(distance.lower_m)}–${formatKm(distance.upper_m)} km`
    : `up to ${formatKm(distance.upper_m)} km`;
  const shortestLength = formatKm(Math.ceil(result.minimum_distance_m - 1e-6));
  routes = L.featureGroup().addTo(map);
  if (!selected_is_shortest) {
    routes.addLayer(L.geoJSON(shortest, {
      pane: "route", interactive: false,
      style: {color: shortest_in_range ? "#384788" : "#737d88", weight: 5, opacity: 0.9, dashArray: "8 8"},
    }));
  }
  if (selected) {
    routes.addLayer(L.geoJSON(selected, {
      pane: "route", interactive: false, style: {color: "#087b5b", weight: 5.5, opacity: 0.95},
    }));
    const title = result.status === "optimized"
      ? (selected_is_shortest ? "Shortest route · Lowest estimated exposure" : "Lowest estimated exposure")
      : "Route within distance";
    routeCard("cleaner", title, selected.properties);
  }
  if (!selected_is_shortest) {
    routeCard(shortest_in_range ? "shortest" : "reference",
      shortest_in_range ? "Shortest route" : "Shortest route · Outside requested range",
      shortest.properties);
  }
  if (result.status === "distance_unreachable") {
    status(`Distance is unreachable. The shortest route is ${shortestLength} km, above the ${formatKm(distance.upper_m)} km limit.`, true);
  } else if (result.status === "distance_not_found") {
    status(`No route found within ${range}. The shortest route is ${shortestLength} km.`, true);
  } else if (result.status === "insufficient_coverage") {
    status(`Route found within ${range}. Reliable PM₂.₅ coverage is incomplete.`);
  } else if (result.reduction_pct !== null) {
    status(`${result.reduction_pct.toFixed(1)}% lower estimated exposure than the shortest route.`);
  } else {
    status(`Lowest estimated exposure among the routes found within ${range}.`);
  }
}

get("build").addEventListener("click", async () => {
  clearRoutes();
  const request = routeRequest;
  get("build").disabled = true;
  const loop = mode === "loop";
  const best = bestTimeMode();
  status(best ? "Comparing routes and departure times…" : loop ? "Finding a loop…" : "Comparing routes…");
  const rule = get("distance-mode").value;
  const options = loop
    ? {distance_km: Number(get("distance-target").value), max_laps: Number(get("max-laps").value)}
    : {end: points.b, ...(rule !== "auto" && {distance: {mode: rule, km: Number(get("route-distance").value)}})};
  try {
    const route = {start: points.a, profile, speed_kmh: Number(get("speed").value), ...options};
    const payload = best ? {day: get("route-day").value, include_overnight: get("include-overnight").checked,
      run_id: activeRelease.run_id, route: {type: mode, ...route}} :
      {...route, departure_utc: departure().toISOString(), run_id: activeRelease.run_id};
    const result = await api(best ? "/route/best-time" : loop ? "/route/loop" : "/route/compare", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload),
    });
    if (request !== routeRequest) return;
    if (best) {
      displayBestTimes(result);
      get("result").scrollIntoView({block: "nearest"});
      return;
    }
    if (loop) displayLoop(result);
    else if (result.distance) displayLimited(result);
    else displayComparison(result);
    get("result").hidden = false;
    if (window.matchMedia("(min-width: 731px)").matches) {
      get("result").scrollIntoView({block: "nearest"});
    }
    const bounds = routes.getBounds().extend(pins.a.getLatLng());
    if (!loop) bounds.extend(pins.b.getLatLng());
    map.fitBounds(bounds, {padding: [36, 36], maxZoom: 16});
  } catch (error) {
    if (request !== routeRequest) return;
    if (error.status === 409) await refreshRelease();
    else status(error.message, true);
  } finally {
    if (request === routeRequest) updateDeparture();
  }
});

async function refreshRelease() {
  clearRoutes();
  try {
    await configureRelease(await api("/health"));
    await loadHour(get("hour").value);
    status("The forecast was updated. Choose the departure time and try again.");
  } catch (error) {
    status(error.message, true);
  }
}

async function configureRelease(release) {
  activeRelease = release;
  if (release.kind === "forecast") {
    const headline = release.forecast_mode === "replay" ? "Forecast replay" : "Forecast";
    const model = release.forecast_variant ? `Experimental · ${release.model}${/\bE[03]\b/.test(release.methods) ? " (fallback active)" : ""}`
      : release.model_source === "local_e3" ? "local LightGBM E3"
      : release.methods ? release.methods.replaceAll(",", " / ") : "Team model";
    const stamp = release.forecast_mode === "live" ? release.published_at : release.issue;
    const date = hours.format(new Date(stamp));
    const label = release.forecast_mode === "live" ? "Updated" : "Issue";
    get("release-type").textContent = `${headline} · ${model} · ${label} ${date}`;
  } else {
    get("release-type").textContent = "Historical observations · AirGradient and IDW";
  }

  const hour = get("hour");
  const start = get("departure-hour");
  hour.replaceChildren(...release.hours.map(value => new Option(hours.format(new Date(value)), value)));
  start.replaceChildren(...release.departure_hours.map(value => new Option(hours.format(new Date(value)), value)));
  start.disabled = release.departure_hours.length === 0;
  if (release.kind !== "forecast" && release.departure_hours.length > 1) {
    start.selectedIndex = release.departure_hours.length - 2;
  }
  hour.value = start.value || release.hours[0];
  hour.disabled = release.hours.length < 2;
  get("minute").value = minimumMinute();
  get("minute").disabled = start.disabled;
  profiles = release.profiles;
  for (const button of document.querySelectorAll("[data-profile]")) {
    button.disabled = !profiles.includes(button.dataset.profile);
  }
  if (!profiles.includes(profile) && profiles.length) {
    document.querySelector(`[data-profile="${profiles[0]}"]`).click();
  }
  if (!profiles.length) status("The local street graph is unavailable.");
  else if (start.disabled) status("The forecast horizon has expired. Publish a fresh forecast to plan a route.");
  updateDeparture();
}

async function start() {
  try {
    const release = await api("/health");
    await configureRelease(release);
    map.fitBounds(release.map_bounds, {padding: [16, 16], maxZoom: 12, animate: false});
    streetRequestsEnabled = true;
    await Promise.all([loadHour(get("hour").value), loadStreets()]);
  } catch (error) {
    get("release-type").textContent = error.message;
  }
}
start();

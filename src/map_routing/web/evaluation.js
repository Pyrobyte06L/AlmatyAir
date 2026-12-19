const field = (id) => document.getElementById(id);
const clock = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Almaty", dateStyle: "medium", timeStyle: "short",
});
const stamp = (value) => clock.format(new Date(value));

async function json(path) {
  const response = await fetch(path);
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(typeof data.detail === "string" ? data.detail : "Comparison could not be generated.");
  }
  return response.json();
}

for (let hour = 0; hour < 24; hour++) {
  const value = String(hour).padStart(2, "0");
  field("hour").add(new Option(value + ":00", value));
}

field("controls").addEventListener("submit", async (event) => {
  event.preventDefault();
  field("compare").disabled = true;
  for (const id of ["maps", "metrics", "details"]) field(id).hidden = true;
  field("status").textContent = "Recreating the forecast and rendering both maps…";
  try {
    const params = new URLSearchParams({
      target: `${field("date").value}T${field("hour").value}:00:00+05:00`,
      horizon: field("horizon").value,
      view: field("view").value,
    });
    const result = await json("/evaluation/images?" + params);
    for (const name of ["observed", "forecast"]) field(name).src = "data:image/png;base64," + result.images[name];
    field("status").textContent = `Target ${stamp(result.target)} · Issue ${stamp(result.issue)} · ${result.methods}`;
    field("details").textContent = `Latest model input ${stamp(result.latest)} · ` +
      (result.weather ? `ECMWF IFS cycle ${result.weather} UTC` : "Weather-based E6 unavailable for this replay");
    const m = result.metrics;
    field("metrics").textContent = m.cells
      ? `${m.cells} comparable cells · MAE ${m.mae} µg/m³ · Peak ${m.observed_peak} observed / ${m.forecast_peak} forecast µg/m³`
      : "No comparable cells in this area.";
    for (const id of ["maps", "metrics", "details"]) field(id).hidden = false;
  } catch (error) {
    field("status").textContent = error.message;
  } finally {
    field("compare").disabled = false;
  }
});

json("/evaluation/range").then(({first, last, date, hour}) => {
  Object.assign(field("date"), {min: first, max: last, value: date});
  field("hour").value = String(hour).padStart(2, "0");
  field("compare").disabled = false;
  field("status").textContent = "Choose a target hour and how far ahead to forecast.";
}).catch((error) => {
  field("status").textContent = error.message;
});

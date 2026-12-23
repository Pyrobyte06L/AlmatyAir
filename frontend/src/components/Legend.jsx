import { colorStops, gradient } from "@/lib/colors";

const pmTitle = <>PM<sub>2.5</sub>, µg/m³</>;

export default function Legend({ title = pmTitle, stops = colorStops, format, note = "Paler areas have few sensors nearby." }) {
  const last = stops.length - 1;
  const label = format ?? ((value, i) => (i === last ? `${value}+` : value));
  return (
    <section aria-label="Color scale" className="space-y-1.5">
      <p className="text-sm font-medium">{title}</p>
      <div className="h-2 rounded-full" style={{ background: gradient(stops) }} />
      <div className="font-data flex justify-between text-xs text-muted-foreground">
        {stops.map(([value], i) => (
          <span key={value}>{label(value, i)}</span>
        ))}
      </div>
      {note && <p className="text-xs text-muted-foreground">{note}</p>}
    </section>
  );
}
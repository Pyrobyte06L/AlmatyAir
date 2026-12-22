import { colorStops, gradientCss } from "@/lib/colors";

export default function Legend() {
  const last = colorStops.length - 1;
  return (
    <section aria-label="PM2.5 color scale" className="space-y-1.5">
      <p className="text-sm font-medium">PM<sub>2.5</sub>, µg/m³</p>
      <div className="h-2 rounded-full" style={{ background: gradientCss }} />
      <div className="font-data flex justify-between text-xs text-muted-foreground">
        {colorStops.map(([value], i) => (
          <span key={value}>{i === last ? `${value}+` : value}</span>
        ))}
      </div>
      <p className="text-xs text-muted-foreground">Faded cells have few sensors nearby.</p>
    </section>
  );
}
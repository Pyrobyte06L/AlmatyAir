// Выбор отправления по времени Алматы. Из доступных часов API и выбора пользователя
// получаем момент в UTC или условия поиска лучшего времени. Открыть на #/route.
import { useRef, useState } from "react";
import { ChevronDown, Clock3 } from "lucide-react";
import { availableTimes, formatHour, formatTime } from "@/lib/time";
import { Button } from "./ui/button";
import { Segmented } from "./Pickers";

const minute = 60000;
const hour = 60 * minute;
const dateKey = ms => new Date(ms + 5 * hour).toISOString().slice(0, 10);
const dateLabel = (ms) => dateKey(ms) === dateKey(Date.now()) ? "Today"
  : dateKey(ms) === dateKey(Date.now() + 24 * hour) ? "Tomorrow" : formatHour(ms).split(", ").slice(0, 2).join(", ");

export default function Departure({ health, value, onChange }) {
  const dialog = useRef(null);
  const [draft, setDraft] = useState(value);
  const { first, hours, valid } = availableTimes(health);
  const days = [...new Set(hours.map(dateKey))];
  const day = draft.date ?? days[0];
  const slots = hours.filter(h => dateKey(h) === day);
  const min = Math.max(first, slots[0]);
  const time = draft.time ?? (slots.length ? formatTime(min) : "");
  const chosen = slots.length && time ? Date.parse(day + "T" + time + ":00+05:00") : NaN;
  const label = value.mode === "best" ? "Best time · " + (value.day === "today" ? "Today" : "Tomorrow")
    : value.mode === "now" ? "Leave now" : dateLabel(value.at) + ", " + formatTime(value.at);

  function apply() {
    onChange({ mode: draft.mode, day: draft.day, overnight: draft.overnight, at: chosen });
    dialog.current.close();
  }

  return (
    <>
      <button type="button" className="planner-row" onClick={() => {
        setDraft({ ...value, date: valid(value.at) ? dateKey(value.at) : undefined,
          time: valid(value.at) ? formatTime(value.at) : undefined });
        dialog.current.showModal();
      }}><Clock3 size={18} />{label}<ChevronDown size={17} className="ml-auto" /></button>
      <dialog ref={dialog} className="m-auto w-84 max-w-[94vw] space-y-4 rounded-2xl border bg-[var(--panel)] p-5 text-foreground shadow-xl backdrop:bg-black/50" aria-label="Departure">
        <h3 className="text-lg font-semibold">Departure · Almaty time</h3>
        {[["now", "Leave now"], ["time", "Leave at"], ["best", "Find the best time"]].map(([mode, text]) =>
          <label key={mode} className="flex cursor-pointer items-center gap-3">
            <input type="radio" name="departure" checked={mode === draft.mode} onChange={() => setDraft({ ...draft, mode })} />{text}
          </label>)}
        {draft.mode === "best" ? <>
          <Segmented label="Day" value={draft.day} onChange={v => setDraft({ ...draft, day: v })}
            options={[{ id: "today", label: "Today" }, { id: "tomorrow", label: "Tomorrow" }]} />
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={draft.overnight} onChange={e => setDraft({ ...draft, overnight: e.target.checked })} />
            Include overnight
          </label>
        </> : !slots.length ? <p>No departure times available.</p> : draft.mode === "time" && <>
          <div className="flex gap-2">
            <select aria-label="Departure date" className="min-w-0 flex-1 rounded-lg border bg-card p-2" value={day}
              onChange={e => setDraft({ ...draft, date: e.target.value, time: undefined })}>
              {days.map(d => <option key={d} value={d}>{dateLabel(hours.find(h => dateKey(h) === d))}</option>)}
            </select>
            <input aria-label="Departure time" className="rounded-lg border bg-card px-2" type="time" value={time}
              min={formatTime(min)} max={formatTime(slots.at(-1) + 59 * minute)} onChange={e => setDraft({ ...draft, time: e.target.value })} />
          </div>
          <div className="flex gap-2">{[30, 60, 120].map(n => {
            const t = first + n * minute;
            return <Button key={n} variant="outline" disabled={!valid(t)} onClick={() => setDraft({ ...draft, date: dateKey(t), time: formatTime(t) })}>
              {n === 30 ? "+30 min" : "+" + n / 60 + " h"}</Button>;
          })}</div>
          {!valid(chosen) && <p role="alert" className="text-sm">Choose a future time within the forecast.</p>}
        </>}
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={() => dialog.current.close()}>Cancel</Button>
          <Button disabled={draft.mode === "time" ? !valid(chosen) : draft.mode === "now" && !hours.length} onClick={apply}>Apply</Button>
        </div>
      </dialog>
    </>
  );
}

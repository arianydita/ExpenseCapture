"use client";
import { useState } from "react";
import { Bar, BarChart, CartesianGrid, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { EmptyState } from "@/components/ui";
import { money } from "@/lib/types";

/** Categorical palette (validated: adjacent CVD ΔE ≥ 11.8, normal-vision ΔE ≥ 20.5 on white).
 *  Colours follow the entity and never change with filters or rank. Several slots are below 3:1
 *  contrast on white, so every chart ships a legend + tooltip + "View as table". */
export const PALETTE = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"];
export const CATEGORIES = ["meals", "lodging", "transport", "communication", "other"] as const;
export const CATEGORY_LABEL: Record<string, string> = {
  meals: "Meals", lodging: "Lodging", transport: "Transport", communication: "Communication", other: "Other",
};
export const categoryColor = (c: string) => PALETTE[Math.max(0, CATEGORIES.indexOf(c as (typeof CATEGORIES)[number]))] ?? PALETTE[4];

const GRID = "#e5e7eb";
const AXIS = { fontSize: 12, fill: "#475569" };
const fmtShort = (v: number) => (v >= 1e9 ? `${(v / 1e9).toFixed(1)}B` : v >= 1e6 ? `${(v / 1e6).toFixed(1)}M` : v >= 1e3 ? `${Math.round(v / 1e3)}k` : String(v));

export function Legend({ items }: { items: { label: string; color: string }[] }) {
  return (
    <ul className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-700" aria-label="Legend">
      {items.map((i) => (
        <li key={i.label} className="flex items-center gap-1.5">
          <span aria-hidden className="inline-block h-2.5 w-2.5 rounded-sm" style={{ background: i.color }} />{i.label}
        </li>
      ))}
    </ul>
  );
}

export function ChartCard({ title, subtitle, table, children }: { title: string; subtitle?: string; table: React.ReactNode; children: React.ReactNode }) {
  const [asTable, setAsTable] = useState(false);
  return (
    <figure className="card">
      <div className="mb-2 flex items-start justify-between gap-2">
        <figcaption><span className="text-sm font-medium">{title}</span>{subtitle && <span className="block text-xs text-slate-500">{subtitle}</span>}</figcaption>
        <button className="btn-secondary shrink-0 px-2 py-0.5 text-xs" aria-pressed={asTable} onClick={() => setAsTable(!asTable)}>{asTable ? "Chart" : "Table"}</button>
      </div>
      {asTable ? <div className="overflow-x-auto">{table}</div> : children}
    </figure>
  );
}

type Tip = { active?: boolean; payload?: { dataKey: string; value: number; payload: Record<string, unknown> }[]; label?: string };

function StackTooltip({ active, payload, label }: Tip) {
  if (!active || !payload?.length) return null;
  const row = payload[0].payload;
  const parts = payload.filter((p) => Number(p.value) > 0);
  return (
    <div className="rounded-md bg-white px-3 py-2 text-xs shadow-lg ring-1 ring-slate-200">
      <p className="mb-1 font-medium text-slate-900">{String(row.long ?? label)}</p>
      {parts.map((p) => (
        <p key={p.dataKey} className="flex items-center justify-between gap-4 text-slate-700">
          <span className="flex items-center gap-1.5"><span aria-hidden className="inline-block h-2 w-2 rounded-sm" style={{ background: categoryColor(p.dataKey) }} />{CATEGORY_LABEL[p.dataKey] ?? p.dataKey}</span>
          <span className="tabular-nums">{money(p.value, "IDR")}</span>
        </p>
      ))}
      <p className="mt-1 flex justify-between gap-4 border-t border-slate-100 pt-1 font-medium text-slate-900"><span>Total</span><span className="tabular-nums">{money(Number(row.total), "IDR")}</span></p>
    </div>
  );
}

export type PeriodRow = { key: string; label: string; long: string; total: number } & Record<string, number | string>;

/** Spending per period (week or month), stacked by category, in IDR. */
export function StackedSpend({ rows, title, subtitle }: { rows: PeriodRow[]; title: string; subtitle?: string }) {
  const cats = CATEGORIES.filter((c) => rows.some((r) => Number(r[c] || 0) > 0));
  if (!rows.length) return <ChartCard title={title} subtitle={subtitle} table={null}><EmptyState title="No spending yet." /></ChartCard>;
  const table = (
    <table className="w-full text-sm">
      <thead><tr><th className="th">Period</th>{cats.map((c) => <th key={c} className="th text-right">{CATEGORY_LABEL[c]}</th>)}<th className="th text-right">Total</th></tr></thead>
      <tbody>{rows.map((r) => (
        <tr key={r.key} className="border-t border-slate-100">
          <td className="td whitespace-nowrap">{r.long}</td>
          {cats.map((c) => <td key={c} className="td text-right tabular-nums">{Number(r[c] || 0) ? money(Number(r[c]), "IDR") : "—"}</td>)}
          <td className="td text-right font-medium tabular-nums">{money(r.total, "IDR")}</td>
        </tr>))}</tbody>
    </table>
  );
  return (
    <ChartCard title={title} subtitle={subtitle} table={table}>
      <Legend items={cats.map((c) => ({ label: CATEGORY_LABEL[c], color: categoryColor(c) }))} />
      <div className="h-64">
        <ResponsiveContainer>
          <BarChart data={rows} margin={{ top: 8, right: 8, left: 0, bottom: 0 }} barCategoryGap="28%">
            <CartesianGrid stroke={GRID} vertical={false} />
            <XAxis dataKey="label" tick={AXIS} tickLine={false} axisLine={{ stroke: GRID }} interval="preserveStartEnd" />
            <YAxis tickFormatter={fmtShort} tick={AXIS} tickLine={false} axisLine={false} width={48} />
            <Tooltip content={<StackTooltip />} cursor={{ fill: "rgba(148,163,184,0.12)" }} />
            {cats.map((c, i) => (
              <Bar key={c} dataKey={c} stackId="spend" fill={categoryColor(c)} stroke="#ffffff" strokeWidth={2}
                radius={i === cats.length - 1 ? [4, 4, 0, 0] : [0, 0, 0, 0]} maxBarSize={56} isAnimationActive={false} />
            ))}
          </BarChart>
        </ResponsiveContainer>
      </div>
    </ChartCard>
  );
}

/** One bar per item, each with its own fixed colour (identity), e.g. spend by category or claims by status. */
export function ColouredBars({ rows, title, subtitle, valueLabel, format, layout = "horizontal" }: {
  rows: { name: string; value: number; color: string; note?: string }[]; title: string; subtitle?: string; valueLabel: string;
  format: (v: number) => string; layout?: "horizontal" | "vertical";
}) {
  if (!rows.length) return <ChartCard title={title} subtitle={subtitle} table={null}><EmptyState title="Nothing to show yet." /></ChartCard>;
  const table = (
    <table className="w-full text-sm">
      <thead><tr><th className="th">Name</th><th className="th text-right">{valueLabel}</th></tr></thead>
      <tbody>{rows.map((r) => <tr key={r.name} className="border-t border-slate-100"><td className="td">{r.name}</td><td className="td text-right tabular-nums">{format(r.value)}{r.note ? ` · ${r.note}` : ""}</td></tr>)}</tbody>
    </table>
  );
  const vertical = layout === "vertical";
  return (
    <ChartCard title={title} subtitle={subtitle} table={table}>
      {/* one series: each bar is named on its axis, so no legend is needed */}
      <div className="h-64">
        <ResponsiveContainer>
          <BarChart data={rows} layout={vertical ? "vertical" : "horizontal"} margin={{ top: 8, right: 12, left: vertical ? 8 : 0, bottom: 0 }} barCategoryGap="24%">
            <CartesianGrid stroke={GRID} vertical={vertical} horizontal={!vertical} />
            {vertical ? <>
              <XAxis type="number" tickFormatter={fmtShort} allowDecimals={false} tick={AXIS} tickLine={false} axisLine={false} />
              <YAxis type="category" dataKey="name" tick={AXIS} tickLine={false} axisLine={{ stroke: GRID }} width={140} />
            </> : <>
              <XAxis dataKey="name" tick={AXIS} tickLine={false} axisLine={{ stroke: GRID }} />
              <YAxis tickFormatter={fmtShort} tick={AXIS} tickLine={false} axisLine={false} width={48} />
            </>}
            <Tooltip cursor={{ fill: "rgba(148,163,184,0.12)" }}
              formatter={(v, _n, item) => [`${format(Number(v))}${item?.payload?.note ? ` · ${item.payload.note}` : ""}`, valueLabel]} />
            <Bar dataKey="value" radius={vertical ? [0, 4, 4, 0] : [4, 4, 0, 0]} maxBarSize={48} isAnimationActive={false}>
              {rows.map((r) => <Cell key={r.name} fill={r.color} />)}
            </Bar>
          </BarChart>
        </ResponsiveContainer>
      </div>
    </ChartCard>
  );
}

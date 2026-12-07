"use client";

import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  Bar, BarChart, CartesianGrid, LabelList, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/popover";
import { Input } from "@/components/ui/input";
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from "@/components/ui/select";
import {
  Table, TableBody, TableCell, TableHead, TableHeader, TableRow,
} from "@/components/ui/table";
import { ComposableMap, Geographies, Geography } from "react-simple-maps";

const GREEN = "#2d6a4f";
const SERIES_COLORS = ["#2d6a4f", "#40916c", "#74c69d", "#1b4332", "#52796f", "#95d5b2", "#b08968", "#9c6644"];
const TOP_N = 15; // breakdown bars shown (avoids a long tail of invisible ~0 bars)
type Metric = "obl" | "txn";

type Item = { label: string; obl: number; txn: number };
type Dim = { label: string; categorical: boolean; periods: Record<string, Item[]> };
type TS = { fy: string; agency: string; sub: string; obl: number; txn: number };
type Agency = { name: string; slug: string };
type Data = {
  years: string[];
  kpis: Record<string, { obl: number; txn: number }>;
  dims: Record<string, Dim>;
  timeseries: TS[];
  agencies?: Agency[];
  lazy_dims?: string[]; // dims served from their own {dataset}.{key}.json (e.g. "county")
};

// One "Group by" option within a Breakdown card. Each option carries its OWN capabilities:
// a map type (geo), whether it supports a fiscal-year range, whether it's an all-years-only
// dim (no year control), and a raw-label -> display crosswalk. So one card can mix a
// State choropleth, a County choropleth, and a ZIP bar chart under a single toggle.
type Group = {
  dimKey: string;
  allDim?: Dim;                       // all-agencies dim (absent for lazy groups; see lazyFile)
  label: string;
  geo?: "state" | "county";          // render a choropleth of this kind in Map view
  range?: boolean;                    // offer an exact fiscal-year range (needs per-year periods)
  allYears?: boolean;                 // dim is stored all-years-only; hide the year control
  labelMap?: Record<string, string>;  // raw value -> display label (e.g. FIPS -> "County, ST")
  note?: string;                      // caveat shown under the chart when this group is active
  lazyFile?: string;                  // fetch /precomputed/{lazyFile}.json for this dim on demand
};

// lazily-fetched dim files ({dataset}.county.json etc.), cached across group toggles
const lazyCache: Record<string, Promise<(Dim & { county_names?: Record<string, string> }) | null>> = {};
function getLazyDim(file: string) {
  if (!lazyCache[file]) {
    lazyCache[file] = fetch(`/precomputed/${file}.json`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  }
  return lazyCache[file];
}

// US state/territory codes -> full names (the state dim stores recipient_state_code)
const STATE_NAMES: Record<string, string> = {
  AL: "Alabama", AK: "Alaska", AZ: "Arizona", AR: "Arkansas", CA: "California", CO: "Colorado",
  CT: "Connecticut", DE: "Delaware", DC: "District of Columbia", FL: "Florida", GA: "Georgia",
  HI: "Hawaii", ID: "Idaho", IL: "Illinois", IN: "Indiana", IA: "Iowa", KS: "Kansas", KY: "Kentucky",
  LA: "Louisiana", ME: "Maine", MD: "Maryland", MA: "Massachusetts", MI: "Michigan", MN: "Minnesota",
  MS: "Mississippi", MO: "Missouri", MT: "Montana", NE: "Nebraska", NV: "Nevada", NH: "New Hampshire",
  NJ: "New Jersey", NM: "New Mexico", NY: "New York", NC: "North Carolina", ND: "North Dakota",
  OH: "Ohio", OK: "Oklahoma", OR: "Oregon", PA: "Pennsylvania", RI: "Rhode Island", SC: "South Carolina",
  SD: "South Dakota", TN: "Tennessee", TX: "Texas", UT: "Utah", VT: "Vermont", VA: "Virginia",
  WA: "Washington", WV: "West Virginia", WI: "Wisconsin", WY: "Wyoming",
  PR: "Puerto Rico", GU: "Guam", VI: "U.S. Virgin Islands", AS: "American Samoa", MP: "Northern Mariana Islands",
};

const fmtUSD = (v: number) => {
  const a = Math.abs(v);
  if (a >= 1e12) return `$${(v / 1e12).toFixed(2)}T`;
  if (a >= 1e9) return `$${(v / 1e9).toFixed(1)}B`;
  if (a >= 1e6) return `$${(v / 1e6).toFixed(1)}M`;
  return `$${Math.round(v).toLocaleString()}`;
};
const fmtNum = (v: number) => Math.round(v).toLocaleString();
const fmt = (m: Metric) => (m === "obl" ? fmtUSD : fmtNum);
const metricLabel = (m: Metric) => (m === "obl" ? "Obligations" : "Transactions");

function downloadCSV(rows: (string | number)[][], name: string) {
  const esc = (x: unknown) => (x == null ? "" : `"${String(x).replace(/"/g, '""')}"`);
  const csv = rows.map((r) => r.map(esc).join(",")).join("\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" })); a.download = name; a.click();
}

function Typeahead({ label, value, options, onChange, allLabel }: {
  label: string; value: string; options: string[]; onChange: (v: string) => void; allLabel?: string;
}) {
  const [q, setQ] = useState("");
  const [open, setOpen] = useState(false);
  const all = allLabel || `All ${label.toLowerCase()}`;
  const shown = (q ? options.filter((o) => o.toLowerCase().includes(q.toLowerCase())) : options).slice(0, 200);
  return (
    <div className="min-w-[14rem] flex-1">
      <div className="mb-1 text-sm font-medium">{label}</div>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger className="flex h-9 w-full items-center justify-between rounded border bg-background px-3 text-sm hover:bg-muted">
          <span className={value ? "" : "text-muted-foreground"}>{value || all}</span>
          <span className="text-muted-foreground">▾</span>
        </PopoverTrigger>
        <PopoverContent className="w-72 p-2" align="start">
          <Input className="mb-2 h-8" placeholder="Search…" value={q} onChange={(e) => setQ(e.target.value)} />
          <div className="max-h-64 space-y-0.5 overflow-y-auto">
            <button className="block w-full rounded px-2 py-1 text-left text-sm hover:bg-muted"
              onClick={() => { onChange(""); setOpen(false); }}>{all}</button>
            {shown.map((o) => (
              <button key={o} className={`block w-full truncate rounded px-2 py-1 text-left text-sm hover:bg-muted ${o === value ? "bg-primary/10 font-medium" : ""}`}
                onClick={() => { onChange(o); setOpen(false); }}>{o}</button>
            ))}
            {shown.length === 0 && <p className="px-2 py-1 text-xs text-muted-foreground">no match</p>}
          </div>
        </PopoverContent>
      </Popover>
    </div>
  );
}

function Toggle<T extends string>({ value, onChange, opts }: { value: T; onChange: (v: T) => void; opts: { v: T; label: string }[] }) {
  return (
    <div className="flex items-center gap-1 rounded border p-0.5">
      {opts.map((o) => (
        <Button key={o.v} size="sm" variant={value === o.v ? "default" : "ghost"} onClick={() => onChange(o.v)}>{o.label}</Button>
      ))}
    </div>
  );
}

function SpendingOverTime({ data }: { data: Data }) {
  const [agency, setAgency] = useState(""); // agency name; "" = all agencies
  const [by, setBy] = useState<"none" | "agency" | "sub">("none");
  const [metric, setMetric] = useState<Metric>("obl");
  const [asTable, setAsTable] = useState(false);
  const [from, setFrom] = useState(data.years[0]);
  const [to, setTo] = useState(data.years[data.years.length - 1]);

  // This tool's own filters: an agency (optional) + what to DISAGGREGATE by (nothing / agency /
  // sub-agency) + a fiscal-year range — all from the (fy × agency × sub) cube, client-side.
  const ts = data.timeseries ?? [];
  const agencyNames = useMemo(() => Array.from(new Set(ts.map((r) => r.agency))).sort(), [ts]);
  const f = fmt(metric);
  const yrs = useMemo(() => data.years.filter((y) => y >= from && y <= to), [data.years, from, to]);
  const { chartData, series, allItems } = useMemo(() => {
    const val = (r: TS) => (metric === "obl" ? r.obl : r.txn);
    const inRange = (r: TS) => r.fy >= from && r.fy <= to && (!agency || r.agency === agency);
    if (by === "none") {
      const acc: Record<string, number> = {};
      for (const r of ts) if (inRange(r)) acc[r.fy] = (acc[r.fy] || 0) + val(r);
      const chartData: Record<string, string | number>[] = yrs.map((y) => ({ fy: y, Total: acc[y] || 0 }));
      return { chartData, series: ["Total"], allItems: [] as { key: string; total: number; byYear: Record<string, number> }[] };
    }
    const keyOf = (r: TS) => (by === "agency" ? r.agency : r.sub);
    // full grid: every item × year (the table shows all of these; the chart only the top 8)
    const byKey: Record<string, Record<string, number>> = {};
    const totals: Record<string, number> = {};
    for (const r of ts) {
      if (!inRange(r)) continue;
      const k = keyOf(r);
      (byKey[k] ||= {})[r.fy] = (byKey[k][r.fy] || 0) + val(r);
      totals[k] = (totals[k] || 0) + val(r);
    }
    const sortedKeys = Object.keys(totals).sort((a, b) => totals[b] - totals[a]);
    const top = sortedKeys.slice(0, 8);
    const chartData = yrs.map((y) => {
      const row: Record<string, string | number> = { fy: y };
      for (const k of top) row[k] = byKey[k]?.[y] || 0;
      return row;
    });
    const allItems = sortedKeys.map((k) => ({ key: k, total: totals[k], byYear: byKey[k] }));
    return { chartData, series: top, allItems };
  }, [ts, yrs, from, to, metric, by, agency]);
  const chartTitle = by === "none" ? `${metricLabel(metric)} over time`
    : by === "agency" ? `${metricLabel(metric)} by agency` : `${metricLabel(metric)} by sub-agency`;
  return (
    <Card>
      <CardHeader className="space-y-3">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <CardTitle className="text-base">{chartTitle}</CardTitle>
            {by !== "none" && <div className="text-xs text-muted-foreground">FY{from}–{to} · all {allItems.length} {by === "agency" ? "agencies" : "sub-agencies"}</div>}
          </div>
          <Button size="sm" variant="outline" onClick={() => downloadCSV(
            by === "none"
              ? [["fiscal_year", metric], ...chartData.map((d) => [d.fy as string, (d.Total as number) ?? 0])]
              : [[by === "agency" ? "agency" : "sub_agency", ...yrs, "total"],
                 ...allItems.map((it) => [it.key, ...yrs.map((y) => it.byYear[y] || 0), it.total])],
            "spending_over_time.csv")}>Export</Button>
        </div>
        <div className="flex flex-wrap items-end gap-x-4 gap-y-3">
          <Typeahead label="Agency" value={agency} options={agencyNames} onChange={setAgency} allLabel="All agencies" />
          <div>
            <div className="mb-1 text-sm font-medium">Disaggregate by</div>
            <Select value={by} onValueChange={(v) => setBy((v as "none" | "agency" | "sub") ?? "none")}
              items={{ none: "Nothing (total)", agency: "Agency", sub: "Sub-agency" }}>
              <SelectTrigger className="h-9 w-48"><SelectValue /></SelectTrigger>
              <SelectContent>
                <SelectItem value="none">Nothing (total)</SelectItem>
                <SelectItem value="agency">Agency</SelectItem>
                <SelectItem value="sub">Sub-agency</SelectItem>
              </SelectContent>
            </Select>
          </div>
          <div>
            <div className="mb-1 text-sm font-medium">Fiscal year range</div>
            <div className="flex items-center gap-1">
              <Select value={from} onValueChange={(v) => setFrom(v ?? from)}>
                <SelectTrigger className="h-9 w-24"><SelectValue /></SelectTrigger>
                <SelectContent>{data.years.map((y) => <SelectItem key={y} value={y}>{y}</SelectItem>)}</SelectContent>
              </Select>
              <span className="text-muted-foreground">–</span>
              <Select value={to} onValueChange={(v) => setTo(v ?? to)}>
                <SelectTrigger className="h-9 w-24"><SelectValue /></SelectTrigger>
                <SelectContent>{data.years.map((y) => <SelectItem key={y} value={y}>{y}</SelectItem>)}</SelectContent>
              </Select>
            </div>
          </div>
          <div>
            <div className="mb-1 text-sm font-medium">Measure</div>
            <Toggle value={metric} onChange={setMetric} opts={[{ v: "obl", label: "Obligations" }, { v: "txn", label: "Transactions" }]} />
          </div>
          <div>
            <div className="mb-1 text-sm font-medium">View</div>
            <Toggle value={asTable ? "t" : "c"} onChange={(v) => setAsTable(v === "t")} opts={[{ v: "c", label: "Graph" }, { v: "t", label: "Table" }]} />
          </div>
        </div>
      </CardHeader>
      <CardContent>
        {asTable ? (
          <div className="max-h-[460px] overflow-auto rounded border">
            <Table>
              {by === "none" ? (
                <>
                  <TableHeader className="sticky top-0 bg-muted"><TableRow>
                    <TableHead>Fiscal year</TableHead><TableHead className="text-right">{metricLabel(metric)}</TableHead>
                  </TableRow></TableHeader>
                  <TableBody>{chartData.map((d) => (
                    <TableRow key={d.fy as string}>
                      <TableCell className="font-medium">{d.fy}</TableCell>
                      <TableCell className="text-right tabular-nums">{f((d.Total as number) || 0)}</TableCell>
                    </TableRow>
                  ))}</TableBody>
                </>
              ) : (
                // every item is a ROW (all of them); years across, total last
                <>
                  <TableHeader className="sticky top-0 bg-muted"><TableRow>
                    <TableHead>{by === "agency" ? "Agency" : "Sub-agency"}</TableHead>
                    {yrs.map((y) => <TableHead key={y} className="text-right">{y}</TableHead>)}
                    <TableHead className="text-right font-semibold">Total</TableHead>
                  </TableRow></TableHeader>
                  <TableBody>{allItems.map((it) => (
                    <TableRow key={it.key}>
                      <TableCell className="whitespace-nowrap font-medium">{it.key}</TableCell>
                      {yrs.map((y) => <TableCell key={y} className="text-right tabular-nums">{f(it.byYear[y] || 0)}</TableCell>)}
                      <TableCell className="text-right font-semibold tabular-nums">{f(it.total)}</TableCell>
                    </TableRow>
                  ))}</TableBody>
                </>
              )}
            </Table>
          </div>
        ) : by === "none" ? (
          <ResponsiveContainer width="100%" height={320}>
            <LineChart data={chartData} margin={{ left: 12, right: 16, top: 4, bottom: 4 }}>
              <CartesianGrid stroke="#eee" />
              <XAxis dataKey="fy" fontSize={12} stroke="#888" />
              <YAxis tickFormatter={(v) => f(v as number)} fontSize={12} stroke="#888" width={70} />
              <Tooltip formatter={(v) => f(v as number)} />
              <Line type="monotone" dataKey="Total" stroke={GREEN} strokeWidth={2} dot={{ r: 2 }} />
            </LineChart>
          </ResponsiveContainer>
        ) : (
          // every item as a bar — all of them, sorted; scroll to see the long tail (OPM style)
          <div className="max-h-[540px] overflow-y-auto pr-1">
            <ResponsiveContainer width="100%" height={Math.max(260, allItems.length * 24)}>
              <BarChart data={allItems.map((it) => ({ label: it.key, value: it.total }))} layout="vertical" margin={{ left: 8, right: 90, top: 4, bottom: 4 }}>
                <CartesianGrid horizontal={false} stroke="#eee" />
                <XAxis type="number" tickFormatter={(v) => f(v as number)} fontSize={11} stroke="#888" />
                <YAxis type="category" dataKey="label" width={240} fontSize={11} stroke="#555" interval={0}
                  tickFormatter={(v: string) => (v.length > 38 ? v.slice(0, 37) + "…" : v)} />
                <Tooltip formatter={(v) => f(v as number)} labelFormatter={(l) => String(l)} cursor={{ fill: "rgba(45,106,79,0.06)" }} />
                <Bar dataKey="value" fill={GREEN} radius={[0, 2, 2, 0]}>
                  <LabelList dataKey="value" position="right" formatter={(v) => f(Number(v))} fontSize={10} fill="#555" />
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        )}
        {by === "none" && (
          <p className="mt-2 text-xs text-muted-foreground">
            FY{data.years[data.years.length - 1]} is a partial year (still in progress) — the most recent point is incomplete and will keep rising.
          </p>
        )}
      </CardContent>
    </Card>
  );
}

// per-agency precomputed file (same schema), fetched + cached on demand
const agencyCache: Record<string, Promise<Data | null>> = {};
function getAgencyData(dataset: string, slug: string): Promise<Data | null> {
  const k = `${dataset}/${slug}`;
  if (!agencyCache[k]) {
    agencyCache[k] = fetch(`/precomputed/${dataset}/agency/${slug}.json`)
      .then((r) => (r.ok ? r.json() : null)).catch(() => null);
  }
  return agencyCache[k];
}

// US choropleth: states colored by value (full state list, not just top N).
function StateMap({ valueByName, metric }: { valueByName: Record<string, number>; metric: Metric }) {
  const [hover, setHover] = useState<{ name: string; value: number } | null>(null);
  const max = Math.max(1, ...Object.values(valueByName));
  const f = fmt(metric);
  const fill = (v: number) => (v ? `rgba(45,106,79,${(0.12 + 0.88 * Math.sqrt(v / max)).toFixed(3)})` : "#eef0f0");
  return (
    <div className="relative">
      <ComposableMap projection="geoAlbersUsa" width={900} height={500} style={{ width: "100%", height: "auto" }}>
        <Geographies geography="/us-states-10m.json">
          {({ geographies }: { geographies: { rsmKey: string; properties: { name: string } }[] }) =>
            geographies.map((geo) => {
              const v = valueByName[geo.properties.name] || 0;
              return (
                <Geography key={geo.rsmKey} geography={geo} fill={fill(v)} stroke="#fff" strokeWidth={0.5}
                  onMouseEnter={() => setHover({ name: geo.properties.name, value: v })}
                  onMouseLeave={() => setHover(null)}
                  style={{ default: { outline: "none" }, hover: { outline: "none", fill: GREEN }, pressed: { outline: "none" } }} />
              );
            })}
        </Geographies>
      </ComposableMap>
      <div className="absolute left-2 top-2 rounded border bg-background/90 px-2 py-1 text-sm shadow-sm">
        {hover ? <><span className="font-medium">{hover.name}</span>: {f(hover.value)}</> : <span className="text-muted-foreground">Hover a state</span>}
      </div>
    </div>
  );
}

// US county choropleth: counties colored by value, keyed on 5-digit FIPS (the topojson's
// feature id). `names` maps FIPS -> "County, ST" for the hover label.
function CountyMap({ valueByFips, names, metric }: { valueByFips: Record<string, number>; names: Record<string, string>; metric: Metric }) {
  const [hover, setHover] = useState<{ name: string; value: number } | null>(null);
  const max = Math.max(1, ...Object.values(valueByFips));
  const f = fmt(metric);
  const fill = (v: number) => (v ? `rgba(45,106,79,${(0.12 + 0.88 * Math.sqrt(v / max)).toFixed(3)})` : "#eef0f0");
  return (
    <div className="relative">
      <ComposableMap projection="geoAlbersUsa" width={900} height={500} style={{ width: "100%", height: "auto" }}>
        <Geographies geography="/us-counties-10m.json">
          {({ geographies }: { geographies: { rsmKey: string; id: string; properties: { name: string } }[] }) =>
            geographies.map((geo) => {
              const v = valueByFips[geo.id] || 0;
              return (
                <Geography key={geo.rsmKey} geography={geo} fill={fill(v)} stroke="#fff" strokeWidth={0.2}
                  onMouseEnter={() => setHover({ name: names[geo.id] || geo.properties.name, value: v })}
                  onMouseLeave={() => setHover(null)}
                  style={{ default: { outline: "none" }, hover: { outline: "none", fill: GREEN }, pressed: { outline: "none" } }} />
              );
            })}
        </Geographies>
      </ComposableMap>
      <div className="absolute left-2 top-2 rounded border bg-background/90 px-2 py-1 text-sm shadow-sm">
        {hover ? <><span className="font-medium">{hover.name}</span>: {f(hover.value)}</> : <span className="text-muted-foreground">Hover a county</span>}
      </div>
    </div>
  );
}

function Breakdown({ title, dataset, agencies, years, groups, kpis }: {
  title: string; dataset: string; agencies: Agency[]; years: string[]; groups: Group[];
  kpis?: Record<string, { obl: number; txn: number }>; // grand totals per period (map-coverage denominator)
}) {
  const [groupIdx, setGroupIdx] = useState(0);          // which "group by" option
  const g = groups[groupIdx];
  const aDimKey = g.dimKey;
  const geo = g.geo;                                     // "state" | "county" | undefined
  const range = !!g.range;
  const allYears = !!g.allYears;
  const [agency, setAgency] = useState(""); // agency slug; "" = all agencies
  const [agencyDim, setAgencyDim] = useState<Dim | null>(null);
  const [agencyKpis, setAgencyKpis] = useState<Record<string, { obl: number; txn: number }> | null>(null);
  const [lazyDim, setLazyDim] = useState<Dim | null>(null);            // all-agencies dim for lazy groups
  const [lazyMap, setLazyMap] = useState<Record<string, string> | undefined>(undefined);
  const [loading, setLoading] = useState(false);
  const [period, setPeriod] = useState("all");           // single-year / all (top-N dims)
  const [from, setFrom] = useState(years[0]);            // year-range (bounded dims)
  const [to, setTo] = useState(years[years.length - 1]);
  const [metric, setMetric] = useState<Metric>("obl");
  const [view, setView] = useState<"chart" | "map" | "table">(geo ? "map" : "chart");
  const period_ = allYears ? "all" : period;             // all-years-only dims ignore the year picker

  useEffect(() => {
    if (!agency) { setAgencyDim(null); setAgencyKpis(null); return; }
    let on = true; setLoading(true);
    getAgencyData(dataset, agency).then((d) => {
      if (on) { setAgencyDim(d?.dims?.[aDimKey] ?? null); setAgencyKpis(d?.kpis ?? null); setLoading(false); }
    });
    return () => { on = false; };
  }, [agency, dataset, aDimKey]);

  // lazy groups (e.g. County) load their all-agencies dim + label crosswalk from a side file
  useEffect(() => {
    if (!g.lazyFile) { setLazyDim(null); setLazyMap(undefined); return; }
    let on = true; setLoading(true);
    getLazyDim(g.lazyFile).then((j) => {
      if (!on) return;
      setLazyDim(j ? { label: j.label, categorical: j.categorical, periods: j.periods } : null);
      setLazyMap(j?.county_names);
      setLoading(false);
    });
    return () => { on = false; };
  }, [g.lazyFile]);

  const allDim = g.lazyFile ? lazyDim : g.allDim;
  const labelMap = g.lazyFile ? lazyMap : g.labelMap;
  const agencyName = agencies.find((a) => a.slug === agency)?.name || "";
  const dim = agency ? agencyDim : allDim;
  const label = dim?.label ?? allDim?.label ?? g.label;
  const disp = (v: string) => (labelMap && labelMap[v]) || v;
  // bounded/categorical dims sum EXACTLY across a year range (complete per-year values);
  // top-N dims use a single year or all-years (an exact multi-year range isn't possible).
  const full = useMemo(() => {
    if (!range) return dim?.periods[period_] || [];
    const acc: Record<string, { obl: number; txn: number }> = {};
    for (const y of years) {
      if (y < from || y > to) continue;
      for (const it of dim?.periods[y] || []) { (acc[it.label] ||= { obl: 0, txn: 0 }); acc[it.label].obl += it.obl; acc[it.label].txn += it.txn; }
    }
    return Object.entries(acc).map(([lbl, v]) => ({ label: lbl, obl: v.obl, txn: v.txn }));
  }, [dim, range, period_, from, to, years]);
  // Map coverage: share of the current selection's $ (or awards) NOT represented by a shape on
  // the map — i.e. records with no mappable location (+ for an agency, the below-top-15 tail).
  // Denominator is the grand total for this scope (all rows, no geo filter); numerator the mapped
  // dim sum. Recomputes as the year range / agency / measure change, so the footnote stays honest.
  const coverageKpis = agency ? agencyKpis : kpis;
  const missing = useMemo(() => {
    if (!geo || !coverageKpis) return null;
    let total = 0;
    if (range) { for (const y of years) if (y >= from && y <= to) total += coverageKpis[y]?.[metric] ?? 0; }
    else total = coverageKpis[period_]?.[metric] ?? 0;
    if (!total) return null;
    const mapped = full.reduce((s, i) => s + (metric === "obl" ? i.obl : i.txn), 0);
    return Math.max(0, Math.min(1, (total - mapped) / total));
  }, [geo, coverageKpis, range, from, to, period_, years, full, metric]);
  const truncated = full.length > TOP_N && view !== "map";
  // map lookup: county is keyed on raw FIPS (matches the topojson id); state on the display
  // name (matches the topojson properties.name).
  const mapValues = useMemo(() => {
    const m: Record<string, number> = {};
    for (const i of full) m[geo === "county" ? i.label : disp(i.label)] = metric === "obl" ? i.obl : i.txn;
    return m;
  }, [full, metric, geo, labelMap]); // eslint-disable-line react-hooks/exhaustive-deps
  const items = useMemo(() => {
    const r = full.slice();
    r.sort((a, b) => (metric === "obl" ? b.obl - a.obl : b.txn - a.txn));
    return r.slice(0, TOP_N).map((i) => ({ label: disp(i.label), value: metric === "obl" ? i.obl : i.txn }));
  }, [full, metric, labelMap]); // eslint-disable-line react-hooks/exhaustive-deps
  const f = fmt(metric);
  const periodText = (range
    ? (from === years[0] && to === years[years.length - 1] ? `All years · FY${from}–${to}` : `FY${from}–${to}`)
    : (period_ === "all" ? `All years · FY${years[0]}–${years[years.length - 1]}` : `FY ${period_}`))
    + (agencyName ? ` · ${agencyName}` : "");
  return (
    <Card>
      <CardHeader className="space-y-3">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <CardTitle className="text-base">
              {title}
              {truncated && <span className="ml-2 align-middle text-xs font-normal text-muted-foreground">top {TOP_N} by {metric === "obl" ? "$" : "awards"}</span>}
            </CardTitle>
            <div className="text-xs text-muted-foreground">{periodText}</div>
          </div>
          <Button size="sm" variant="outline" onClick={() => downloadCSV(
            [[label, metric], ...items.map((r) => [r.label, r.value])], `${title.replace(/\W+/g, "_")}.csv`)}>Export</Button>
        </div>
        {/* OPM-style labeled control row */}
        <div className="flex flex-wrap items-end gap-x-4 gap-y-3">
          {groups && groups.length > 1 && (
            <div>
              <div className="mb-1 text-sm font-medium">Group by</div>
              {/* switching group re-scopes the view: geo dims open on the map, others on bars */}
              <Toggle value={String(groupIdx)} onChange={(v) => { const i = Number(v); setGroupIdx(i); setView(groups[i].geo ? "map" : "chart"); }}
                opts={groups.map((g, i) => ({ v: String(i), label: g.label }))} />
            </div>
          )}
          <Typeahead label="Agency" value={agencyName} options={agencies.map((a) => a.name)}
            onChange={(name) => setAgency(name ? (agencies.find((a) => a.name === name)?.slug || "") : "")} allLabel="All agencies" />
          {!allYears && (
          <div>
            <div className="mb-1 text-sm font-medium">{range ? "Fiscal year range" : "Fiscal year"}</div>
            {range ? (
              <div className="flex items-center gap-1">
                <Select value={from} onValueChange={(v) => setFrom(v ?? from)}>
                  <SelectTrigger className="h-9 w-24"><SelectValue /></SelectTrigger>
                  <SelectContent>{years.map((y) => <SelectItem key={y} value={y}>{y}</SelectItem>)}</SelectContent>
                </Select>
                <span className="text-muted-foreground">–</span>
                <Select value={to} onValueChange={(v) => setTo(v ?? to)}>
                  <SelectTrigger className="h-9 w-24"><SelectValue /></SelectTrigger>
                  <SelectContent>{years.map((y) => <SelectItem key={y} value={y}>{y}</SelectItem>)}</SelectContent>
                </Select>
              </div>
            ) : (
              <Select value={period} onValueChange={(v) => setPeriod(v ?? "all")}
                items={{ all: "All years", ...Object.fromEntries(years.map((y) => [y, `FY ${y}`])) }}>
                <SelectTrigger className="h-9 w-40"><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="all">All years</SelectItem>
                  {years.slice().reverse().map((y) => <SelectItem key={y} value={y}>{`FY ${y}`}</SelectItem>)}
                </SelectContent>
              </Select>
            )}
          </div>
          )}
          <div>
            <div className="mb-1 text-sm font-medium">Measure</div>
            <Toggle value={metric} onChange={setMetric} opts={[{ v: "obl", label: "Obligations" }, { v: "txn", label: "Transactions" }]} />
          </div>
          <div>
            <div className="mb-1 text-sm font-medium">View</div>
            <Toggle value={view} onChange={setView} opts={geo
              ? [{ v: "chart" as const, label: "Bars" }, { v: "map" as const, label: "Map" }, { v: "table" as const, label: "Table" }]
              : [{ v: "chart" as const, label: "Graph" }, { v: "table" as const, label: "Table" }]} />
          </div>
        </div>
      </CardHeader>
      <CardContent>
        {loading ? <div className="flex h-72 items-center justify-center text-sm text-muted-foreground">loading {agencyName}…</div>
          : items.length === 0 ? <div className="flex h-72 items-center justify-center text-sm text-muted-foreground">no data{agencyName ? ` for ${agencyName}` : ""}</div>
          : view === "map" ? (
            geo === "county"
              ? <CountyMap valueByFips={mapValues} names={labelMap || {}} metric={metric} />
              : <StateMap valueByName={mapValues} metric={metric} />
          ) : view === "table" ? (
            <div className="max-h-[420px] overflow-auto rounded border">
              <Table>
                <TableHeader className="sticky top-0 bg-muted"><TableRow><TableHead>{label}</TableHead><TableHead className="text-right">{metricLabel(metric)}</TableHead></TableRow></TableHeader>
                <TableBody>{items.map((r) => <TableRow key={r.label}><TableCell className="whitespace-nowrap">{r.label}</TableCell><TableCell className="text-right tabular-nums">{f(r.value)}</TableCell></TableRow>)}</TableBody>
              </Table>
            </div>
          ) : (
            <ResponsiveContainer width="100%" height={Math.max(300, items.length * 30)}>
              <BarChart data={items} layout="vertical" margin={{ left: 8, right: 80, top: 4, bottom: 4 }}>
                <CartesianGrid horizontal={false} stroke="#eee" />
                <XAxis type="number" tickFormatter={(v) => f(v as number)} fontSize={11} stroke="#888" />
                <YAxis type="category" dataKey="label" width={220} fontSize={11} stroke="#555" interval={0}
                  tickFormatter={(v: string) => (v.length > 32 ? v.slice(0, 31) + "…" : v)} />
                <Tooltip formatter={(v) => f(v as number)} labelFormatter={(l) => String(l)} cursor={{ fill: "rgba(45,106,79,0.06)" }} />
                <Bar dataKey="value" fill={GREEN} radius={[0, 2, 2, 0]}>
                  <LabelList dataKey="value" position="right" formatter={(v) => f(Number(v))} fontSize={10} fill="#555" />
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          )}
        {view === "map" && missing != null && (
          <p className="mt-2 text-xs text-muted-foreground">
            {missing < 0.001 ? "Under 0.1%" : `${(missing * 100).toFixed(missing < 0.1 ? 1 : 0)}%`}{" "}
            of {metric === "obl" ? "obligations" : "awards"} in this selection {geo === "county"
              ? "have no mappable recipient county"
              : "have no recipient state"} and aren’t shown on the map.
          </p>
        )}
        {g.note && <p className="mt-2 text-xs text-muted-foreground">{g.note}</p>}
      </CardContent>
    </Card>
  );
}

// OPM-style "story" block: a question headline → a big data-driven hero number (auto-updates
// from the precomputed data) → a short evergreen explainer (no specific figures, so it never
// goes stale) → the interactive tool.
function Section({ q, intro, stat, children }: {
  q: string; intro?: string; stat?: { value: string; label: string }; children?: React.ReactNode;
}) {
  return (
    <section className="space-y-4 border-t pt-10">
      <h2 className="flex items-start gap-3 text-2xl font-bold tracking-tight">
        <span className="mt-2 inline-block h-3 w-3 shrink-0 rounded-full bg-primary/40" />
        {q}
      </h2>
      {stat && (
        <div className="border-l-4 border-primary pl-5">
          <div className="text-4xl font-bold tracking-tight text-primary tabular-nums sm:text-5xl">{stat.value}</div>
          <div className="mt-1 text-base text-muted-foreground">{stat.label}</div>
          <div className="mt-2 text-xs font-medium text-muted-foreground">
            Source: <a className="underline hover:text-foreground" href="https://www.usaspending.gov/download_center/award_data_archive" target="_blank" rel="noreferrer">USAspending Award Data Archive</a>
          </div>
        </div>
      )}
      {intro && <p className="max-w-3xl text-muted-foreground">{intro}</p>}
      {children && <div className="space-y-4 pt-1">{children}</div>}
    </section>
  );
}

export function Explorer({ dataset }: { dataset: string }) {
  const [data, setData] = useState<Data | null>(null);
  const [agencies, setAgencies] = useState<Agency[]>([]);

  useEffect(() => {
    setData(null);
    fetch(`/precomputed/${dataset}.json`).then((r) => r.json()).then((d: Data) => {
      setData(d); setAgencies(d.agencies || []);
    }).catch(() => setData(null));
  }, [dataset]);

  const kpi = data?.kpis["all"];
  const isC = dataset === "contracts";
  const noun = isC ? "contract" : "assistance";
  const dim = (k: string) => data?.dims[k];
  const lazyDims = data?.lazy_dims || [];
  const group = (k: string, label: string, opts: Partial<Group> = {}): Group[] =>
    (dim(k) ? [{ dimKey: k, allDim: dim(k)!, label, ...opts }] : []);
  // group-by options per chart (only the dims actually present in the loaded data)
  const recipientGroups = [...group("recipient", "Recipient"), ...group("recipient_parent", "Parent company")];
  const buyGroups = [
    ...group("naics", "Industry (NAICS)"), ...group("psc", "Product / service (PSC)"),
    ...group("cfda", "Program (CFDA)"), ...group("assistance_type", "Assistance type"),
  ];
  // Where: State (choropleth + year range) / County (choropleth, FIPS-keyed, lazy-loaded) / ZIP (bars).
  // County rides in its own {dataset}.county.json (lazy) so the main page stays light; it carries
  // full per-year periods, so it supports the same year range as State.
  // Assistance county codes are corrupted in older archive vintages (scrambled FIPS/state/name,
  // unrecoverable), so those records are dropped from the county view — disclosed in the note.
  const countyNote = isC ? undefined
    : "County detail excludes ~3% of assistance dollars — older records (mostly FY2007–2017) with corrupted county codes in the source archive that can't be reliably mapped.";
  const whereGroups: Group[] = [
    ...group("state", "State", { geo: "state", range: true, labelMap: STATE_NAMES }),
    ...(lazyDims.includes("county")
      ? [{ dimKey: "county", label: "County", geo: "county" as const, range: true, lazyFile: `${dataset}.county`, note: countyNote }]
      : []),
    ...group("zip", "ZIP code"),
  ];
  const awardGroups = [
    ...group("competition", "Competition", { range: true }), ...group("set_aside", "Set-aside", { range: true }),
    ...group("business_size", "Business size", { range: true }),
  ];

  return (
    <div className="space-y-10">
      <div className="max-w-3xl">
        <h1 className="text-2xl font-semibold tracking-tight">
          Federal {isC ? "Contract" : "Assistance"} Spending
        </h1>
        <p className="mt-1 text-muted-foreground">
          Twenty years of federal {noun} awards (FY2007–2026), from the public USAspending Award Data Archive.
          Each chart below has its own filters (agency, year, measure). Need something else?{" "}
          <Link href="/table-builder" className="underline hover:text-foreground">Build your own query</Link>.
        </p>
      </div>

      {!data || !kpi ? (
        <div className="h-96 animate-pulse rounded-xl bg-muted/50" />
      ) : (
        <>
          <Section
            q={`How much does the U.S. government spend on ${isC ? "contracts" : "assistance"}?`}
            stat={{
              value: fmtUSD(kpi.obl),
              label: `in federal ${noun} obligations over FY2007–2026 — across ${fmtNum(kpi.txn)} awards, averaging ${kpi.txn ? fmtUSD(kpi.obl / kpi.txn) : "—"} each`,
            }}
            intro={isC
              ? "When the federal government buys goods and services — everything from fighter jets to office supplies and IT — it does so through contracts. Most federal prime contract awards are reported to USAspending.gov, though some classified and intelligence-community spending is excluded or withheld. These views summarize twenty years of it."
              : "Beyond buying goods and services, the government distributes money through grants, loans, direct payments, and other financial assistance — to states, organizations, and individuals. These views summarize twenty years of it."}
          />

          <Section
            q={`How has ${noun} spending changed over time?`}
            intro="Spending rises and falls with budgets, emergencies, and policy. Track total obligations by fiscal year, and narrow to a single agency or sub-agency to see how its spending has shifted."
          >
            <SpendingOverTime data={data} />
          </Section>

          {dim("recipient") && (
            <Section
              q="Who receives the money?"
              intro={`A relatively small number of large organizations account for much of federal ${noun} spending. Group by "Recipient" for the specific entity on each award, or "Parent company" to roll subsidiaries and name variants up to the corporate family (via SAM.gov parent UEI) — e.g. Lockheed's units combined.`}
            >
              <Breakdown title="Largest recipients" dataset={dataset} agencies={agencies} years={data.years} groups={recipientGroups} />
            </Section>
          )}

          <Section
            q={isC ? "What does it buy, and where?" : "What is it for, and where does it go?"}
            intro={isC
              ? "Contracts are categorized by industry (NAICS) and by the product or service bought (PSC), and tied to where the recipient is located."
              : "Assistance is categorized by program (CFDA) and type, and tied to where recipients are located."}
          >
            {buyGroups.length > 0 && <Breakdown title="What it buys" dataset={dataset} agencies={agencies} years={data.years} groups={buyGroups} />}
            {whereGroups.length > 0 && <Breakdown title="Where it goes" dataset={dataset} agencies={agencies} years={data.years} groups={whereGroups} kpis={data.kpis} />}
          </Section>

          {awardGroups.length > 0 && (
            <Section
              q="How are awards made?"
              intro="Contracts can be competed openly or awarded without competition, and many are set aside for small or disadvantaged businesses."
            >
              <Breakdown title="How awards are made" dataset={dataset} agencies={agencies} years={data.years} groups={awardGroups} />
            </Section>
          )}

          <p className="border-t pt-6 text-sm text-muted-foreground">
            These are curated views. For arbitrary breakdowns, filters, and all fields, the{" "}
            <Link href="/table-builder" className="underline hover:text-foreground">Table Builder</Link>{" "}
            generates ready-to-run code (Python / Colab) against the full published dataset.
          </p>
        </>
      )}
    </div>
  );
}

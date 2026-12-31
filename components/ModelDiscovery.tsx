// Browse authenticated catalogs and submit one explicit batch per tier.
// Never treat stale results as selectable or silently change a user's selection.
"use client";

import { useState } from "react";
import Link from "next/link";
import { RefreshCw, Search } from "lucide-react";
import { toast } from "sonner";
import { api, useApi } from "@/lib/api";
import type { DiscoveryResponse, Tier } from "@/lib/types";
import { providerLabel } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

const field = "h-10 rounded-md border border-hairline/30 bg-surface-dark-soft px-3 text-sm focus-visible:ring-2 focus-visible:ring-primary";

interface Props {
  path: string;
  saved: Set<string>;
  onChange: (added: boolean) => Promise<void>;
}

export function ModelDiscovery({ path, saved, onChange }: Props) {
  const { data, error, mutate, isValidating } = useApi<DiscoveryResponse>(path + "/discover");
  const [query, setQuery] = useState("");
  const [provider, setProvider] = useState("");
  const [price, setPrice] = useState("default");
  const [tier, setTier] = useState<Tier>("medium");
  const [checked, setChecked] = useState(new Set<string>());
  const [busy, setBusy] = useState(false);
  const groups = Object.entries(data?.providers ?? {});
  const selected = groups.flatMap(([slug, catalog]) =>
    catalog.status === "fresh" ? catalog.models.filter(m =>
      checked.has(slug + "/" + m.model) && !saved.has(slug + "/" + m.model)) : []
  );
  const invalid = checked.size !== selected.length;
  const search = query.trim().toLowerCase();
  const filtered = groups.filter(([slug]) => !provider || slug === provider).map(([slug, catalog]) => ({
    slug, catalog, rows: catalog.models.filter(m =>
      (price === "all" || (price === "default" ? m.pricing !== "paid" : price === m.pricing)) &&
      (m.name + " " + m.model + " " + providerLabel(slug)).toLowerCase().includes(search))
  }));

  async function refresh() {
    setBusy(true);
    try {
      await mutate(api.post<DiscoveryResponse>(path + "/refresh"), { revalidate: false });
      await onChange(false);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not refresh models");
    } finally {
      setBusy(false);
    }
  }

  async function add() {
    setBusy(true);
    try {
      await api.post(path + "/tier", {
        tier, models: selected.map(({ provider, model }) => ({ provider, model }))
      });
      setChecked(new Set());
      toast.success(`Added ${selected.length} to the ${tier} tier`);
      await onChange(true);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Could not add models");
    } finally {
      setBusy(false);
    }
  }

  if (!data && !error) return <p role="status">Checking connected providers…</p>;
  if (!error && !groups.length) return (
    <div className="rounded-xl border border-hairline/20 p-8 text-center">
      <h2 className="font-display text-2xl">Connect your first provider</h2>
      <p className="my-3 text-sm text-muted-soft">Add an API key to browse its models and choose your own tiers.</p>
      <Button asChild><Link href="/providers">Connect a provider</Link></Button>
    </div>
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap gap-3">
        <label className="relative min-w-48 flex-1">
          <Search aria-hidden className="absolute left-3 top-3 size-4 text-muted-soft" />
          <Input type="search" aria-label="Search models" placeholder="Search names or model IDs…" className="pl-9"
            value={query} onChange={e => setQuery(e.target.value)} />
        </label>
        <select className={field} aria-label="Provider" value={provider} onChange={e => setProvider(e.target.value)}>
          <option value="">All providers</option>
          {groups.map(([slug]) => <option key={slug} value={slug}>{providerLabel(slug)}</option>)}
        </select>
        <select className={field} aria-label="Pricing" value={price} onChange={e => setPrice(e.target.value)}>
          <option value="default">Free + unknown</option>
          <option value="free">Free only</option>
          <option value="paid">Paid only</option>
          <option value="unknown">Unknown pricing</option>
          <option value="all">All prices</option>
        </select>
        <Button variant="outline" onClick={refresh} disabled={busy || isValidating} className="gap-2">
          <RefreshCw aria-hidden className={isValidating ? "motion-safe:animate-spin" : ""} /> Refresh
        </Button>
      </div>
      {error && <p role="alert">Unable to load the catalog. Refresh to try again.</p>}
      {!filtered.some(g => g.rows.length || g.catalog.errors.length) && !error &&
        <p role="status">No matching models. Try another provider, search term or price filter.</p>}
      {filtered.map(({ slug, catalog, rows }) => (
        <details key={slug} open className="overflow-hidden rounded-xl border border-hairline/20 bg-surface-dark-soft">
          <summary className="cursor-pointer px-4 py-3 font-medium focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-primary">
            {providerLabel(slug)} <span className="ml-2 text-sm text-muted-soft">{rows.length} shown</span>
          </summary>
          {catalog.status !== "fresh" && <p role="status" className="px-4 pb-3 text-sm text-warning">
            {catalog.status === "partial" ? "Incomplete catalog." : catalog.status === "stale" ? "Showing saved results." : "Catalog unavailable."}
            {" "}{Array.from(new Set(catalog.errors)).join(" ")} Refresh before selecting.
          </p>}
          <div className="max-h-[52vh] overflow-auto overscroll-contain">
            {rows.map(m => {
              const id = slug + "/" + m.model;
              const added = saved.has(id);
              return (
                <label key={id} className="flex cursor-pointer items-center gap-3 border-t border-hairline/10 px-4 py-3 hover:bg-surface-dark-elevated focus-within:ring-2 focus-within:ring-inset focus-within:ring-primary">
                  <input type="checkbox" className="size-4 shrink-0 accent-primary" checked={added || checked.has(id)}
                    disabled={busy || added || catalog.status !== "fresh" || !!error}
                    onChange={e => {
                      const next = new Set(checked);
                      if (e.target.checked) next.add(id);
                      else next.delete(id);
                      setChecked(next);
                    }} />
                  <span className="min-w-0 flex-1 [overflow-wrap:anywhere]">
                    <span className="block text-sm">{m.name}</span>
                    {m.name !== m.model && <span className="block font-mono text-xs text-muted-soft">{m.model}</span>}
                    {!m.chat_verified && <span className="block text-xs text-muted-soft">Chat support unverified</span>}
                  </span>
                  {added && <span className="text-xs text-muted-soft">Added</span>}
                  <span className={`text-xs capitalize ${m.pricing === "free" ? "text-success" : m.pricing === "paid" ? "text-warning" : "text-muted-soft"}`}>{m.pricing}</span>
                </label>
              );
            })}
          </div>
        </details>
      ))}
      <div className="sticky bottom-2 z-10 flex flex-wrap items-center gap-3 rounded-xl border border-hairline/30 bg-surface-dark-elevated p-3 shadow-xl">
        <span role="status" className="mr-auto text-sm">{checked.size} selected</span>
        {checked.size > 0 && <Button variant="ghost" size="sm" disabled={busy} onClick={() => setChecked(new Set())}>Clear</Button>}
        <select className={field} aria-label="Destination tier" value={tier} disabled={busy} onChange={e => setTier(e.target.value as Tier)}>
          {["high","medium","low"].map(t => <option key={t} value={t}>{t[0].toUpperCase() + t.slice(1)} tier</option>)}
        </select>
        <Button disabled={busy || !!error || invalid || !selected.length} onClick={add}>Add models</Button>
        {invalid && <p className="w-full text-xs text-warning">Availability changed. Clear your selection and choose again.</p>}
        {selected.some(m => m.pricing !== "free") && <p className="w-full text-xs text-warning">Your selection includes paid or unpriced models. Usage may incur charges.</p>}
      </div>
    </div>
  );
}

// Manage personal model tiers and display the automatic fallback.
// Never add an unselected provider model or reorder the fallback.
"use client";

import { useState } from "react";
import Link from "next/link";
import * as Menu from "@radix-ui/react-dropdown-menu";
import { ArrowDown, ArrowUp, ChevronRight, Ellipsis, Plus, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { useAuth } from "@/lib/auth";
import { useApi, api } from "@/lib/api";
import type { ListModelsResponse, ListProviderKeysResponse, Preferences, Tier, UserModel } from "@/lib/types";
import { providerLabel } from "@/lib/utils";
import { PageHeader } from "@/components/PageHeader";
import { ModelDiscovery } from "@/components/ModelDiscovery";
import { ConfirmDialog } from "@/components/ConfirmDialog";
import { Button } from "@/components/ui/button";
import { Switch } from "@/components/ui/switch";

const tiers: Tier[] = ["high", "medium", "low"];
const panel = "z-50 min-w-40 rounded-lg border border-hairline/20 bg-surface-dark-elevated p-1 text-sm text-on-dark shadow-xl";
const item = "flex cursor-pointer items-center gap-2 rounded px-3 py-2 capitalize outline-none data-[highlighted]:bg-white/10";

export default function ModelsPage() {
  const { userId, ready } = useAuth();
  if (!ready || !userId) return <p role="status">Loading your account…</p>;
  return <PersonalModels key={userId} userId={userId} />;
}

function PersonalModels({ userId }: { userId: string }) {
  const base = "/users/" + userId;
  const path = base + "/models";
  const { data, error, mutate } = useApi<ListModelsResponse>(path);
  const keys = useApi<ListProviderKeysResponse>(base + "/keys");
  const preferences = useApi<Preferences>(base + "/preferences");
  const [discover, setDiscover] = useState(false);
  const [busy, setBusy] = useState(false);
  const [remove, setRemove] = useState<UserModel | null>(null);
  const [moving, setMoving] = useState<string | null>(null);
  const pref = preferences.data;
  const fallback = keys.data?.providers.includes("openrouter") && pref &&
    !pref.excluded_providers.includes("openrouter") &&
    !pref.excluded_models.some(name => ["openrouter/free", "openrouter/openrouter/free"].includes(name));

  async function edit(row: UserModel, change: Partial<Pick<UserModel, "enabled" | "tier" | "priority">> | null) {
    setBusy(true);
    try {
      if (change) await api.put(path + "/" + row.id, change);
      else await api.del(path + "/" + row.id);
      await mutate();
      if (change?.tier) toast.success("Moved to " + change.tier + " tier");
      if (!change) toast.success("Model removed");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Unable to update model");
    } finally {
      setBusy(false);
    }
  }

  if (error) return <div role="alert">Could not load your models. <Button variant="outline" onClick={() => mutate()}>Try again</Button></div>;
  if (!data) return <p role="status">Loading models…</p>;
  const saved = new Set(tiers.flatMap(tier => data.models[tier].map(m => m.model_entry)));

  return (
    <div className="space-y-6">
      <PageHeader title="Models" description="Choose which models handle each effort level and the order Onekey tries them."
        actions={<Button variant="outline" asChild><Link href="/providers">Manage providers</Link></Button>} />
      <div className="flex gap-6 border-b border-hairline/20 text-sm">
        {["My Models", "Discover Models"].map((label, i) => (
          <button key={label} aria-pressed={discover === !!i} onClick={() => {
            if (i === 0 && discover) mutate();
            setDiscover(!!i);
          }}
            className="border-b-2 border-transparent pb-3 text-muted-soft hover:text-on-dark focus-visible:ring-2 focus-visible:ring-primary aria-pressed:border-primary aria-pressed:text-on-dark">
            {label}{i === 0 && <span className="ml-2 text-xs tabular-nums">{saved.size}</span>}
          </button>
        ))}
      </div>

      {discover ? (
        <ModelDiscovery path={path} saved={saved} onChange={async added => {
          await mutate();
          if (added) setDiscover(false);
        }} />
      ) : (
        <>
          {!saved.size && (
            <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-hairline/20 bg-surface-dark-soft p-6">
              <div>
                <h2 className="font-display text-2xl">Choose your first models</h2>
                <p className="mt-1 text-sm text-muted-soft">Browse connected providers and add models to an effort tier.</p>
              </div>
              <Button className="gap-2" onClick={() => setDiscover(true)}><Plus aria-hidden /> Browse models</Button>
            </div>
          )}
          {tiers.map((tier, index) => (
            <section key={tier} className="rounded-xl border border-hairline/20 bg-surface-dark-soft">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-5 py-4">
                <h2 className="font-display text-xl capitalize">{tier} tier</h2>
                <span className="text-xs text-muted-soft">{["Also tries medium and low", "Also tries low", "Low effort only"][index]}</span>
                <span className="ml-auto font-mono text-xs text-muted-soft">{data.models[tier].length} selected</span>
              </div>
              {data.models[tier].map((row, position, rows) => {
                const excluded = pref?.excluded_models.includes(row.model_entry) || pref?.excluded_providers.includes(row.provider);
                const status = !row.provider_connected ? "Disconnected" : row.available === false ? "Unavailable" : excluded ? "Excluded" : !row.enabled ? "Disabled" : null;
                return (
                  <div key={row.id} className="flex flex-wrap items-center gap-3 border-t border-hairline/10 px-5 py-3">
                    <span className="w-5 font-mono text-xs text-muted-soft">{position + 1}</span>
                    <div className="min-w-0 flex-1 basis-44">
                      <p className="font-mono text-sm [overflow-wrap:anywhere]">{row.model}</p>
                      <span className="text-xs text-muted-soft">{providerLabel(row.provider)}</span>
                      {status && <span className="ml-3 text-xs text-warning">{status}</span>}
                    </div>
                    <div className="ml-auto flex items-center gap-1">
                      <Button size="icon" variant="ghost" aria-label={"Move up " + row.model} disabled={busy || !position}
                        onClick={() => edit(row, { priority: position })}><ArrowUp /></Button>
                      <Button size="icon" variant="ghost" aria-label={"Move down " + row.model} disabled={busy || position === rows.length - 1}
                        onClick={() => edit(row, { priority: position + 2 })}><ArrowDown /></Button>
                      <Switch className="mx-2 data-[state=unchecked]:border-hairline/40" checked={row.enabled} disabled={busy}
                        aria-label={"Enable " + row.model} onCheckedChange={enabled => edit(row, { enabled })} />
                      <Menu.Root onOpenChange={open => { if (!open) setMoving(null); }}>
                        <Menu.Trigger asChild><Button variant="ghost" size="icon" disabled={busy} aria-label={"Actions for " + row.model}><Ellipsis /></Button></Menu.Trigger>
                        <Menu.Portal>
                          <Menu.Content align="end" sideOffset={4} className={panel}>
                            {moving === row.id ? (
                              <>
                                <Menu.Label className="px-3 py-1 text-xs text-muted-soft">Move to tier</Menu.Label>
                                {tiers.filter(t => t !== tier).map((t, i) => (
                                  <Menu.Item key={t} className={item} ref={node => { if (i === 0) node?.focus(); }}
                                    onSelect={() => edit(row, { tier: t })}>{t}</Menu.Item>
                                ))}
                              </>
                            ) : (
                              <>
                                <Menu.Item className={item + " normal-case"} onSelect={event => {
                                  event.preventDefault();
                                  setMoving(row.id);
                                }}>Move to different tier <ChevronRight size={15} /></Menu.Item>
                                <Menu.Item className={item + " text-error"} onSelect={() => setRemove(row)}><Trash2 size={15} /> Remove</Menu.Item>
                              </>
                            )}
                          </Menu.Content>
                        </Menu.Portal>
                      </Menu.Root>
                    </div>
                  </div>
                );
              })}
            </section>
          ))}
          {(keys.error || preferences.error) ? <p role="alert">Could not verify fallback eligibility.</p> : fallback && (
            <aside className="border-l-2 border-primary px-4">
              <h2 className="text-sm font-medium">Automatic fallback · <code>openrouter/free</code></h2>
              <p className="mt-1 text-sm text-muted-soft">Used last when no selected model is eligible or all attempts fail.</p>
            </aside>
          )}
        </>
      )}
      <ConfirmDialog open={!!remove} onOpenChange={open => { if (!open) setRemove(null); }}
        title="Remove model?" description={`Remove ${remove?.model} from your ${remove?.tier} tier? You can add it again through discovery.`}
        destructive confirmLabel="Remove" onConfirm={async () => { if (remove) await edit(remove, null); }} />
    </div>
  );
}

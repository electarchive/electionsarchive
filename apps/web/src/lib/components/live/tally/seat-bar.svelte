<script lang="ts">
  import type { BoardParty } from "#lib/live/tally.js";
  import { count } from "#lib/format.js";
  import { m } from "#lib/paraglide/messages.js";
  import { cn } from "#lib/utils.js";

  const {
    parties,
    total,
    year,
    hasMajority,
  }: {
    parties: Array<BoardParty>;
    total: number;
    year: string | null;
    hasMajority: boolean;
  } = $props();

  const majority = $derived(Math.floor(total / 2) + 1);
  const seated = $derived(parties.filter((party) => party.seats > 0));
  const allocated = $derived.by(() => {
    let sum = 0;
    for (const party of seated) {
      sum += party.seats;
    }
    return sum;
  });
  const before = $derived(
    parties
      .filter((party) => (party.previousSeats ?? 0) > 0)
      .toSorted(
        (a, b) =>
          (b.previousSeats ?? 0) - (a.previousSeats ?? 0) ||
          a.key.localeCompare(b.key),
      ),
  );
  const tick = $derived((majority / total) * 100);
  const leaders = $derived(seated.slice(0, 4));
  const rest = $derived(seated.slice(4));

  function change(party: BoardParty) {
    if (party.previousSeats == null) {
      return null;
    }
    const delta = party.seats - party.previousSeats;
    return delta === 0
      ? "="
      : `${delta > 0 ? "+" : "−"}${count(Math.abs(delta))}`;
  }
</script>

<figure class="grid gap-4">
  <ul class="flex flex-wrap items-end gap-x-8 gap-y-3">
    {#each leaders as party (party.key)}
      {const delta = $derived(change(party))}
      <li class="grid gap-0.5">
        <span
          class="font-figures text-[clamp(2.25rem,1.6rem+2.4vw,3.5rem)] leading-[0.9] font-[780] tracking-tight tabular-nums"
          style:color={party.color}>{count(party.seats)}</span
        >
        <span class="flex items-baseline gap-1.5 text-sm">
          <span class="font-semibold whitespace-nowrap">{party.short}</span>
          {#if delta != null}
            <span class="font-figures text-muted-foreground tabular-nums"
              >{delta}</span
            >
          {/if}
        </span>
      </li>
    {/each}
    {#if rest.length > 0}
      <li class="flex-1 basis-80 pbe-1 min-inline-0">
        <ul
          class="flex flex-wrap gap-x-3 gap-y-1 text-[0.8125rem] tabular-nums"
        >
          {#each rest as party (party.key)}
            {const delta = $derived(change(party))}
            <li class="flex items-center gap-1">
              <span
                aria-hidden="true"
                class="rounded-[1px] block-2.5 inline-2.5"
                style:background={party.color ??
                  "var(--color-muted-foreground)"}
              ></span>
              <span class="font-semibold whitespace-nowrap">{party.short}</span>
              <span class="font-figures">{count(party.seats)}</span>
              {#if delta != null && delta !== "="}
                <span class="font-figures text-muted-foreground">{delta}</span>
              {/if}
            </li>
          {/each}
        </ul>
      </li>
    {/if}
  </ul>

  <div
    class={cn("relative grid gap-1", { "pbs-5": hasMajority })}
    aria-hidden="true"
  >
    {#if hasMajority}
      <span
        class="absolute inset-bs-0 -translate-x-1/2 text-xs whitespace-nowrap text-muted-foreground tabular-nums"
        style:inset-inline-start="{tick}%"
        >{m.tally_majority({ seats: count(majority) })}</span
      >
    {/if}
    <div class="flex overflow-hidden rounded-xs bg-muted block-10">
      {#each seated as party (party.key)}
        {const width = $derived((party.seats / total) * 100)}
        <span
          class="ink flex items-center overflow-hidden border-e border-background transition-[inline-size] duration-700 last:border-e-0 motion-reduce:transition-none"
          style:inline-size="{width}%"
          style:--party={party.color ?? "var(--muted-foreground)"}
        >
          {#if width >= 5}
            <span class="truncate ps-1.5 text-xs font-bold">{party.short}</span>
          {/if}
        </span>
      {/each}
    </div>
    {#if year != null && before.length > 0}
      <div class="flex items-center gap-2">
        <div class="flex flex-1 overflow-hidden rounded-xs bg-muted block-1.5">
          {#each before as party (party.key)}
            <span
              class="border-e border-background last:border-e-0"
              style:inline-size="{((party.previousSeats ?? 0) / total) * 100}%"
              style:background={party.color ?? "var(--color-muted-foreground)"}
            ></span>
          {/each}
        </div>
      </div>
    {/if}
    {#if hasMajority}
      <span
        class="absolute inset-bs-4 -inset-be-1 -translate-x-1/2 bg-foreground inline-0.5"
        style:inset-inline-start="{tick}%"
      ></span>
    {/if}
  </div>
  <figcaption
    class="flex flex-wrap justify-between gap-x-6 gap-y-1 text-xs text-muted-foreground"
  >
    <span>
      {m.tally_seats_allocated({
        seats: count(allocated),
        total: count(total),
      })}
    </span>
    {#if year != null && before.length > 0}
      <span>{m.tally_seats_before({ year })}</span>
    {/if}
  </figcaption>
</figure>

<style>
  .ink {
    background: var(--party);
    color: oklch(from var(--party) clamp(0, (0.7 - l) * 1000, 1) 0 0);
  }
</style>

<script lang="ts">
  import { invalidateAll } from "$app/navigation";
  import { page as current } from "$app/state";
  import { onMount } from "svelte";
  import Hemicycle from "#lib/components/live/tally/hemicycle.svelte";
  import ProvinceMap from "#lib/components/live/tally/province-map.svelte";
  import { count, percent } from "#lib/format.js";
  import { m } from "#lib/paraglide/messages.js";
  import { getLocale } from "#lib/paraglide/runtime.js";
  import type { PageProps } from "./$types";

  const { data }: PageProps = $props();

  const board = $derived(data.page);
  const locale = $derived(getLocale());
  const place = $derived(
    new Intl.DisplayNames([locale], { type: "region" }).of(
      board.election.polity.toUpperCase(),
    ) ?? board.election.polity.toUpperCase(),
  );
  const date = $derived(
    new Intl.DateTimeFormat(locale, {
      dateStyle: "long",
      timeZone: "UTC",
    }).format(new Date(`${board.election.date}T12:00:00Z`)),
  );
  const clock = $derived(
    new Intl.DateTimeFormat(locale, {
      timeStyle: "short",
      timeZone: board.election.timeZone,
    }),
  );
  const heading = $derived(m.tally_title({ place }));
  const title = $derived(
    board.chamber.key === board.chambers[0]?.key
      ? heading
      : `${heading} · ${board.chamber.name}`,
  );
  const description = $derived(m.tally_meta_description({ place, date }));
  const canonical = $derived(`${current.url.origin}/live/${board.path}`);
  const updated = $derived(
    board.asOf == null ? null : new Date(board.asOf).toISOString(),
  );
  const image = $derived(
    `${current.url.origin}/og/live/${board.path}.png${updated == null ? "" : `?v=${encodeURIComponent(updated)}`}`,
  );
  const alt = $derived(m.tally_og_alt({ chamber: board.chamber.name, place }));
  const jsonld = $derived(
    JSON.stringify({
      "@context": "https://schema.org",
      "@type": "Dataset",
      name: title,
      description,
      url: canonical,
      isAccessibleForFree: true,
      creator: {
        "@type": "Organization",
        name: m.wordmark(),
        url: current.url.origin,
      },
      temporalCoverage: board.election.date,
      dateModified: updated ?? undefined,
      image,
      distribution: [
        ["application/json", "json"],
        ["text/markdown", "md"],
      ].map(([type, suffix]) => ({
        "@type": "DataDownload",
        encodingFormat: type,
        contentUrl: `${canonical}.${suffix}`,
      })),
    })
      .replaceAll("<", String.raw`\u003c`)
      .replaceAll("&", String.raw`\u0026`),
  );
  const majority = $derived(Math.floor(board.chamber.seats / 2) + 1);
  const progress = $derived(board.progress);
  const seated = $derived(
    board.parties.filter((party) => party.projected > 0 || party.seats > 0),
  );
  const projectedTotal = $derived.by(() => {
    let total = 0;
    for (const party of board.parties) {
      total += party.projected;
    }
    return total;
  });
  const officialTotal = $derived.by(() => {
    let total = 0;
    for (const party of board.parties) {
      total += party.seats;
    }
    return total;
  });
  const hasCount = $derived((progress?.votes ?? 0) > 0);
  const previousYear = $derived(
    progress?.previousElection == null
      ? null
      : `20${progress.previousElection.split("-")[1] ?? ""}`,
  );

  function share(value: number | null) {
    return value == null ? "–" : percent(value / 100, 2);
  }

  function signed(value: number) {
    return value > 0 ? `+${count(value)}` : count(value);
  }

  onMount(() => {
    const timer = setInterval(() => {
      void invalidateAll();
    }, 30_000);
    return () => clearInterval(timer);
  });
</script>

<svelte:head>
  <title>{title} | {m.wordmark()}</title>
  <meta name="description" content={description} />
  <meta
    name="robots"
    content="index, follow, max-image-preview:large, max-snippet:-1"
  />
  <link rel="canonical" href={canonical} />
  <link rel="alternate" type="text/markdown" href="{canonical}.md" />
  <link rel="alternate" type="application/json" href="{canonical}.json" />
  <meta property="og:type" content="website" />
  <meta property="og:site_name" content={m.wordmark()} />
  <meta property="og:locale" content="en_US" />
  <meta property="og:title" content={title} />
  <meta property="og:description" content={description} />
  <meta property="og:url" content={canonical} />
  <meta property="og:image" content={image} />
  <meta property="og:image:secure_url" content={image} />
  <meta property="og:image:type" content="image/png" />
  <meta property="og:image:width" content="2400" />
  <meta property="og:image:height" content="1260" />
  <meta property="og:image:alt" content={alt} />
  {#if updated != null}
    <meta property="og:updated_time" content={updated} />
  {/if}
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:title" content={title} />
  <meta name="twitter:description" content={description} />
  <meta name="twitter:image" content={image} />
  <meta name="twitter:image:alt" content={alt} />
  <svelte:element this={"script"} type="application/ld+json"
    >{jsonld}</svelte:element
  >
</svelte:head>

<main class="pli-4 mx-auto grid gap-8 pbs-6 pbe-16 max-inline-6xl">
  <header class="grid gap-3">
    <p
      class="text-xs font-semibold tracking-wide text-muted-foreground uppercase"
    >
      {m.tally_provisional()} · {date}
    </p>
    <h1 class="heading text-3xl!">{heading}</h1>
    <nav class="flex flex-wrap gap-2 text-sm">
      {#each board.chambers as chamber (chamber.key)}
        <a
          href="/live/{chamber.path}"
          class="pli-3 rounded-full border border-foreground/20 pbs-1 pbe-1"
          aria-current={chamber.key === board.chamber.key ? "page" : undefined}
          class:font-semibold={chamber.key === board.chamber.key}
          class:bg-foreground={chamber.key === board.chamber.key}
          class:text-background={chamber.key === board.chamber.key}
        >
          {chamber.name}
        </a>
      {/each}
    </nav>
    <p class="text-xs text-muted-foreground">
      {#if board.fetchedAt != null}
        {m.tally_updated({ time: clock.format(new Date(board.fetchedAt)) })} ·
      {/if}
      <a href={board.election.url} class="underline" rel="external noopener"
        >{m.tally_source({ publisher: board.election.publisher })}</a
      >
    </p>
  </header>

  {#if !board.isShown}
    <p class="text-lg">{m.tally_paused()}</p>
  {:else if !hasCount || progress == null}
    <p class="text-lg">
      {m.tally_waiting({ time: clock.format(new Date(board.election.closes)) })}
    </p>
  {:else}
    <section class="grid gap-4 sm:grid-cols-3">
      <div class="grid gap-1 border-bs border-foreground/80 pbs-3">
        <span class="text-xs text-muted-foreground">{m.tally_counted()}</span>
        <span class="font-figures text-4xl font-semibold tabular-nums"
          >{share(progress.counted)}</span
        >
        <div class="rounded-full bg-muted block-2">
          <div
            class="rounded-full bg-foreground block-2"
            style:inline-size="{Math.min(100, progress.counted ?? 0)}%"
          ></div>
        </div>
        {#if progress.tables != null && progress.tablesCounted != null}
          <span class="text-xs text-muted-foreground tabular-nums"
            >{m.tally_tables({
              counted: count(progress.tablesCounted),
              total: count(progress.tables),
            })}</span
          >
        {/if}
      </div>
      <div class="grid gap-1 border-bs border-foreground/80 pbs-3">
        <span class="text-xs text-muted-foreground">{m.tally_turnout()}</span>
        <span class="font-figures text-4xl font-semibold tabular-nums"
          >{share(progress.turnout)}</span
        >
        {#if progress.previousTurnout != null && previousYear != null}
          <span class="text-xs text-muted-foreground tabular-nums"
            >{m.tally_turnout_previous({
              share: share(progress.previousTurnout),
              year: previousYear,
            })}</span
          >
        {/if}
      </div>
      <div
        class="grid content-start gap-1 border-bs border-foreground/80 pbs-3 text-sm tabular-nums"
      >
        <span class="flex justify-between"
          ><span class="text-muted-foreground">{m.tally_votes()}</span>{count(
            progress.votes ?? 0,
          )}</span
        >
        <span class="flex justify-between"
          ><span class="text-muted-foreground">{m.tally_blank()}</span>{count(
            progress.blank ?? 0,
          )}</span
        >
        <span class="flex justify-between"
          ><span class="text-muted-foreground">{m.tally_null()}</span>{count(
            progress.null ?? 0,
          )}</span
        >
        <span class="flex justify-between"
          ><span class="text-muted-foreground">{m.tally_abstention()}</span
          >{count(progress.abstention ?? 0)}</span
        >
      </div>
    </section>

    <section class="grid gap-6 md:grid-cols-[3fr_2fr]">
      <div class="grid content-start gap-3">
        <h2 class="heading text-lg!">
          {board.chamber.name}: {m.tally_projected_seats()}
        </h2>
        <Hemicycle
          parties={seated.map((party) => ({
            ...party,
            seats: party.projected,
          }))}
          total={board.chamber.seats}
          label={m.tally_projected_seats()}
        />
        <p class="text-center text-xs text-muted-foreground">
          {m.tally_majority({ seats: count(majority) })}
        </p>
        <p class="text-xs text-pretty text-muted-foreground">
          {m.tally_projected_note()}
        </p>
        {#if board.mismatches.length > 0}
          <p class="border-is-2 pis-3 border-foreground text-sm" role="status">
            {m.tally_mismatch({ count: count(board.mismatches.length) })}
          </p>
        {/if}
      </div>
      {#if board.election.map != null && board.chamber.key === board.chambers[0]?.key}
        <div class="grid content-start gap-3">
          <h2 class="heading text-lg!">{m.tally_map_title()}</h2>
          <ProvinceMap
            map={board.election.map}
            districts={board.districts}
            label={m.tally_map_title()}
          />
        </div>
      {/if}
    </section>

    <section class="grid gap-3 overflow-x-auto">
      <table class="border-collapse text-[0.875rem] tabular-nums inline-full">
        <thead class="text-xs text-muted-foreground">
          <tr class="border-be border-foreground/80">
            <th class="pbe-2 text-start font-normal">{m.tally_party()}</th>
            <th class="pe-4 pbe-2 text-end font-normal">{m.tally_votes()}</th>
            <th class="pe-4 pbe-2 text-end font-normal">{m.tally_share()}</th>
            <th class="pe-4 pbe-2 text-end font-normal"
              >{m.tally_official_seats()}</th
            >
            <th class="pe-4 pbe-2 text-end font-normal"
              >{m.tally_projected()}</th
            >
            {#if previousYear != null}
              <th class="pbe-2 text-end font-normal"
                >{m.tally_previous_seats({ year: previousYear })}</th
              >
            {/if}
          </tr>
        </thead>
        <tbody>
          {#each board.parties as party (party.key)}
            <tr class="border-be border-foreground/10">
              <td class="pbs-1.5 pbe-1.5">
                <span class="flex items-center gap-2">
                  <span
                    class="shrink-0 rounded-[1px] block-3 inline-3"
                    style:background={party.color ?? "var(--color-muted)"}
                  ></span>
                  <span class="font-semibold">{party.short}</span>
                  {#if party.name !== party.short}
                    <span
                      class="hidden truncate text-xs text-muted-foreground sm:inline"
                      >{party.name}</span
                    >
                  {/if}
                </span>
              </td>
              <td class="pe-4 text-end">{count(party.votes)}</td>
              <td class="pe-4 text-end">{share(party.share)}</td>
              <td class="pe-4 text-end font-semibold">{count(party.seats)}</td>
              <td class="pe-4 text-end">{count(party.projected)}</td>
              {#if previousYear != null}
                <td class="text-end text-muted-foreground">
                  {#if party.previousSeats != null}
                    {count(party.previousSeats)}
                    <span class="text-xs"
                      >({signed(party.seats - party.previousSeats)})</span
                    >
                  {:else}
                    –
                  {/if}
                </td>
              {/if}
            </tr>
          {/each}
          <tr class="text-muted-foreground">
            <td class="pbs-1.5"></td>
            <td></td>
            <td></td>
            <td class="pe-4 text-end">{count(officialTotal)}</td>
            <td class="pe-4 text-end">{count(projectedTotal)}</td>
            {#if previousYear != null}<td></td>{/if}
          </tr>
        </tbody>
      </table>
    </section>

    <section class="grid gap-3">
      <h2 class="heading text-lg!">{m.tally_districts()}</h2>
      <div class="grid gap-x-6 gap-y-3 sm:grid-cols-2 lg:grid-cols-3">
        {#each board.districts as district (district.code)}
          <div class="grid gap-1 border-bs border-foreground/20 pbs-2 text-sm">
            <div class="flex items-baseline justify-between gap-2">
              <span class="font-semibold">{district.name}</span>
              <span class="text-xs text-muted-foreground tabular-nums"
                >{share(district.counted)} · {m.tally_seats()}
                {count(district.magnitude)}</span
              >
            </div>
            <div class="flex flex-wrap gap-1">
              {#each district.parties.filter((party) => party.seats > 0 || party.projected > 0) as party (party.key)}
                <span
                  class="pli-1.5 inline-flex items-center gap-1 rounded-sm border border-foreground/15 text-xs tabular-nums"
                  title={party.short}
                >
                  <span
                    class="rounded-[1px] block-2 inline-2"
                    style:background={party.color ?? "var(--color-muted)"}
                  ></span>
                  {party.short}
                  {count(party.seats)}{#if party.projected !== party.seats}<span
                      class="text-muted-foreground"
                      >/{count(party.projected)}</span
                    >{/if}
                </span>
              {:else}
                <span class="text-xs text-muted-foreground"
                  >{m.tally_none_yet()}</span
                >
              {/each}
            </div>
          </div>
        {/each}
      </div>
    </section>
  {/if}
</main>

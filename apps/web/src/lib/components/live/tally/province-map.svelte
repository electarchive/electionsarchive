<script lang="ts">
  import shapes from "#lib/live/es-provinces.json";

  const {
    districts,
    label,
  }: {
    districts: Array<{
      code: string;
      name: string;
      counted: number | null;
      leader: { short: string; color: string | null } | null;
    }>;
    label: string;
  } = $props();

  const byCode = $derived(
    new Map(districts.map((district) => [district.code, district])),
  );
  const paths: Array<[string, string]> = Object.entries(shapes.paths);
</script>

<svg viewBox={shapes.viewBox} role="img" aria-label={label} class="inline-full">
  {#each paths as [code, d] (code)}
    {const district = $derived(byCode.get(code))}
    <path
      {d}
      fill={district?.leader?.color ?? "var(--color-muted)"}
      fill-opacity={district?.leader == null
        ? 0.5
        : 0.35 + 0.65 * Math.min(1, (district.counted ?? 0) / 100)}
      stroke="var(--color-background)"
      stroke-width="1.2"
    >
      <title
        >{district == null
          ? code
          : `${district.name}: ${district.leader?.short ?? "–"}`}</title
      >
    </path>
  {/each}
</svg>

<script lang="ts">
  const {
    parties,
    total,
    label,
  }: {
    parties: Array<{
      key: string;
      short: string;
      color: string | null;
      seats: number;
    }>;
    total: number;
    label: string;
  } = $props();

  const rows = $derived(Math.max(3, Math.round(Math.sqrt(total / 3.5))));
  const dots = $derived.by(() => {
    const inner = 0.4;
    const radii: Array<number> = [];
    for (let row = 0; row < rows; row += 1) {
      radii.push(inner + ((1 - inner) * row) / Math.max(1, rows - 1));
    }
    let radiusSum = 0;
    for (const radius of radii) {
      radiusSum += radius;
    }
    const counts = radii.map((radius) =>
      Math.max(1, Math.round((total * radius) / radiusSum)),
    );
    let placed = 0;
    for (const value of counts) {
      placed += value;
    }
    counts[counts.length - 1] = (counts.at(-1) ?? 0) + total - placed;
    const points: Array<{ x: number; y: number; angle: number }> = [];
    for (const [row, radius] of radii.entries()) {
      const n = counts[row] ?? 0;
      for (let index = 0; index < n; index += 1) {
        const angle = n === 1 ? Math.PI / 2 : (Math.PI * index) / (n - 1);
        points.push({
          x: -Math.cos(angle) * radius,
          y: -Math.sin(angle) * radius,
          angle,
        });
      }
    }
    points.sort((a, b) => a.angle - b.angle);
    const colors: Array<{ key: string; color: string | null; short: string }> =
      [];
    for (const party of parties) {
      for (let seat = 0; seat < party.seats; seat += 1) {
        colors.push({ key: party.key, color: party.color, short: party.short });
      }
    }
    return points.map((point, index) => ({
      ...point,
      party: colors[index] ?? null,
    }));
  });
  const size = $derived(0.9 / (rows * 1.9));
</script>

<svg
  viewBox="-1.05 -1.05 2.1 1.12"
  role="img"
  aria-label={label}
  class="inline-full"
>
  {#each dots as dot, index (index)}
    <circle
      cx={dot.x}
      cy={dot.y}
      r={size}
      fill={dot.party?.color ?? "var(--color-muted)"}
      opacity={dot.party == null ? 0.35 : 1}
    >
      {#if dot.party != null}<title>{dot.party.short}</title>{/if}
    </circle>
  {/each}
</svg>

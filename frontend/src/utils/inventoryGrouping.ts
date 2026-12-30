import type { InventorySpool } from '../api/client';

// Synthesize a spool-shaped object for a group's collapsed header row: the
// quantity fields (label_weight, weight_used, core_weight) are summed across
// members so the header shows group totals (#1368), while identity fields are
// carried from the first member — all members share them, they are the group
// key. The expanded per-spool rows keep using the real per-member spools.
export function aggregateGroupSpool(spools: InventorySpool[]): InventorySpool {
  const base = spools[0];
  let labelWeight = 0;
  let weightUsed = 0;
  let coreWeight = 0;
  let checkedAt = base.stock_checked_at ?? null;
  for (const s of spools) {
    labelWeight += s.label_weight;
    weightUsed += s.weight_used;
    coreWeight += s.core_weight;
    if (!s.stock_checked_at || (checkedAt && s.stock_checked_at < checkedAt)) checkedAt = s.stock_checked_at ?? null;
  }
  return {
    ...base,
    label_weight: labelWeight,
    weight_used: weightUsed,
    core_weight: coreWeight,
    stock_checked_at: checkedAt,
    // A group total cannot be compared to one member's scale reading.
    last_scale_weight: spools.length > 1 ? null : base.last_scale_weight,
    last_weighed_at: spools.length > 1 ? null : base.last_weighed_at,
  };
}

export interface ColorStock {
  key: string;
  material: string;
  subtype: string;
  colorName: string;
  sample: InventorySpool;
  spools: number;
  remaining: number;
  brands: string[];
}

export function stockByColor(
  spools: InventorySpool[],
  colorNameOf: (spool: InventorySpool) => string | null,
): ColorStock[] {
  const rows = new Map<string, ColorStock>();
  const materialTotals = new Map<string, number>();
  for (const s of spools) {
    if (s.archived_at) continue;
    const remaining = Math.max(0, s.label_weight - s.weight_used);
    const material = s.material || '';
    const subtype = (s.subtype || '').trim();
    const name = colorNameOf(s)?.trim() || (s.rgba ? `#${s.rgba.replace('#', '').slice(0, 6).toUpperCase()}` : '');
    const key = `${material.toLowerCase()}|${subtype.toLowerCase()}|${name.toLowerCase()}`;
    const row = rows.get(key);
    if (row) {
      row.spools++;
      row.remaining += remaining;
      if (remaining > Math.max(0, row.sample.label_weight - row.sample.weight_used)) row.sample = s;
      if (s.brand && !row.brands.includes(s.brand)) row.brands.push(s.brand);
    } else {
      rows.set(key, {
        key,
        material,
        subtype,
        colorName: name,
        sample: s,
        spools: 1,
        remaining,
        brands: s.brand ? [s.brand] : [],
      });
    }
    materialTotals.set(material, (materialTotals.get(material) ?? 0) + remaining);
  }
  return [...rows.values()].sort(
    (a, b) =>
      (materialTotals.get(b.material) ?? 0) - (materialTotals.get(a.material) ?? 0) ||
      a.material.localeCompare(b.material) ||
      b.remaining - a.remaining ||
      a.key.localeCompare(b.key),
  );
}

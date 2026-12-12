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

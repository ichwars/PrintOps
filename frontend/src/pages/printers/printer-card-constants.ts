// The estimated height intentionally errs high so the popover flips before it clips.
export const DRYING_POPOVER_WIDTH = 240;
export const DRYING_POPOVER_ESTIMATED_HEIGHT = 320;
export const DRY_START_CONFIRM_MS = 30_000;

export const DRYING_PRESETS: Record<
  string,
  { n3f: number; n3s: number; n3f_hours: number; n3s_hours: number }
> = {
  PLA: { n3f: 45, n3s: 45, n3f_hours: 12, n3s_hours: 12 },
  PETG: { n3f: 65, n3s: 65, n3f_hours: 12, n3s_hours: 12 },
  TPU: { n3f: 65, n3s: 75, n3f_hours: 12, n3s_hours: 18 },
  ABS: { n3f: 65, n3s: 80, n3f_hours: 12, n3s_hours: 8 },
  ASA: { n3f: 65, n3s: 80, n3f_hours: 12, n3s_hours: 8 },
  PA: { n3f: 65, n3s: 85, n3f_hours: 12, n3s_hours: 12 },
  PC: { n3f: 65, n3s: 80, n3f_hours: 12, n3s_hours: 8 },
  PVA: { n3f: 65, n3s: 85, n3f_hours: 12, n3s_hours: 18 },
};

const sizes = {
  1: { image: 'w-10 h-10', title: 'text-base truncate', spacing: 'mb-2' },
  2: { image: 'w-14 h-14', title: 'text-lg', spacing: 'mb-4' },
  3: { image: 'w-16 h-16', title: 'text-xl', spacing: 'mb-5' },
  4: { image: 'w-20 h-20', title: 'text-2xl', spacing: 'mb-6' },
};

export function printerCardSizes(size: number) {
  return sizes[size as keyof typeof sizes] ?? sizes[2];
}

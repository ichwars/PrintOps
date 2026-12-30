import type { TFunction } from 'i18next';

export type FilamentDeficitRow = {
  slot_id: number;
  required_grams: number;
  remaining_grams: number | null;
  filament_type?: string | null;
  // An "any model" job lists each printer of the model (#3659, #3966).
  printer_name?: string | null;
};

/** One short spool per line, named for its printer on an "any model" job. */
export function filamentDeficitLines(deficit: FilamentDeficitRow[], t: TFunction): string {
  return deficit
    .map((d) => {
      const line = t('queue.filamentShort.lineItem', {
        slot: d.slot_id,
        required: Math.round(d.required_grams),
        remaining:
          d.remaining_grams == null
            ? t('queue.filamentShort.unknown')
            : Math.round(d.remaining_grams),
      });
      return d.printer_name ? `${d.printer_name}: ${line}` : line;
    })
    .join('\n');
}

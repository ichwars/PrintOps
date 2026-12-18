import { useTranslation } from 'react-i18next';
import type { PrintQueueItem } from '../api/client';
import type { PlateMetadata } from '../types/plates';

export function QueueMaterialsSummary({ item, plates }: { item: PrintQueueItem; plates: PlateMetadata[] }) {
  const { t } = useTranslation();
  const variants = item.printer_id == null
    ? item.variants?.filter(variant => variant.plate_id != null || variant.required_filament_types?.length)
    : undefined;
  if (variants?.length) {
    return (
      <ul className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs text-bambu-gray">
        {variants.map(variant => (
          <li key={variant.library_file_id}>
            {[
              variant.target_model,
              variant.plate_id == null ? null : t('queue.plateNumber', { index: variant.plate_id }),
              variant.required_filament_types?.join(' / '),
            ].filter(Boolean).join(' · ')}
          </li>
        ))}
      </ul>
    );
  }

  const plate = item.plate_id == null && plates.length === 1
    ? plates[0]
    : plates.find(candidate => candidate.index === item.plate_id);
  const types = new Set(plate?.filaments?.filter(filament => filament.used_in_plate !== false)
    .map(filament => filament.type) ?? []);
  for (const type of item.required_filament_types ?? []) types.add(type);
  if (!types.size && item.filament_type) types.add(item.filament_type);
  return types.size > 0
    ? <p className="mt-1 text-xs text-bambu-gray">{[...types].join(' / ')}</p>
    : null;
}

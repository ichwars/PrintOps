import { Flame } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { AMSTray, AMSUnit } from '../../api/client';
import { FilamentSlotCircle } from '../../components/FilamentSlotCircle';
import { ams3hDryerGridColumns, rackExternalLabel } from '../../utils/amsHelpers';

export function Ams3hDryerDecoration({ ams, slots }: {
  ams: Pick<AMSUnit, 'dry_time' | 'dry_status' | 'dryer_humidity' | 'dryer_temp'>;
  slots: number[];
}) {
  const { t } = useTranslation();
  const columns = ams3hDryerGridColumns(slots);
  if (!columns) return null;

  const active = ams.dry_time > 0 || (ams.dry_status >= 1 && ams.dry_status <= 4);
  return (
    <>
      <div
        aria-hidden="true"
        data-testid="ams3h-dryer"
        className={`rounded-lg pointer-events-none transition-colors ${active ? 'bg-amber-500/15 ring-1 ring-amber-500/40' : 'bg-bambu-dark-tertiary/60'}`}
        style={{ gridRow: 1, gridColumn: `${columns.start} / ${columns.end}`, margin: '-0.125rem' }}
      />
      {columns.info != null && (
        <div
          title={t('printers.drying.ams3hDryerSlots', { a: slots[0] + 1, b: slots[1] + 1 })}
          data-testid="ams3h-dryer-info"
          className="flex flex-col items-center justify-center gap-0.5 text-[length:var(--pc-t9,9px)] leading-none text-bambu-gray"
          style={{ gridRow: 1, gridColumn: `${columns.info} / span 1` }}
        >
          <Flame className={`w-[var(--pc-i3,0.75rem)] h-[var(--pc-i3,0.75rem)] ${active ? 'text-amber-500 dark:text-amber-400' : 'text-bambu-gray'}`} />
          {ams.dryer_humidity != null && <span>{ams.dryer_humidity}%</span>}
          {ams.dryer_temp != null && <span>{Math.round(ams.dryer_temp)}°</span>}
        </div>
      )}
    </>
  );
}

export function Ams3hDryerExternalFeed({ tray, inputId, slotNumber }: {
  tray: Pick<AMSTray, 'tray_color' | 'tray_type'>;
  inputId: number;
  slotNumber: number;
}) {
  const { t } = useTranslation();
  return (
    <div data-testid="ams3h-dryer-external-feed" className="w-full bg-bambu-dark-secondary rounded-lg p-1 text-center">
      <FilamentSlotCircle trayColor={tray.tray_color} trayType={tray.tray_type} isEmpty={false} slotNumber={slotNumber} />
      <div className="truncate text-[9px] font-bold text-white">{tray.tray_type}</div>
      <div className="truncate text-[9px] text-bambu-gray" title={t('printers.external')}>
        {rackExternalLabel(inputId)}
      </div>
    </div>
  );
}

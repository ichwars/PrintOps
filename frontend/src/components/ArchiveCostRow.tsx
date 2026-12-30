import { Coins, Cog, Zap } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { unfinishedArchiveStatus } from '../pages/archives/unfinishedArchiveStatus';

export interface ArchiveCostRowArchive {
  status: string;
  cost: number | null;
  energy_cost?: number | null;
  energy_kwh?: number | null;
  /** Machine share of the displayed run (#633). Null stays empty, never 0. */
  machine_cost?: number | null;
}

/**
 * Cost positions of an archive card, kept separate per source (#633):
 * material (cost), energy and the machine share (print time × hourly rate).
 */
export function ArchiveCostRow({ archive, currency }: { archive: ArchiveCostRowArchive; currency: string }) {
  const { t } = useTranslation();

  if (archive.cost == null && archive.energy_cost == null && archive.machine_cost == null) return null;

  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-bambu-gray" data-testid="archive-costs">
      {archive.cost != null && (
        <div
          className="flex items-center gap-1.5"
          title={
            archive.status === 'printing'
              ? t('archives.card.costEstimate')
              : unfinishedArchiveStatus(archive.status)
                ? t('archives.card.costFullPrint')
                : undefined
          }
          data-testid="archive-cost"
        >
          <Coins className="w-3 h-3" />
          {archive.status === 'printing' && '~'}
          {currency}
          {archive.cost.toFixed(2)}
        </div>
      )}
      {archive.energy_cost != null && (
        <div
          className="flex items-center gap-1.5"
          title={`${t('stats.energyUsed')}: ${archive.energy_kwh?.toFixed(3) || 'N/A'} kWh`}
          data-testid="archive-energy-cost"
        >
          <Zap className="w-3 h-3" />
          {currency}
          {archive.energy_cost.toFixed(2)}
        </div>
      )}
      {archive.machine_cost != null && (
        <div className="flex items-center gap-1.5" title={t('archives.card.machineCost')} data-testid="archive-machine-cost">
          <Cog className="w-3 h-3" />
          {currency}
          {archive.machine_cost.toFixed(2)}
        </div>
      )}
    </div>
  );
}

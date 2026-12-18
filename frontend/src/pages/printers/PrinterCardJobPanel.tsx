import type { ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { PrinterCardProgress } from './printer-card-shared';
import { CoverImage } from './printer-card-visuals';

export function PrinterCardSectionTitle({ children }: { children: ReactNode }) {
  return (
    <div className="mb-2 flex items-center gap-2">
      <span className="text-[10px] font-medium text-bambu-gray">{children}</span>
      <div className="h-[2px] flex-1 bg-bambu-dark-tertiary" />
    </div>
  );
}

export function PrinterCardJobPanel({
  activity,
  printName,
  coverUrl = null,
  progress = 0,
  active = false,
  paused,
  statusBadge,
  action,
  metadata,
  children,
}: {
  activity: ReactNode;
  printName?: string | null;
  coverUrl?: string | null;
  progress?: number;
  active?: boolean;
  paused?: boolean;
  statusBadge?: ReactNode;
  action?: ReactNode;
  metadata?: ReactNode;
  children?: ReactNode;
}) {
  const { t } = useTranslation();
  const actionSpacing = action ? 'pr-8' : '';
  return (
    <div className="relative overflow-hidden rounded-[10px] bg-bambu-dark p-2">
      {action}
      <div className="flex items-stretch gap-2">
        <CoverImage url={coverUrl} printName={printName || undefined} className="h-24 w-24 max-[520px]:h-20 max-[520px]:w-20" />
        <div className="flex h-24 min-w-0 flex-1 flex-col justify-between pt-1 max-[520px]:h-20">
          <div className={`flex min-h-[18px] items-center gap-2 ${actionSpacing}`}>
            <p className="min-w-0 truncate text-sm text-bambu-gray">{activity}</p>
            {statusBadge}
          </div>
          <p className={`min-h-[18px] truncate text-sm ${actionSpacing} ${printName ? 'text-white' : 'text-bambu-gray/70'}`}>
            {printName || t('printers.noActiveJob', 'No active job')}
          </p>
          <PrinterCardProgress progress={progress} active={active} paused={paused} />
          <div className="flex min-h-[16px] items-center gap-2 text-xs text-bambu-gray">{metadata}</div>
        </div>
      </div>
      {children}
    </div>
  );
}

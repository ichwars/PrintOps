import { useTranslation } from 'react-i18next';
import { getPrinterImage } from '../../utils/printer';

export function PrinterCardModelImage({ model, className, bambu }: { model?: string | null; className: string; bambu?: boolean }) {
  const { t } = useTranslation();
  return <img src={getPrinterImage(model, bambu)} alt={model || t('common.printer')}
    className={`object-contain rounded-lg flex-shrink-0 ${className}`} />;
}

export function PrinterCardProgress({ progress, paused = false, active = true }: {
  progress: number;
  paused?: boolean;
  active?: boolean;
}) {
  const fill = !active ? 'bg-bambu-dark-tertiary' : paused ? 'bg-status-warning' : 'bg-bambu-green';
  return (
    <div className="flex h-3 items-center gap-2 text-sm">
      <div className="h-1.5 min-w-0 flex-1 rounded-full bg-bambu-dark-tertiary">
        <div className={`${fill} h-1.5 rounded-full transition-all`} style={{ width: `${progress}%` }} />
      </div>
      <span className={`w-9 shrink-0 pr-1 text-right text-[11px] leading-none ${active ? 'text-white' : 'text-bambu-gray'}`}>
        {active ? `${Math.round(progress)}%` : '---%'}
      </span>
    </div>
  );
}

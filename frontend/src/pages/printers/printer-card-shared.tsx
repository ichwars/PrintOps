import { useEffect, useRef, type ReactNode } from 'react';
import { MoreVertical } from 'lucide-react';
import { Button } from '../../components/Button';
import { useTranslation } from 'react-i18next';
import { getPrinterImage } from '../../utils/printer';

export function PrinterCardModelImage({ model, className, bambu }: { model?: string | null; className: string; bambu?: boolean }) {
  const { t } = useTranslation();
  return <img src={getPrinterImage(model, bambu)} alt={model || t('common.printer')}
    className={`object-contain rounded-lg flex-shrink-0 ${className}`} />;
}

export function PrinterCardProgress({
  progress,
  paused = false,
  active = true,
  problem = false,
  compact = false,
}: {
  progress: number;
  paused?: boolean;
  active?: boolean;
  problem?: boolean;
  compact?: boolean;
}) {
  const fill = problem ? 'bg-status-error' : paused ? 'bg-status-warning'
    : active || compact ? 'bg-bambu-green' : 'bg-bambu-dark-tertiary';
  return (
    <div className={`flex items-center gap-2 ${compact ? 'relative mt-2' : 'h-3 text-sm'}`}>
      <div className={`h-1.5 min-w-0 flex-1 rounded-full bg-bambu-dark-tertiary ${compact ? 'overflow-hidden' : ''}`}>
        <div className={`${fill} h-1.5 rounded-full transition-all`} style={{ width: `${progress}%` }} />
      </div>
      <span className={`w-9 shrink-0 text-right text-[11px] leading-none ${compact ? '' : 'pr-1'} ${active ? 'text-white' : 'text-bambu-gray'}`}>
        {active ? `${Math.round(progress)}%` : '---%'}
      </span>
    </div>
  );
}

export function PrinterCardFooter({ menu, children }: { menu?: ReactNode; children?: ReactNode }) {
  return (
    <div className="pt-4">
      <div className="mb-3 h-[2px] bg-bambu-dark-tertiary" />
      <div className="flex items-center justify-between gap-2">
        {menu ?? <span />}
        <div className="flex flex-wrap items-center justify-end gap-2">{children}</div>
      </div>
    </div>
  );
}

export function PrinterCardMenu({ open, onOpenChange, children }: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const closeOutside = (event: MouseEvent) => {
      if (!root.current?.contains(event.target as Node)) onOpenChange(false);
    };
    document.addEventListener('mousedown', closeOutside);
    return () => document.removeEventListener('mousedown', closeOutside);
  }, [onOpenChange, open]);

  return (
    <div ref={root} className="relative flex-shrink-0" onKeyDown={(event) => {
      if (!open || event.key !== 'Escape') return;
      event.stopPropagation();
      onOpenChange(false);
      trigger.current?.focus();
    }}>
      <Button ref={trigger} type="button" variant="secondary" size="sm" onClick={() => onOpenChange(!open)}
        title={t('printers.toolbar.actions', 'Actions')} aria-expanded={open} className="!h-8 !min-h-8 !w-8 !px-0 !py-0">
        <MoreVertical className="h-4 w-4" aria-hidden="true" />
      </Button>
      {open && (
        <div className="absolute bottom-full left-0 z-20 mb-2 w-48 rounded-lg border border-bambu-dark-tertiary bg-bambu-dark-secondary shadow-lg">
          {children}
        </div>
      )}
    </div>
  );
}

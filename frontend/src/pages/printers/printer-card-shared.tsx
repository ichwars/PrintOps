import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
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

/** The items of an open menu, in the order Tab visits them. */
function menuItems(panel: HTMLElement | null): HTMLElement[] {
  if (!panel) return [];
  return Array.from(panel.querySelectorAll<HTMLElement>(
    'button:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])',
  ));
}

export function PrinterCardMenu({ open, onOpenChange, children }: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const trigger = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  // The menu is drawn in a portal at `position: fixed` (#4025). Opened upward
  // inside the card, its top ran past the page for a card in the first row of a
  // short window (an offline card opens as a short card there), so Edit could
  // not be reached. Above the button when it fits, below when it does not, and
  // pinned to the window with its own scrollbar when neither side has room.
  const [menuPos, setMenuPos] = useState<{ left: number; top: number; maxHeight?: number } | null>(null);

  // Above the button when it fits, below it when not, and pinned to the window
  // (scrolling in itself) when neither side has room. Recomputed on resize,
  // because fixed coordinates do not follow a reflowing card.
  const placeMenu = useCallback(() => {
    const anchor = trigger.current?.getBoundingClientRect();
    const box = panel.current;
    if (!anchor || !box) return;
    const margin = 8;
    const gap = 8;
    const height = box.offsetHeight;
    const left = Math.max(margin, Math.min(anchor.left, window.innerWidth - box.offsetWidth - margin));
    if (anchor.top - gap - height >= margin) {
      setMenuPos({ left, top: anchor.top - gap - height });
    } else if (anchor.bottom + gap + height <= window.innerHeight - margin) {
      setMenuPos({ left, top: anchor.bottom + gap });
    } else {
      setMenuPos({ left, top: margin, maxHeight: window.innerHeight - 2 * margin });
    }
  }, []);

  useLayoutEffect(() => {
    if (!open) {
      setMenuPos(null);
      return;
    }
    placeMenu();
    window.addEventListener('resize', placeMenu);
    return () => window.removeEventListener('resize', placeMenu);
  }, [placeMenu, open]);

  // The items hang off the end of the body, past every other card, so focus has
  // to be brought into the menu once it is placed and shown — Tab would
  // otherwise wander through the rest of the page.
  const focusMoved = useRef(false);
  useEffect(() => {
    if (!open) {
      focusMoved.current = false;
      return;
    }
    if (!menuPos || focusMoved.current) return;
    focusMoved.current = true;
    menuItems(panel.current)[0]?.focus();
  }, [menuPos, open]);

  useEffect(() => {
    if (!open) return;
    const closeOutside = (event: MouseEvent) => {
      const target = event.target as Node;
      if (!trigger.current?.contains(target) && !panel.current?.contains(target)) onOpenChange(false);
    };
    // The menu is fixed, so it would stay put while its button scrolls away.
    const closeOnScroll = (event: Event) => {
      const target = event.target;
      if (!(target instanceof Node) || !panel.current?.contains(target)) onOpenChange(false);
    };
    document.addEventListener('mousedown', closeOutside);
    window.addEventListener('scroll', closeOnScroll, true);
    return () => {
      document.removeEventListener('mousedown', closeOutside);
      window.removeEventListener('scroll', closeOnScroll, true);
    };
  }, [onOpenChange, open]);

  return (
    <div className="relative flex-shrink-0" onKeyDown={(event) => {
      if (!open || event.key !== 'Escape') return;
      event.stopPropagation();
      onOpenChange(false);
      trigger.current?.focus();
    }}>
      <Button ref={trigger} type="button" variant="secondary" size="sm" onClick={() => onOpenChange(!open)}
        title={t('printers.toolbar.actions', 'Actions')} aria-expanded={open} className="!h-8 !min-h-8 !w-8 !px-0 !py-0">
        <MoreVertical className="h-4 w-4" aria-hidden="true" />
      </Button>
      {open && createPortal(
        <div ref={panel} data-testid="printer-actions-menu"
          className="fixed z-50 w-48 overflow-y-auto rounded-lg border border-bambu-dark-tertiary bg-bambu-dark-secondary shadow-lg"
          style={{
            left: menuPos?.left ?? 0,
            top: menuPos?.top ?? 0,
            maxHeight: menuPos?.maxHeight,
            // Placed before it is shown, so it never flashes at the corner.
            visibility: menuPos ? 'visible' : 'hidden',
          }}
          // Tab stays among the items: they hang off the end of the body, so
          // without this it would wander off into the next printer card.
          onKeyDown={(event) => {
            if (event.key !== 'Tab') return;
            const items = menuItems(panel.current);
            if (items.length === 0) return;
            const first = items[0];
            const last = items[items.length - 1];
            const atEdge = event.shiftKey ? document.activeElement === first : document.activeElement === last;
            if (!atEdge) return;
            event.preventDefault();
            (event.shiftKey ? last : first).focus();
          }}>
          {children}
        </div>,
        document.body,
      )}
    </div>
  );
}

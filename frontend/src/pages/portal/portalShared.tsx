/**
 * Small shared pieces for the customer portal (#641): formatting, the sort
 * state a table remembers, and the status pill the app already uses elsewhere.
 */

import { useCallback, useState, type ReactNode } from 'react';
import { ArrowDown, ArrowUp, ArrowUpDown } from 'lucide-react';

export type SortDirection = 'asc' | 'desc';

export interface SortState {
  key: string;
  direction: SortDirection;
}

export type SortValue = string | number | null | undefined;

/** The portal's own password minimum, shared by the invitation and the access page. */
export const MIN_PASSWORD = 12;

const STORAGE_PREFIX = 'portal-sort';

function readStoredSort(tableId: string, fallback: SortState): SortState {
  try {
    const key = window.localStorage.getItem(`${STORAGE_PREFIX}-${tableId}-field`);
    const direction = window.localStorage.getItem(`${STORAGE_PREFIX}-${tableId}-direction`);
    return {
      key: key || fallback.key,
      direction: direction === 'asc' || direction === 'desc' ? direction : fallback.direction,
    };
  } catch {
    return fallback;
  }
}

/**
 * Sort state for one table, remembered per browser — the same field/direction
 * pair the library and archive tables keep, so a reload lands on the same order.
 */
export function useTableSort(tableId: string, fallback: SortState) {
  const [sort, setSort] = useState<SortState>(() => readStoredSort(tableId, fallback));

  const toggle = useCallback(
    (key: string, initial: SortDirection = 'asc') => {
      setSort((current) => {
        const next: SortState = {
          key,
          direction: current.key === key ? (current.direction === 'asc' ? 'desc' : 'asc') : initial,
        };
        try {
          window.localStorage.setItem(`${STORAGE_PREFIX}-${tableId}-field`, next.key);
          window.localStorage.setItem(`${STORAGE_PREFIX}-${tableId}-direction`, next.direction);
        } catch {
          // Storage disabled: the order still applies for this visit.
        }
        return next;
      });
    },
    [tableId],
  );

  const direction = useCallback(
    (key: string): SortDirection | undefined => (sort.key === key ? sort.direction : undefined),
    [sort],
  );

  return { sort, toggle, direction };
}

/** Missing values last, numbers subtracted, text through numeric collation. */
export function sortRows<Row>(
  rows: Row[],
  sort: SortState,
  getValue: (row: Row, key: string) => SortValue,
  locale: string,
): Row[] {
  const collator = new Intl.Collator(locale, { numeric: true, sensitivity: 'base' });
  const missing = (value: SortValue) =>
    value === null || value === undefined || value === '' || (typeof value === 'number' && !Number.isFinite(value));
  const copy = [...rows];
  copy.sort((left, right) => {
    const a = getValue(left, sort.key);
    const b = getValue(right, sort.key);
    if (missing(a) || missing(b)) return Number(missing(a)) - Number(missing(b));
    const result = typeof a === 'number' && typeof b === 'number' ? a - b : collator.compare(String(a), String(b));
    return sort.direction === 'asc' ? result : -result;
  });
  return copy;
}

/** Header button with the app's arrow, matching OrderSortHeader. */
export function SortableHeader({
  label,
  direction,
  onSort,
  align = 'left',
}: {
  label: string;
  direction?: SortDirection;
  onSort: () => void;
  align?: 'left' | 'right';
}) {
  const Icon = direction === 'asc' ? ArrowUp : direction === 'desc' ? ArrowDown : ArrowUpDown;
  return (
    <th
      scope="col"
      className={`px-4 py-3 align-middle text-[11px] font-semibold uppercase tracking-wide ${align === 'right' ? 'text-right' : 'text-left'}`}
      aria-sort={direction === 'asc' ? 'ascending' : direction === 'desc' ? 'descending' : 'none'}
    >
      <button
        type="button"
        onClick={onSort}
        className={`inline-flex items-center gap-1 whitespace-nowrap rounded transition-colors hover:text-accent-foreground focus-visible:outline-2 focus-visible:outline-accent-foreground ${direction ? 'text-accent-foreground' : ''}`}
      >
        {label}
        <Icon aria-hidden="true" className="h-3 w-3 shrink-0" />
      </button>
    </th>
  );
}

const STATUS_TONE: Record<string, string> = {
  paid: 'bg-green-500/10 text-green-800 dark:text-green-300',
  partially_paid: 'bg-amber-500/10 text-amber-800 dark:text-amber-300',
  unpaid: 'bg-amber-500/10 text-amber-800 dark:text-amber-300',
  overpaid: 'bg-green-500/10 text-green-800 dark:text-green-300',
  written_off: 'bg-red-500/10 text-red-700 dark:text-red-300',
  cancelled: 'bg-red-500/10 text-red-700 dark:text-red-300',
  not_applicable: 'bg-bambu-dark-tertiary/50 text-table-secondary',
  active: 'bg-green-500/10 text-green-800 dark:text-green-300',
  completed: 'bg-green-500/10 text-green-800 dark:text-green-300',
};

export function PortalStatus({ tone, children }: { tone?: string; children: ReactNode }) {
  const className = STATUS_TONE[tone ?? ''] ?? 'bg-bambu-dark-tertiary/50 text-table-secondary';
  return (
    <span className={`inline-flex max-w-full items-center gap-1 rounded-md px-2 py-1 text-xs font-medium ${className}`}>
      {children}
    </span>
  );
}

export function formatMoney(value: string | number, currency: string, locale: string): string {
  const amount = typeof value === 'number' ? value : Number(value);
  if (!Number.isFinite(amount)) return '—';
  try {
    return new Intl.NumberFormat(locale, { style: 'currency', currency: currency || 'EUR' }).format(amount);
  } catch {
    return `${amount.toFixed(2)} ${currency}`;
  }
}

export function formatDate(value: string | null | undefined, locale: string): string {
  if (!value) return '—';
  const parts = value.split('-');
  if (parts.length !== 3) return value;
  const date = new Date(Date.UTC(Number(parts[0]), Number(parts[1]) - 1, Number(parts[2])));
  if (Number.isNaN(date.getTime())) return value;
  try {
    return new Intl.DateTimeFormat(locale, { day: '2-digit', month: '2-digit', year: 'numeric', timeZone: 'UTC' }).format(
      date,
    );
  } catch {
    return value;
  }
}

/** Maps a document or order status onto its portal translation key. */
export function statusLabelKey(status: string): string {
  switch (status) {
    case 'paid':
      return 'portal.statusPaid';
    case 'partially_paid':
      return 'portal.statusPartial';
    case 'unpaid':
      return 'portal.statusOpen';
    case 'overpaid':
      return 'portal.statusOverpaid';
    case 'written_off':
      return 'portal.statusWrittenOff';
    case 'cancelled':
      return 'portal.statusCancelled';
    case 'not_applicable':
      return 'portal.statusNotApplicable';
    case 'active':
      return 'portal.statusActive';
    case 'completed':
      return 'portal.statusCompleted';
    default:
      return status;
  }
}

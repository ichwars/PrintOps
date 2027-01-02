/**
 * Components shared by the portal's tables (#641): the sortable header with the
 * app's arrow and the status pill with the app's tones.
 *
 * Plain helpers live in `portalLogic.ts`; a file exporting both components and
 * functions breaks fast refresh.
 */

import type { ReactNode } from 'react';
import { ArrowDown, ArrowUp, ArrowUpDown } from 'lucide-react';

import type { SortDirection } from './portalLogic';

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

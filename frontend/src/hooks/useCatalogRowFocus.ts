import { useCallback, useLayoutEffect, useRef } from 'react';

type RowAction = 'edit' | 'delete';

interface Pagination {
  pageSize: number;
  offset: number;
  onOffsetChange: (offset: number) => void;
}

export function useCatalogRowFocus(entries: ReadonlyArray<{ id: number }>, pagination: Pagination) {
  const panel = useRef<HTMLDivElement>(null);
  const editInput = useCallback((input: HTMLInputElement | null) => input?.focus(), []);
  const addButton = useRef<HTMLButtonElement>(null);
  const pending = useRef<{ action: RowAction; id?: number }>(undefined);

  useLayoutEffect(() => {
    const target = pending.current;
    if (!target) return;

    const index = entries.findIndex(entry => entry.id === target.id);
    if (index >= 0 && pagination.pageSize > 0) {
      const offset = Math.floor(index / pagination.pageSize) * pagination.pageSize;
      if (offset !== pagination.offset) {
        pagination.onOffsetChange(offset);
        return;
      }
    }

    pending.current = undefined;
    const action = panel.current?.querySelector<HTMLButtonElement>(
      `button[data-catalog-action="${target.action}"][data-entry-id="${target.id}"]`,
    );
    (action ?? addButton.current)?.focus();
  });

  return { panel, addButton, editInput, pending };
}

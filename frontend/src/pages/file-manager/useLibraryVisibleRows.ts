import { useCallback, useEffect, useRef, useState } from 'react';
import type { LibraryFileListItem } from '../../api/client';

const PAGE_SIZE = 200;

export function useLibraryVisibleRows(files: LibraryFileListItem[], filterKey: string, highlight: number | null) {
  const [page, setPage] = useState({ filterKey, count: PAGE_SIZE });
  const moreRef = useRef<HTMLButtonElement>(null);
  const loaded = page.filterKey === filterKey ? page.count : PAGE_SIZE;
  const highlightedCount = highlight === null ? 0 : files.findIndex(file => file.id === highlight) + 1;
  const limit = Math.max(loaded, highlightedCount);
  const hasMore = limit < files.length;

  // Persist the extra rows needed for a deep link even after the highlight fades.
  useEffect(() => {
    if (highlightedCount > loaded) setPage({ filterKey, count: highlightedCount });
  }, [filterKey, highlightedCount, loaded]);

  const showMore = useCallback(() => {
    setPage(current => current.filterKey === filterKey && current.count > limit
      ? current
      : { filterKey, count: limit + PAGE_SIZE });
  }, [filterKey, limit]);

  useEffect(() => {
    const button = moreRef.current;
    if (!button || !hasMore || typeof IntersectionObserver === 'undefined') return;
    const observer = new IntersectionObserver(entries => {
      if (entries.some(entry => entry.isIntersecting)) showMore();
    }, { rootMargin: '300px' });
    observer.observe(button);
    return () => observer.disconnect();
  }, [hasMore, showMore]);

  return { visibleRows: files.slice(0, limit), hasMore, showMore, moreRef };
}

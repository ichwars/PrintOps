import { ChevronDown, ChevronRight } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { LibraryVersionDisclosureState } from './useLibraryVersionGroups';

export function LibraryVersionDisclosure({ group }: { group?: LibraryVersionDisclosureState }) {
  const { t } = useTranslation();
  if (!group) return null;
  const Icon = group.expanded ? ChevronDown : ChevronRight;
  return (
    <button
      type="button"
      aria-expanded={group.expanded}
      className="flex items-center gap-1 rounded px-1 text-xs text-bambu-green focus-visible:outline-2 focus-visible:outline-bambu-green"
      onClick={event => {
        event.stopPropagation();
        group.toggle();
      }}
    >
      <Icon aria-hidden="true" className="size-3" />
      {t('fileManager.variants.badge', { count: group.count })}
    </button>
  );
}

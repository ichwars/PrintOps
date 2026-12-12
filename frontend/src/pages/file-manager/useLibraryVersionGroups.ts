import { useEffect, useMemo, useState } from 'react';
import type { LibraryFileListItem } from '../../api/client';

export interface LibraryVersionDisclosureState {
  count: number;
  expanded: boolean;
  toggle: () => void;
}

export function useLibraryVersionGroups(files: LibraryFileListItem[], highlightedId: number | null) {
  const [open, setOpen] = useState<Set<number>>(() => new Set());
  const membersByGroup = useMemo(() => {
    const groups = new Map<number, LibraryFileListItem[]>();
    for (const file of files) {
      const group = file.variant_group_id;
      if (group == null) continue;
      const members = groups.get(group);
      if (members) members.push(file);
      else groups.set(group, [file]);
    }
    return groups;
  }, [files]);
  const highlightedGroup = highlightedId == null
    ? undefined
    : files.find(file => file.id === highlightedId)?.variant_group_id;

  useEffect(() => {
    if (highlightedGroup != null) {
      setOpen(current => current.has(highlightedGroup) ? current : new Set([...current, highlightedGroup]));
    }
  }, [highlightedGroup]);

  const groupedFiles = useMemo(() => files.flatMap(file => {
    const group = file.variant_group_id;
    if (group == null) return [file];
    const members = membersByGroup.get(group) ?? [file];
    if (members[0].id !== file.id) return [];
    return open.has(group) || highlightedGroup === group ? members : [file];
  }), [files, membersByGroup, open, highlightedGroup]);

  function disclosureFor(file: LibraryFileListItem): LibraryVersionDisclosureState | undefined {
    const group = file.variant_group_id;
    if (group == null) return;
    const members = membersByGroup.get(group);
    if (!members || members.length < 2 || members[0].id !== file.id) return;
    return {
      count: members.length,
      expanded: open.has(group) || highlightedGroup === group,
      toggle: () => setOpen(current => {
        const updated = new Set(current);
        if (!updated.delete(group)) updated.add(group);
        return updated;
      }),
    };
  }

  return { groupedFiles, disclosureFor };
}


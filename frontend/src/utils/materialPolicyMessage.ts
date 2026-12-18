export function materialPolicyMessage(reason: string | null | undefined, t: (key: string) => string) {
  if (reason === 'material_policy_restricted') return t('groups.materialAccess.restricted');
  if (reason === 'material_policy_unverified') return t('groups.materialAccess.unverified');
  if (reason?.includes('pinned_spool_unavailable')) return t('groups.materialAccess.pinnedSpoolUnavailable');
  return undefined;
}

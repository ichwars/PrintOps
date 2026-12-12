import { useState, useMemo } from 'react';
import { useParams, useNavigate } from 'react-router';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ArrowLeft, Save, Loader2, Search, Shield, AlertTriangle } from 'lucide-react';
import { api } from '../api/client';
import type { GroupCreate, GroupUpdate, Permission, PermissionCategory } from '../api/client';
import { Button } from '../components/Button';
import { Card } from '../components/Card';
import { dashboardStyles } from '../components/dashboardStyles';
import { useToast } from '../contexts/ToastContext';
import { useIsSidebarCompact } from '../hooks/useIsSidebarCompact';
import { Checkbox, ScrollArea, Switch, TextField } from '../components/ui';

export function GroupEditPage() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { t } = useTranslation();
  const { showToast } = useToast();
  const isSidebarCompact = useIsSidebarCompact();
  const isEditing = Boolean(id);

  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [permissions, setPermissions] = useState<Permission[]>([]);
  const [search, setSearch] = useState('');
  const [materialRestricted, setMaterialRestricted] = useState(false);
  const [materialTypes, setMaterialTypes] = useState('');
  const [materialEdited, setMaterialEdited] = useState(false);
  const [initialized, setInitialized] = useState(false);

  const { data: groupData, isLoading: groupLoading } = useQuery({
    queryKey: ['group', id],
    queryFn: () => api.getGroup(Number(id)),
    enabled: isEditing,
  });

  const { data: permissionsData, isLoading: permissionsLoading } = useQuery({
    queryKey: ['permissions'],
    queryFn: () => api.getPermissions(),
  });

  // Initialize form from fetched group data (once)
  if (isEditing && groupData && !initialized) {
    setName(groupData.name);
    setDescription(groupData.description || '');
    setPermissions(groupData.permissions);
    setMaterialRestricted(groupData.filament_type_allowlist != null);
    setMaterialTypes(groupData.filament_type_allowlist?.join(', ') ?? '');
    setInitialized(true);
  }

  const createMutation = useMutation({
    mutationFn: (data: GroupCreate) =>
      api.createGroup(data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['groups'] });
      queryClient.invalidateQueries({ queryKey: ['group'] });
      showToast(t('groups.toast.created'));
      navigate('/settings?tab=users');
    },
    onError: (error: Error) => {
      showToast(error.message, 'error');
    },
  });

  const updateMutation = useMutation({
    mutationFn: (data: GroupUpdate) =>
      api.updateGroup(Number(id), data),
    onSuccess: (updatedGroup) => {
      queryClient.invalidateQueries({ queryKey: ['groups'] });
      // Prime the single-group detail cache with the PATCH response body so
      // reopening the editor within the 60s default staleTime shows the
      // newly-saved permissions instead of the stale pre-update snapshot
      // (#1083). setQueryData alone is enough — we intentionally do NOT also
      // invalidate ['group', id] because that would trigger an immediate
      // background refetch that could race with / overwrite this primed value
      // in test environments where the GET handler is a static mock; in
      // production the server's GET would match this payload anyway.
      if (updatedGroup) {
        queryClient.setQueryData(['group', id], updatedGroup);
      }
      showToast(t('groups.toast.updated'));
      navigate('/settings?tab=users');
    },
    onError: (error: Error) => {
      showToast(error.message, 'error');
    },
  });

  const isSaving = createMutation.isPending || updateMutation.isPending;

  const handleSave = () => {
    if (!name.trim()) {
      showToast(t('groups.toast.enterGroupName'), 'error');
      return;
    }
    const filament_type_allowlist = materialRestricted
      ? materialTypes.split(',').map(material => material.trim()).filter(Boolean)
      : null;
    if (isEditing) {
      updateMutation.mutate({
        name: name !== groupData?.name ? name : undefined,
        description,
        permissions: groupData?.is_system ? undefined : permissions,
        filament_type_allowlist: materialEdited ? filament_type_allowlist : undefined,
      });
    } else {
      createMutation.mutate({
        name,
        description: description || undefined,
        permissions,
        filament_type_allowlist,
      });
    }
  };

  const togglePermission = (perm: Permission) => {
    setPermissions((prev) =>
      prev.includes(perm) ? prev.filter((p) => p !== perm) : [...prev, perm]
    );
  };

  const toggleCategoryPermissions = (category: PermissionCategory, checked: boolean) => {
    const categoryPerms = category.permissions.map((p) => p.value);
    setPermissions((prev) => {
      const otherPerms = prev.filter((p) => !categoryPerms.includes(p));
      return checked ? [...otherPerms, ...categoryPerms] : otherPerms;
    });
  };

  const isCategoryFullySelected = (category: PermissionCategory) =>
    category.permissions.every((p) => permissions.includes(p.value));

  const isCategoryPartiallySelected = (category: PermissionCategory) => {
    const count = category.permissions.filter((p) => permissions.includes(p.value)).length;
    return count > 0 && count < category.permissions.length;
  };

  const selectAll = () => {
    if (permissionsData) {
      setPermissions(permissionsData.all_permissions);
    }
  };

  const clearAll = () => {
    setPermissions([]);
  };

  const searchLower = search.toLowerCase();

  const filteredCategories = useMemo(() => {
    if (!permissionsData) return [];
    if (!searchLower) return permissionsData.categories;
    return permissionsData.categories
      .map((cat) => ({
        ...cat,
        permissions: cat.permissions.filter((p) =>
          p.label.toLowerCase().includes(searchLower)
        ),
      }))
      .filter((cat) => cat.permissions.length > 0);
  }, [permissionsData, searchLower]);

  const totalPermissions = permissionsData?.all_permissions.length ?? 0;

  if (groupLoading || permissionsLoading) {
    return (
      <div className="flex items-center justify-center py-16">
        <Loader2 className="w-8 h-8 text-bambu-green animate-spin" />
      </div>
    );
  }

  return (
    <div className={`flex min-h-0 flex-col ${isSidebarCompact ? 'h-[calc(100dvh-3.5rem)]' : 'h-dvh'}`}>
      <ScrollArea className="min-h-0 flex-1" scrollbar="thin">
      <div className={`${dashboardStyles.page} mx-auto max-w-5xl space-y-4`}>
      {/* Header */}
      <div className="flex items-center gap-3">
        <button
          onClick={() => navigate('/settings?tab=users')}
          aria-label={t('common.back')}
          className="p-2 rounded-lg hover:bg-bambu-dark-tertiary text-table-secondary hover:text-white transition-colors"
        >
          <ArrowLeft className="w-5 h-5" />
        </button>
        <h1 className={dashboardStyles.title}>
          {isEditing ? t('groups.editor.title') : t('groups.editor.createTitle')}
        </h1>
      </div>

      {/* System group warning */}
      {isEditing && groupData?.is_system && (
        <div className="flex items-center gap-3 px-4 py-3 rounded-lg bg-yellow-50 dark:bg-yellow-500/10 border border-yellow-300 dark:border-yellow-500/20 text-yellow-700 dark:text-yellow-400 text-sm">
          <AlertTriangle className="w-4 h-4 shrink-0" />
          {t('groups.form.systemGroupWarning')}
        </div>
      )}

      {/* Name + Description */}
      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        <div>
          <label className="block text-sm font-medium text-white mb-2">{t('groups.form.groupName')}</label>
          <TextField
            type="text"
            value={name}
            onChange={(e) => setName(e.target.value)}
            disabled={isEditing && groupData?.is_system}
            className="w-full px-4 py-3 bg-bambu-dark-secondary border border-bambu-dark-tertiary rounded-lg text-white placeholder-bambu-gray focus:outline-none focus:ring-2 focus:ring-bambu-green/50 focus:border-bambu-green transition-colors disabled:opacity-50"
            placeholder={t('groups.form.groupNamePlaceholder')}
          />
        </div>
        <div>
          <label className="block text-sm font-medium text-white mb-2">{t('groups.form.description')}</label>
          <TextField
            type="text"
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            className="w-full px-4 py-3 bg-bambu-dark-secondary border border-bambu-dark-tertiary rounded-lg text-white placeholder-bambu-gray focus:outline-none focus:ring-2 focus:ring-bambu-green/50 focus:border-bambu-green transition-colors"
            placeholder={t('groups.form.descriptionPlaceholder')}
          />
        </div>
      </div>

      <fieldset className="space-y-3 rounded-lg border border-bambu-dark-tertiary p-4">
        <legend className="px-1 text-sm font-medium text-white">{t('groups.materialAccess.title')}</legend>
        <p className="text-sm text-table-secondary">{t('groups.materialAccess.scope')}</p>
        <Switch
          label={t('groups.materialAccess.restrict')}
          checked={materialRestricted}
          onCheckedChange={(checked) => { setMaterialRestricted(checked); setMaterialEdited(true); }}
        />
        {materialRestricted && (
          <TextField
            label={t('groups.materialAccess.allowed')}
            helperText={t('groups.materialAccess.help')}
            value={materialTypes}
            onChange={(event) => { setMaterialTypes(event.target.value); setMaterialEdited(true); }}
          />
        )}
      </fieldset>

      {/* Toolbar */}
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="text-sm text-table-secondary">
            {t('groups.editor.permissionsSelected', { count: permissions.length })} / {totalPermissions}
          </span>
          <Button size="sm" variant="ghost" onClick={selectAll} disabled={groupData?.is_system}>
            {t('groups.editor.selectAll')}
          </Button>
          <Button size="sm" variant="ghost" onClick={clearAll} disabled={groupData?.is_system}>
            {t('groups.editor.clearAll')}
          </Button>
        </div>
        <div className="relative">
          <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-table-secondary" />
          <TextField
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={t('groups.editor.search')}
            className="pl-9 pr-4 py-2 text-sm bg-bambu-dark-secondary border border-bambu-dark-tertiary rounded-lg text-white placeholder-bambu-gray focus:outline-none focus:ring-2 focus:ring-bambu-green/50 focus:border-bambu-green transition-colors w-64"
          />
        </div>
      </div>

      {/* Permission grid */}
      {filteredCategories.length === 0 ? (
        <div className="text-center py-12 text-table-secondary">
          {t('groups.editor.noResults')}
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {filteredCategories.map((category) => {
            // Use the full (unfiltered) category for selection logic
            const fullCategory = permissionsData!.categories.find((c) => c.name === category.name)!;
            const selectedCount = fullCategory.permissions.filter((p) => permissions.includes(p.value)).length;
            const totalCount = fullCategory.permissions.length;
            const fullySelected = isCategoryFullySelected(fullCategory);
            const partiallySelected = isCategoryPartiallySelected(fullCategory);

            return (
              <Card key={category.name}>
                <div className={`${dashboardStyles.cardHeader} flex items-center justify-between gap-2 rounded-t-xl`}>
                  <div className="flex items-center gap-3">
                    <Checkbox
                      disabled={groupData?.is_system}
                      checked={fullySelected}
                      indeterminate={partiallySelected}
                      ariaLabel={category.name}
                      onCheckedChange={(checked) => toggleCategoryPermissions(fullCategory, checked)}
                    />
                    <Shield className="w-4 h-4 text-table-secondary shrink-0" />
                    <span className="text-white font-medium text-sm">{category.name}</span>
                  </div>
                  <span className="text-xs text-table-secondary tabular-nums">
                    {selectedCount}/{totalCount}
                  </span>
                </div>
                <div className="p-3 space-y-1">
                  {category.permissions.map((perm) => (
                    <label
                      key={perm.value}
                      className="flex items-center gap-3 px-2 py-1.5 rounded hover:bg-bambu-dark-secondary cursor-pointer"
                    >
                      <Checkbox
                        disabled={groupData?.is_system}
                        checked={permissions.includes(perm.value)}
                        onChange={() => togglePermission(perm.value)}
                      />
                      <span className="flex flex-col">
                        <span className="text-sm text-white">{perm.label}</span>
                        {perm.value === 'websocket:connect' && (
                          <span className="text-xs text-table-secondary">
                            {t('groups.editor.websocketHint')}
                          </span>
                        )}
                      </span>
                    </label>
                  ))}
                </div>
              </Card>
            );
          })}
        </div>
      )}

      </div>
      </ScrollArea>
      <div className="flex shrink-0 flex-wrap items-center justify-end gap-3 border-t border-bambu-dark-tertiary bg-bambu-dark-secondary px-4 py-3 sm:px-6">
        <Button variant="secondary" onClick={() => navigate('/settings?tab=users')}>
          {t('common.cancel')}
        </Button>
        <Button className="text-black!" onClick={handleSave} disabled={isSaving || !name.trim()}>
          {isSaving ? (
            <>
              <Loader2 className="w-4 h-4 animate-spin" />
              {t('common.saving')}
            </>
          ) : (
            <>
              <Save className="w-4 h-4" />
              {t('common.save')}
            </>
          )}
        </Button>
      </div>
    </div>
  );
}

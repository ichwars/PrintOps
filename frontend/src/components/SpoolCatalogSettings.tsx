import {
  tableBodyRowClass, tableFrameClass, tableHeaderCellCompactClass, tableHeaderClass,
  tableHeaderRowClass, tableStickyActionCellClass, tableStickyActionHeaderClass,
} from './ui/tableStyles';
import { TablePagination } from '../components/ui/TablePagination';
import { setPageSelection, useTablePagination } from '../hooks/useTablePagination';
import { Button, Checkbox, NumberField, TextField , FileInput} from './ui';
import { useState, useEffect, useCallback, useRef } from 'react';
import { useTranslation } from 'react-i18next';
import { Database, Plus, Trash2, RotateCcw, Loader2, Check, X, Search, Download, Upload } from 'lucide-react';
import { api } from '../api/client';
import type { SpoolCatalogEntry } from '../api/client';
import { useToast } from '../contexts/ToastContext';
import { Card, CardHeader, CardContent } from './Card';
import { ConfirmModal } from './ConfirmModal';
import { useActionFeedback } from '../hooks/useActionFeedback';
import { CatalogActionStatus, CatalogRowControls } from './catalogRowControls';
import { useCatalogRowFocus } from '../hooks/useCatalogRowFocus';

export function SpoolCatalogSettings() {
  const { t } = useTranslation();
  const { showToast } = useToast();
  const feedback = useActionFeedback();
  const [deleting, setDeleting] = useState(false);
  const [catalog, setCatalog] = useState<SpoolCatalogEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [search, setSearch] = useState('');
  const fileInputRef = useRef<HTMLInputElement>(null);

  // Add/Edit form state
  const [showAddForm, setShowAddForm] = useState(false);
  const [editingId, setEditingId] = useState<number | null>(null);
  const [formName, setFormName] = useState('');
  const [formWeight, setFormWeight] = useState('');
  const [saving, setSaving] = useState(false);

  // Selection state
  const [selectedIds, setSelectedIds] = useState<Set<number>>(new Set());
  const [showBulkDeleteConfirm, setShowBulkDeleteConfirm] = useState(false);

  // Confirmation modals
  const [deleteEntry, setDeleteEntry] = useState<SpoolCatalogEntry | null>(null);
  const [showResetConfirm, setShowResetConfirm] = useState(false);

  const loadCatalog = useCallback(async () => {
    try {
      const entries = await api.getSpoolCatalog();
      setCatalog(entries);
    } catch (err) {
      console.error('SpoolCatalogSettings.loadCatalog failed:', err);
      showToast(t('settings.catalog.loadFailed'), 'error');
    } finally {
      setLoading(false);
    }
  }, [showToast, t]);

  useEffect(() => {
    loadCatalog();
  }, [loadCatalog]);

  const filterCatalog = (entries: SpoolCatalogEntry[]) => entries.filter(entry =>
    entry.name.toLowerCase().includes(search.toLowerCase())
  );

  const filteredCatalog = filterCatalog(catalog);
  const pagination = useTablePagination(filteredCatalog, JSON.stringify([search]), 15);
  const focus = useCatalogRowFocus(filteredCatalog, pagination.footer);
  const handleAdd = async () => {
    if (!formName.trim() || !formWeight) {
      showToast(t('settings.catalog.nameWeightRequired'), 'error');
      return;
    }
    setSaving(true);
    try {
      const entry = await api.addCatalogEntry({ name: formName.trim(), weight: parseInt(formWeight) });
      setCatalog(prev => [...prev, entry].sort((a, b) => a.name.localeCompare(b.name)));
      setShowAddForm(false);
      setFormName('');
      setFormWeight('');
      showToast(t('settings.catalog.entryAdded'), 'success');
    } catch (err) {
      console.error('SpoolCatalogSettings.handleAdd failed:', err);
      showToast(t('settings.catalog.addFailed'), 'error');
    } finally {
      setSaving(false);
    }
  };

  const startEdit = (entry: SpoolCatalogEntry) => {
    setEditingId(entry.id);
    setFormName(entry.name);
    setFormWeight(entry.weight.toString());
  };

  const cancelEdit = () => {
    if (editingId !== null) focus.pending.current = { action: 'edit', id: editingId };
    setEditingId(null);
    setFormName('');
    setFormWeight('');
  };

  const handleUpdate = async (id: number) => {
    if (!formName.trim() || !formWeight) {
      showToast(t('settings.catalog.nameWeightRequired'), 'error');
      return;
    }
    setSaving(true);
    try {
      const updated = await api.updateCatalogEntry(id, { name: formName.trim(), weight: parseInt(formWeight) });
      setCatalog(current => current.map(e => e.id === id ? updated : e).sort((a, b) => a.name.localeCompare(b.name)));
      focus.pending.current = { action: 'edit', id };
      setEditingId(null);
      setFormName('');
      setFormWeight('');
      feedback.report(`${t('settings.catalog.entryUpdated')} · ${updated.name}`);
    } catch (err) {
      console.error('SpoolCatalogSettings.handleUpdate failed:', err);
      showToast(t('settings.catalog.updateFailed'), 'error');
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async () => {
    if (!deleteEntry || deleting) return;
    setDeleting(true);
    try {
      await api.deleteCatalogEntry(deleteEntry.id);
      const index = filteredCatalog.findIndex(entry => entry.id === deleteEntry.id);
      const next = filteredCatalog.filter(entry => entry.id !== deleteEntry.id);
      const target = (next[index] ?? next[index - 1])?.id;
      focus.pending.current = { action: 'delete', id: target };
      setCatalog(prev => prev.filter(entry => entry.id !== deleteEntry.id));
      feedback.report(`${t('settings.catalog.entryDeleted')} · ${deleteEntry.name}`);
    } catch (err) {
      console.error('SpoolCatalogSettings.handleDelete failed:', err);
      showToast(t('settings.catalog.deleteFailed'), 'error');
    } finally {
      setDeleting(false);
      setDeleteEntry(null);
    }
  };

  const handleReset = async () => {
    setShowResetConfirm(false);
    setLoading(true);
    try {
      await api.resetSpoolCatalog();
      await loadCatalog();
      showToast(t('settings.catalog.resetSuccess'), 'success');
    } catch (err) {
      console.error('SpoolCatalogSettings.handleReset failed:', err);
      showToast(t('settings.catalog.resetFailed'), 'error');
      setLoading(false);
    }
  };

  const toggleSelect = (id: number) => {
    setSelectedIds(prev => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const visibleIds = pagination.rows.map(entry => entry.id);
  const visibleSelection = visibleIds.filter(id => selectedIds.has(id)).length;
  const allVisibleSelected = visibleIds.length > 0 && visibleSelection === visibleIds.length;
  const toggleSelectAll = () => setSelectedIds(previous => setPageSelection(previous, visibleIds, !allVisibleSelected));

  const handleBulkDelete = async () => {
    setShowBulkDeleteConfirm(false);
    if (selectedIds.size === 0) return;
    try {
      const result = await api.bulkDeleteCatalogEntries([...selectedIds]);
      setCatalog(prev => prev.filter(e => !selectedIds.has(e.id)));
      setSelectedIds(new Set());
      showToast(t('settings.catalog.bulkDeleted', { count: result.deleted }), 'success');
    } catch (err) {
      console.error('SpoolCatalogSettings.handleBulkDelete failed:', err);
      showToast(t('settings.catalog.bulkDeleteFailed'), 'error');
    }
  };

  const handleExport = () => {
    const exportData = catalog.map(({ name, weight }) => ({ name, weight }));
    const blob = new Blob([JSON.stringify(exportData, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'spool-catalog.json';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
    showToast(t('settings.catalog.exported', { count: catalog.length }), 'success');
  };

  const handleImport = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const text = await file.text();
      const data = JSON.parse(text) as Array<{ name: string; weight: number }>;
      if (!Array.isArray(data)) throw new Error('Invalid format');

      let added = 0;
      let skipped = 0;
      for (const item of data) {
        if (!item.name || typeof item.weight !== 'number') { skipped++; continue; }
        const exists = catalog.some(c => c.name.toLowerCase() === item.name.toLowerCase());
        if (exists) { skipped++; continue; }
        try {
          const entry = await api.addCatalogEntry({ name: item.name, weight: item.weight });
          setCatalog(prev => [...prev, entry].sort((a, b) => a.name.localeCompare(b.name)));
          added++;
        } catch (err) {
          console.error('SpoolCatalogSettings import item failed:', err);
          skipped++;
        }
      }
      showToast(t('settings.catalog.imported', { added, skipped }), 'success');
    } catch (err) {
      console.error('SpoolCatalogSettings.handleImport failed:', err);
      showToast(t('settings.catalog.importFailed'), 'error');
    }
    if (fileInputRef.current) fileInputRef.current.value = '';
  };

  return (
    <Card id="card-spool-catalog" ref={focus.panel} className="flex min-w-0 flex-col">
      <CardHeader>
        <div className="flex items-center gap-2 mb-3">
          <Database className="w-5 h-5 text-table-secondary" />
          <h2 className="text-lg font-semibold text-white">
            {t('settings.catalog.spoolCatalog')}
          </h2>
          <span className="text-sm text-table-secondary">({catalog.length})</span>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <Button variant="unstyled"
            onClick={handleExport}
            className="px-3 py-1.5 text-sm bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-table-secondary hover:text-white transition-colors flex items-center gap-1.5"
            title={t('settings.catalog.exportTooltip')}
          >
            <Download className="w-4 h-4" />
            <span className="hidden sm:inline">{t('common.export')}</span>
          </Button>
          <Button variant="unstyled"
            onClick={() => fileInputRef.current?.click()}
            className="px-3 py-1.5 text-sm bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-table-secondary hover:text-white transition-colors flex items-center gap-1.5"
            title={t('settings.catalog.importTooltip')}
          >
            <Upload className="w-4 h-4" />
            <span className="hidden sm:inline">{t('common.import')}</span>
          </Button>
          <FileInput ref={fileInputRef} accept=".json" className="hidden" onChange={handleImport} />
          <Button variant="unstyled"
            onClick={() => setShowResetConfirm(true)}
            className="px-3 py-1.5 text-sm bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-table-secondary hover:text-white transition-colors flex items-center gap-1.5"
            title={t('settings.catalog.resetTooltip')}
          >
            <RotateCcw className="w-4 h-4" />
            <span className="hidden sm:inline">{t('common.reset')}</span>
          </Button>
          <Button variant="unstyled"
            ref={focus.addButton}
            onClick={() => setShowAddForm(true)}
            className="px-3 py-1.5 text-sm bg-bambu-green text-black! rounded-lg hover:bg-bambu-green/80 transition-colors flex items-center gap-1.5"
          >
            <Plus className="w-4 h-4" />
            <span className="hidden sm:inline">{t('common.add')}</span>
          </Button>
        </div>

        {selectedIds.size > 0 && (
          <div className="flex items-center gap-2 mt-2 px-3 py-2 bg-red-50 dark:bg-red-500/10 border border-red-300 dark:border-red-500/30 rounded-lg">
            <span className="text-sm text-red-700 dark:text-red-400">
              {t('settings.catalog.selectedCount', { count: selectedIds.size })}
            </span>
            <Button variant="unstyled"
              onClick={() => setShowBulkDeleteConfirm(true)}
              className="ml-auto px-3 py-1.5 text-sm bg-red-500 text-white rounded-lg hover:bg-red-600 transition-colors flex items-center gap-1.5"
            >
              <Trash2 className="w-4 h-4" />
              {t('settings.catalog.deleteSelected')}
            </Button>
            <Button variant="unstyled"
              onClick={() => setSelectedIds(new Set())}
              className="px-3 py-1.5 text-sm text-table-secondary hover:text-white transition-colors"
            >
              {t('common.cancel')}
            </Button>
          </div>
        )}
      </CardHeader>

      <CardContent className="flex min-w-0 flex-1 flex-col gap-4">
        <p className="text-sm text-table-secondary">
          {t('settings.catalog.spoolCatalogDescription')}
        </p>

        <div className="relative">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-table-secondary" />
          <TextField
            type="text"
            className="w-full pl-10 pr-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white placeholder-bambu-gray focus:border-bambu-green focus:outline-none"
            placeholder={t('settings.catalog.searchCatalog')}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>

        {showAddForm && (
          <div className="p-4 bg-bambu-dark rounded-lg border border-bambu-dark-tertiary">
            <h3 className="text-sm font-medium text-white mb-3">{t('settings.catalog.addNewEntry')}</h3>
            <div className="flex gap-2 items-center">
              <div className="flex-1 min-w-0">
                <TextField
                  type="text"
                  className="w-full px-3 py-2 bg-bambu-dark-secondary border border-bambu-dark-tertiary rounded-lg text-white placeholder-bambu-gray focus:border-bambu-green focus:outline-none"
                  placeholder={t('settings.catalog.namePlaceholder')}
                  value={formName}
                  onChange={(e) => setFormName(e.target.value)}
                />
              </div>
              <NumberField
                className="w-20 px-3 py-2 bg-bambu-dark-secondary border border-bambu-dark-tertiary rounded-lg text-white text-center focus:border-bambu-green focus:outline-none"
                placeholder="g"
                value={formWeight}
                onChange={(e) => setFormWeight(e.target.value)}
              />
              <span className="text-table-secondary shrink-0">g</span>
              <Button variant="unstyled"
                onClick={handleAdd}
                disabled={saving}
                className="px-3 py-2 bg-bambu-green text-black! rounded-lg hover:bg-bambu-green/80 flex items-center gap-1 shrink-0"
              >
                {saving ? <Loader2 className="w-4 h-4 animate-spin" /> : <Check className="w-4 h-4" />}
                {t('common.add')}
              </Button>
              <Button variant="unstyled"
                onClick={() => { setShowAddForm(false); setFormName(''); setFormWeight(''); }}
                className="p-2 rounded-lg text-table-secondary hover:text-white hover:bg-bambu-dark-tertiary"
              >
                <X className="w-4 h-4" />
              </Button>
            </div>
          </div>
        )}

        {loading ? (
          <div className="flex items-center justify-center py-8 text-table-secondary">
            <Loader2 className="w-5 h-5 animate-spin mr-2" />
            {t('common.loading')}
          </div>
        ) : (
          <div className={`${tableFrameClass} flex flex-1 flex-col`}>
            <div className="max-h-[600px] flex-1 overflow-auto">
              <table className="w-full text-sm">
                <thead className="sticky top-0 z-20 bg-bambu-dark-secondary">
                  <tr className={`${tableHeaderClass} ${tableHeaderRowClass}`}>
                    <th className="px-2 py-2 w-10">
                      <Checkbox
                        ariaLabel={t('common.selectAll')}
                        checked={allVisibleSelected}
                        indeterminate={visibleSelection > 0 && !allVisibleSelected}
                        onChange={toggleSelectAll}
                        className="w-4 h-4 accent-bambu-green cursor-pointer"
                      />
                    </th>
                    <th scope="col" className={tableHeaderCellCompactClass}>{t('common.name')}</th>
                    <th scope="col" className={`${tableHeaderCellCompactClass} w-24 text-center`}>{t('settings.catalog.weight')}</th>
                    <th scope="col" className={`${tableHeaderCellCompactClass} w-20 text-center`}>{t('settings.catalog.type')}</th>
                    <th className={tableStickyActionHeaderClass} />
                  </tr>
                </thead>
                <tbody>
                  {filteredCatalog.length === 0 ? (
                    <tr>
                      <td colSpan={5} className="px-4 py-8 text-center text-table-secondary">
                        {search ? t('settings.catalog.noMatch') : t('settings.catalog.empty')}
                      </td>
                    </tr>
                  ) : (
                    pagination.rows.map(entry => (
                      <tr key={entry.id} className={`${tableBodyRowClass} ${selectedIds.has(entry.id) ? 'bg-bambu-dark' : ''}`}>
                        {editingId === entry.id ? (
                          <>
                            <td className="px-2 py-2">
                              <Checkbox
                                checked={selectedIds.has(entry.id)}
                                onChange={() => toggleSelect(entry.id)}
                                className="w-4 h-4 accent-bambu-green cursor-pointer"
                              />
                            </td>
                            <td className="px-4 py-2">
                              <TextField
                                type="text"
                                className="w-full px-2 py-1 bg-bambu-dark-secondary border border-bambu-dark-tertiary rounded text-white focus:border-bambu-green focus:outline-none"
                                ref={focus.editInput}
                                value={formName}
                                onChange={(e) => setFormName(e.target.value)}
                              />
                            </td>
                            <td className="px-4 py-2">
                              <NumberField
                                className="w-full px-2 py-1 bg-bambu-dark-secondary border border-bambu-dark-tertiary rounded text-white text-center focus:border-bambu-green focus:outline-none"
                                value={formWeight}
                                onChange={(e) => setFormWeight(e.target.value)}
                              />
                            </td>
                            <td className="px-4 py-2 text-center">
                              <span className="text-xs text-table-secondary">-</span>
                            </td>
                            <td className={tableStickyActionCellClass}>
                              <div className="flex justify-end gap-1">
                                <Button variant="unstyled"
                                  aria-label={t('common.save')}
                                  onClick={() => handleUpdate(entry.id)}
                                  disabled={saving}
                                  className="p-1.5 rounded hover:bg-green-500/20 text-green-700 dark:text-green-400"
                                >
                                  {saving ? <Loader2 className="w-4 h-4 animate-spin" /> : <Check className="w-4 h-4" />}
                                </Button>
                                <Button variant="unstyled" aria-label={t('common.cancel')} onClick={cancelEdit} disabled={saving} className="p-1.5 rounded hover:bg-bambu-dark-tertiary text-table-secondary">
                                  <X className="w-4 h-4" />
                                </Button>
                              </div>
                            </td>
                          </>
                        ) : (
                          <>
                            <td className="px-2 py-2">
                              <Checkbox
                                checked={selectedIds.has(entry.id)}
                                onChange={() => toggleSelect(entry.id)}
                                className="w-4 h-4 accent-bambu-green cursor-pointer"
                              />
                            </td>
                            <td className="px-4 py-2 text-white">{entry.name}</td>
                            <td className="px-4 py-2 text-center font-mono text-white">{entry.weight}g</td>
                            <td className="px-4 py-2 text-center">
                              {entry.is_default ? (
                                <span className="text-xs px-2 py-0.5 rounded border border-bambu-dark-tertiary bg-bambu-dark text-table-secondary">
                                  {t('settings.catalog.default')}
                                </span>
                              ) : (
                                <span className="text-xs px-2 py-0.5 rounded bg-bambu-green/15 text-accent-foreground">
                                  {t('settings.catalog.custom')}
                                </span>
                              )}
                            </td>
                            <td className={tableStickyActionCellClass}>
                              <CatalogRowControls
                                id={entry.id}
                                subject={entry.name}
                                onEdit={() => startEdit(entry)}
                                onDelete={() => setDeleteEntry(entry)}
                              />
                            </td>
                          </>
                        )}
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
            <div className="mt-auto"><TablePagination {...pagination.footer} /></div>
          </div>
        )}
        <CatalogActionStatus message={feedback.message} announcement={feedback.announcement} />
      </CardContent>

      {deleteEntry && (
        <ConfirmModal
          title={t('settings.catalog.deleteEntry')}
          message={t('settings.catalog.deleteConfirm', { name: deleteEntry.name })}
          confirmText={t('common.delete')}
          variant="danger"
          isLoading={deleting}
          onConfirm={handleDelete}
          onCancel={() => setDeleteEntry(null)}
        />
      )}

      {showBulkDeleteConfirm && (
        <ConfirmModal
          title={t('settings.catalog.deleteSelected')}
          message={t('settings.catalog.bulkDeleteConfirm', { count: selectedIds.size })}
          confirmText={t('common.delete')}
          variant="danger"
          onConfirm={handleBulkDelete}
          onCancel={() => setShowBulkDeleteConfirm(false)}
        />
      )}

      {showResetConfirm && (
        <ConfirmModal
          title={t('settings.catalog.resetCatalog')}
          message={t('settings.catalog.resetConfirm')}
          confirmText={t('common.reset')}
          variant="danger"
          onConfirm={handleReset}
          onCancel={() => setShowResetConfirm(false)}
        />
      )}
    </Card>
  );
}

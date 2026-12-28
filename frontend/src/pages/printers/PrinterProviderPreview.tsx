import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ApiError, getAuthSessionId } from '../../api/client/core';
import { previewProviderNames, printerOverviewKey, printerPreviews, rawGcodeTargetsKey, type PreviewCamera, type PreviewPrinter, type PreviewProvider, type RawGcodeApproval, type RawGcodeFileType } from '../../api/client/printer-previews';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { printerCostsKey } from '../../api/client/printers-files';
import { PrinterModelSearch } from '../../components/PrinterModelFields';
import { Info, Pencil, RotateCw, Stethoscope, Trash2 } from 'lucide-react';
import { useToast } from '../../contexts/ToastContext';
import { PrinterCardScaledContent } from './PrinterCardTextScale';
import { PrinterCardFooter, PrinterCardMenu, PrinterCardModelImage, PrinterCardProgress } from './printer-card-shared';
import { HeaterTemperatureReadings, HeaterThermometer, PrinterConnectionIndicator } from './printer-card-visuals';
import type { ViewMode } from './types';
import { PrinterCardJobPanel, PrinterCardSectionTitle } from './PrinterCardJobPanel';
import { printerCardSizes } from './printer-card-constants';
import { ConfirmModal } from '../../components/ConfirmModal';
import { Checkbox, Modal, NumberField, Select, TextField } from '../../components/ui';

function PreviewSnapshot({ printerId }: { printerId: number }) {
  const { t } = useTranslation();
  const [revision, setRevision] = useState(0);
  const [image, setImage] = useState<{ revision: number; url: string | null }>();
  const current = image?.revision === revision ? image : undefined;
  const sessionId = getAuthSessionId();

  useEffect(() => {
    const controller = new AbortController();
    let url: string | undefined;
    void printerPreviews.snapshot(printerId, controller.signal).then((blob) => {
      if (controller.signal.aborted) return;
      url = URL.createObjectURL(blob);
      setImage({ revision, url });
    }).catch(() => {
      if (!controller.signal.aborted) setImage({ revision, url: null });
    });
    return () => {
      controller.abort();
      if (url) URL.revokeObjectURL(url);
    };
  }, [printerId, revision, sessionId]);

  return (
    <div className="space-y-2">
      {current?.url && <img src={current.url} alt={t('camera.snapshot')} className="w-full rounded-lg" />}
      {current?.url === null && <p role="alert" className="text-sm text-red-500">{t('camera.cameraUnavailable')}</p>}
      {!current && <p role="status" className="text-sm text-bambu-gray">{t('camera.capturingSnapshot')}</p>}
      <Button size="sm" variant="secondary" disabled={!current} onClick={() => setRevision((value) => value + 1)}>
        {t('camera.refreshSnapshot')}
      </Button>
    </div>
  );
}

function PreviewCard({ printer, canViewCamera, menu, cardSize, viewMode, onOpenCompactCard }: {
  printer: PreviewPrinter;
  canViewCamera: boolean;
  menu: ReactNode;
  cardSize: number;
  viewMode: ViewMode;
  onOpenCompactCard?: (id: number) => void;
}) {
  const { t, i18n } = useTranslation();
  const [cameraOpen, setCameraOpen] = useState(false);
  const showCamera = canViewCamera && printer.has_camera;
  const { status, provider } = printer;
  const prefix = `${provider}Preview`;
  const data = status.observation;
  const connected = status.freshness === 'connecting' ? undefined : status.freshness !== 'offline';
  const compact = viewMode === 'compact';
  const sizes = printerCardSizes(cardSize);
  const activity = status.freshness !== 'fresh' || !data
    ? t(`moonrakerPreview.${status.freshness}`)
    : t(provider !== 'moonraker' && data.activity === 'not_ready' ? `${prefix}.not_ready` : `moonrakerPreview.${data.activity}`);
  const progress = data?.progress ?? 0;
  const hasProgress = data?.progress != null;
  const paused = data?.activity === 'paused';
  const drilldown = compact && onOpenCompactCard ? () => onOpenCompactCard(printer.id) : undefined;
  const temperature = [
    { key: 'nozzle', color: 'text-orange-400', actual: data?.nozzle_temperature },
    { key: 'bed', color: 'text-blue-400', actual: data?.bed_temperature },
  ];

  return (
    <Card id={`printer-card-${printer.id}`} className={`relative flex h-full flex-col ${drilldown ? 'cursor-pointer' : ''}`}
      role={drilldown ? 'button' : undefined} tabIndex={drilldown ? 0 : undefined}
      aria-label={drilldown ? printer.name : undefined} onClick={drilldown}
      onKeyDown={drilldown ? (event) => {
        if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); drilldown(); }
      } : undefined}>
      <PrinterCardScaledContent className={`${cardSize >= 3 ? 'p-5' : ''} flex flex-1 flex-col`}>
        <div className={sizes.spacing}>
          <div className="flex items-start justify-between gap-2">
            <div className="flex min-w-0 flex-1 items-center gap-3">
              <PrinterCardModelImage bambu={false} model={printer.model} className={sizes.image} />
              <div className="min-w-0 flex-1">
                <div className="flex min-w-0 items-center gap-2">
                  <h3 className={`font-semibold text-white ${sizes.title}`}>{printer.name}</h3>
                  {compact && <PrinterConnectionIndicator connected={connected} failed={Boolean(status.error)} compact />}
                </div>
                <p className="truncate text-sm text-bambu-gray">
                  {printer.model ? `${printer.model} · ` : ''}{previewProviderNames[provider]}
                </p>
              </div>
            </div>

          </div>
          {!compact && <div className="mt-2 flex flex-wrap items-center gap-2">
            <PrinterConnectionIndicator connected={connected} failed={Boolean(status.error)} />
          </div>}
        </div>

        {compact ? (
          <PrinterCardProgress compact progress={progress} active={hasProgress} paused={paused}
            problem={data?.activity === 'error'} />
        ) : (
          <>
            <PrinterCardSectionTitle>{t('printers.status.title')}</PrinterCardSectionTitle>
            <PrinterCardJobPanel activity={activity} printName={data?.filename} progress={progress}
              active={hasProgress} paused={paused}
              metadata={status.observed_at && new Date(status.observed_at).toLocaleTimeString(i18n.language)} />
            {data && <div className="mt-2 flex flex-wrap items-stretch gap-1.5">
              {temperature.map(({ key, color, actual }) => <div key={key}
                className="flex flex-1 flex-col items-center justify-center rounded-lg bg-bambu-dark px-2 py-1.5 text-center">
                <HeaterThermometer className="mb-0.5 h-3.5 w-3.5" color={color} isHeating={false} />
                <p className="text-[9px] text-bambu-gray">{t(`printers.temperatures.${key}`)}</p>
                <HeaterTemperatureReadings actual={actual ?? undefined} />
              </div>)}
            </div>}
            {status.error && <p role="alert" className="mt-2 text-sm text-status-error">{t(`${prefix}.errors.${status.error}`, {
              defaultValue: t('moonrakerPreview.errors.generic'),
            })}</p>}
            {showCamera && cameraOpen && <div className="mt-2">
              <PreviewSnapshot key={getAuthSessionId()} printerId={printer.id} />
            </div>}
            <div className="mt-auto">
              <PrinterCardFooter menu={menu}>
                {showCamera && <Button size="sm" variant="secondary" aria-expanded={cameraOpen}
                  onClick={() => setCameraOpen((open) => !open)}>
                  {t(cameraOpen ? 'common.close' : 'camera.snapshot')}
                </Button>}
              </PrinterCardFooter>
            </div>
          </>
        )}
      </PrinterCardScaledContent>
    </Card>
  );
}

export function PreviewForm({ provider, printer, onClose, onSaved, onBusyChange }: {
  provider: PreviewProvider;
  printer: PreviewPrinter | null;
  onClose: () => void;
  onSaved: (updated: PreviewPrinter) => void;
  onBusyChange?: (busy: boolean) => void;
}) {
  const { t } = useTranslation();
  const prefix = `${provider}Preview`;
  const requiresKey = provider !== 'moonraker';
  const queryClient = useQueryClient();
  const [name, setName] = useState(printer?.name ?? '');
  const [model, setModel] = useState(printer?.model ?? '');
  const [location, setLocation] = useState(printer?.location ?? '');
  const [url, setUrl] = useState(printer?.url ?? '');
  const [key, setKey] = useState('');
  const [clearKey, setClearKey] = useState(false);
  const [cameraUrl, setCameraUrl] = useState(printer?.camera?.url ?? '');
  const [cameraKind, setCameraKind] = useState<PreviewCamera['kind']>(printer?.camera?.kind ?? 'snapshot');
  const camera = cameraUrl.trim() ? { url: cameraUrl.trim(), kind: cameraKind } : null;
  const cameraChanged = camera?.url !== printer?.camera?.url || camera?.kind !== printer?.camera?.kind;
  const urlChanged = url.trim() !== printer?.url;
  const connection = { url: url.trim(), ...(key ? { api_key: key } : {}) };
  const enrollment = { ...connection, ...(requiresKey && { provider }) };
  const needsKey = requiresKey && (!printer?.has_api_key || urlChanged);
  const save = useMutation({
    mutationFn: () => {
      const details = { name: name.trim(), model: model.trim() || null, location: location.trim() || null };
      if (!printer) return printerPreviews.create({ ...details, ...enrollment, ...(camera && { camera }) });
      return printerPreviews.update(printer.id, {
        ...details,
        url: connection.url,
        ...(cameraChanged && { camera }),
        ...(clearKey ? { api_key: null } : key ? { api_key: key } : {}),
      });
    },
    onSuccess: (updated) => {
      void queryClient.invalidateQueries({ queryKey: printerCostsKey });
      onSaved(updated);
    },
  });
  const test = useMutation({ mutationFn: () => printerPreviews.test(enrollment) });
  const pending = save.isPending || test.isPending;
  useEffect(() => { onBusyChange?.(pending); }, [onBusyChange, pending]);
  const error = save.error ?? test.error;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    test.reset();
    save.mutate();
  }

  return (
    <form onSubmit={submit} className="space-y-3">
      <TextField label={t('printers.name')} value={name} onValueChange={setName} maxLength={100} required />
      <PrinterModelSearch label={t('printers.modal.modelOptional')} value={model} onChange={setModel} provider={provider} disabled={pending} />
      <TextField label={t('printers.modal.locationGroup')} value={location} onValueChange={setLocation} maxLength={100} />
      <TextField label={t(`${prefix}.url`)} value={url} onValueChange={(value) => { setUrl(value); test.reset(); }} type="url" required />
      <TextField
        label={t(`${prefix}.key`)}
        value={key}
        onValueChange={(value) => { setKey(value); setClearKey(false); test.reset(); }}
        type="password"
        autoComplete="new-password"
        required={needsKey}
      />
      {!requiresKey && printer?.has_api_key && !key && (
        <Checkbox
          checked={clearKey}
          onCheckedChange={(checked) => { setClearKey(checked); test.reset(); }}
          label={t('moonrakerPreview.clearKey')}
          disabled={pending}
        />
      )}
      <TextField label={t('moonrakerPreview.cameraUrl')} value={cameraUrl} maxLength={500} type="url"
        onChange={(event) => setCameraUrl(event.target.value)} />
      {cameraUrl.trim() && (
        <Select<PreviewCamera['kind']> label={t('moonrakerPreview.cameraType')} value={cameraKind}
          onValueChange={setCameraKind} options={[
            { value: 'snapshot', label: t('settings.cameraTypeSnapshot') },
            { value: 'mjpeg', label: t('settings.cameraTypeMjpeg') },
          ]} />
      )}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={pending || !name.trim() || !url.trim() || (needsKey && !key)}>{t(printer ? 'common.save' : 'printers.addPrinter')}</Button>
        <Button
          type="button"
          variant="secondary"
          disabled={pending || !url.trim() || (requiresKey && !key) || Boolean(printer?.has_api_key && !urlChanged && !key && !clearKey)}
          onClick={() => { save.reset(); test.mutate(); }}
        >
          {t('moonrakerPreview.test')}
        </Button>
        <Button type="button" variant="ghost" disabled={pending} onClick={onClose}>{t('common.cancel')}</Button>
      </div>
      {test.data && <p role="status" className="text-sm text-bambu-gray">
        {t(requiresKey && test.data.activity === 'not_ready' ? `${prefix}.not_ready` : `moonrakerPreview.${test.data.activity}`)}
        {test.data.provider_version && ` · ${previewProviderNames[provider]} ${test.data.provider_version}`}
      </p>}
      {error && <p role="alert" className="text-sm text-red-500">
        {t(`${prefix}.errors.${error instanceof ApiError ? error.code : 'generic'}`, {
          defaultValue: t('moonrakerPreview.errors.generic'),
        })}
      </p>}
    </form>
  );
}

type ProfileApprovalConfirmation = RawGcodeApproval & { fileType: RawGcodeFileType; name: string };

function RawGcodeProfileForm({ printer, onUpdated }: {
  printer: PreviewPrinter;
  onUpdated: (update: (current: PreviewPrinter) => PreviewPrinter) => void;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [confirmation, setConfirmation] = useState<ProfileApprovalConfirmation | null>(null);
  const profile = printer.raw_gcode_profile;
  const [name, setName] = useState(profile?.name ?? '');
  const [model, setModel] = useState(printer.raw_gcode_profile?.printer_model ?? printer.model ?? '');
  const [nozzle, setNozzle] = useState(printer.raw_gcode_profile?.nozzle_mm.toString() ?? '');
  const refresh = () => {
    void client.invalidateQueries({ queryKey: printerOverviewKey });
    void client.invalidateQueries({ queryKey: rawGcodeTargetsKey });
    void client.invalidateQueries({ queryKey: ['queue'] });
  };
  const save = useMutation({
    mutationFn: () => printerPreviews.setRawGcodeProfile(printer.id, {
      name: name.trim(), printer_model: model.trim(), nozzle_mm: Number(nozzle),
    }),
    onSuccess: (updated) => {
      onUpdated(() => updated);
      refresh();
    },
  });
  const approval = useMutation({
    mutationFn: ({ profile_sha256, approved, fileType }: ProfileApprovalConfirmation) =>
      printerPreviews.setRawGcodeApproval(printer.id, { profile_sha256, approved }, fileType),
    onSuccess: ({ profile_sha256, approved }, { fileType }) => {
      onUpdated(current => {
        if (current.raw_gcode_profile?.sha256 !== profile_sha256) return current;
        return fileType === 'bgcode'
          ? { ...current, bgcode_profile_approved: approved }
          : { ...current, can_dispatch_raw_gcode: approved };
      });
      setConfirmation(null);
      refresh();
    },
    onError: () => {
      setConfirmation(null);
      refresh();
    },
  });
  const busy = save.isPending || approval.isPending;
  const formats: { fileType: RawGcodeFileType; approved: boolean; available: boolean }[] = [
    { fileType: 'gcode', approved: printer.can_dispatch_raw_gcode === true, available: true },
  ];
  if (printer.provider === 'prusalink') {
    formats.push({
      fileType: 'bgcode',
      approved: printer.bgcode_profile_approved === true,
      available: printer.bgcode_approval_available === true,
    });
  }
  const approvalAction = (fileType: RawGcodeFileType, grant: boolean) => fileType === 'bgcode'
    ? t(grant ? 'rawGcodeBeta.approveBgcodeProfile' : 'rawGcodeBeta.revokeBgcodeProfile')
    : t(grant ? 'rawGcodeBeta.approveProfile' : 'rawGcodeBeta.revokeProfile');

  return (
    <div className="space-y-3">
      {!open && <Button type="button" variant="secondary" onClick={() => setOpen(true)}>{t('rawGcodeBeta.profile')}</Button>}
      {open && <form className="space-y-3 rounded-lg border border-bambu-dark-tertiary p-4" onSubmit={(event) => {
        event.preventDefault();
        if (!busy && !confirmation) save.mutate();
      }}>
        <h3 className="text-sm font-medium">{t('rawGcodeBeta.profile')}</h3>
        <TextField label={t('rawGcodeBeta.profile')} value={name} onValueChange={setName} maxLength={100} required />
        <TextField label={t('rawGcodeBeta.model')} value={model} onValueChange={setModel} maxLength={100} required />
        <NumberField label={t('rawGcodeBeta.nozzle')} value={nozzle} onValueChange={setNozzle}
          min="0.001" max="5" step="any" required />
        <Button type="submit" disabled={busy || confirmation !== null || !name.trim() || !model.trim() || !nozzle}>{t('common.save')}</Button>
        <Button type="button" variant="ghost" onClick={() => setOpen(false)} disabled={save.isPending}>{t('common.close')}</Button>
        {save.isSuccess && <p role="status">{t('rawGcodeBeta.profileSaved')}</p>}
        {save.isError && <p role="alert" className="text-sm text-red-500">{t('common.error')}</p>}
      </form>}
      {profile && formats.map(({ fileType, approved, available }) => (
        <div key={fileType} className="flex flex-wrap items-center gap-3">
          <p role="status" className="text-sm text-bambu-gray">
            {fileType === 'bgcode' ? '.bgcode' : profile.name} · {available
              ? t(approved ? 'rawGcodeBeta.profileApproved' : 'rawGcodeBeta.profileUnapproved')
              : t('rawGcodeBeta.bgcodeReleasePending')}
          </p>
          <Button type="button" variant="secondary" disabled={busy || (!available && !approved)}
            onClick={() => {
              approval.reset();
              setConfirmation({ profile_sha256: profile.sha256, approved: !approved, fileType, name: profile.name });
            }}>
            {approvalAction(fileType, !approved)}
          </Button>
        </div>
      ))}
      {approval.isError && <p role="alert" className="text-sm text-red-500">{t('common.error')}</p>}
      {confirmation && (
        <ConfirmModal
          title={approvalAction(confirmation.fileType, confirmation.approved)}
          message={t(confirmation.fileType === 'bgcode'
            ? (confirmation.approved ? 'rawGcodeBeta.approveBgcodePrompt' : 'rawGcodeBeta.revokeBgcodePrompt')
            : (confirmation.approved ? 'rawGcodeBeta.approveProfilePrompt' : 'rawGcodeBeta.revokeProfilePrompt'), {
            name: confirmation.name,
          })}
          confirmText={approvalAction(confirmation.fileType, confirmation.approved)}
          overlayZIndex="z-[110]"
          variant={confirmation.approved ? 'warning' : 'default'}
          isLoading={approval.isPending}
          onCancel={() => setConfirmation(null)}
          onConfirm={() => { if (!approval.isPending) approval.mutate(confirmation); }}
        />
      )}
    </div>
  );
}

function PreviewPrinterInfo({ printer, onClose }: { printer: PreviewPrinter; onClose: () => void }) {
  const { t, i18n } = useTranslation();
  const { status } = printer;
  const rows = [
    { label: t('printers.name'), value: printer.name },
    { label: t('printers.model'), value: printer.model },
    { label: t('printers.modal.connectionType'), value: previewProviderNames[printer.provider] },
    { label: t('printers.sort.location'), value: printer.location },
    { label: t('system.version'), value: status.observation?.provider_version },
    { label: t('common.status'), value: t(`moonrakerPreview.${status.freshness}`) },
    { label: t('common.time'), value: status.observed_at && new Date(status.observed_at).toLocaleString(i18n.language) },
  ];

  return (
    <Modal open onClose={onClose} closeLabel={t('common.close')} title={t('printers.printerInformation')} className="max-w-md">
      <dl className="grid grid-cols-2 gap-3 text-sm">
        {rows.map(({ label, value }) => value && (
          <div className="contents" key={label}>
            <dt className="text-bambu-gray">{label}</dt>
            <dd className="break-words">{value}</dd>
          </div>
        ))}
      </dl>
    </Modal>
  );
}

export function PrinterProviderCard({ printer, canManage, canViewCamera, cardSize, viewMode, onOpenCompactCard }: {
  printer: PreviewPrinter;
  canManage: boolean;
  canViewCamera: boolean;
  cardSize: number;
  viewMode: ViewMode;
  onOpenCompactCard?: (id: number) => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const [actionsOpen, setActionsOpen] = useState(false);
  const [infoOpen, setInfoOpen] = useState(false);
  const [editing, setEditing] = useState<PreviewPrinter | null>(null);
  const [editingBusy, setEditingBusy] = useState(false);
  const [removing, setRemoving] = useState(false);
  const savedPrinter = { id: printer.id, sessionId: getAuthSessionId() };
  const showError = (code: string | null) => {
    showToast(t(`${printer.provider}Preview.errors.${code ?? 'generic'}`, {
      defaultValue: t('moonrakerPreview.errors.generic'),
    }), 'error');
  };
  const showMutationError = (error: Error, { sessionId }: typeof savedPrinter) => {
    if (getAuthSessionId() === sessionId) showError(error instanceof ApiError ? error.code : null);
  };
  const refreshStatus = useMutation({
    mutationFn: ({ id }: typeof savedPrinter) => printerPreviews.refreshStatus(id),
    onSuccess: (status, { sessionId }) => {
      if (getAuthSessionId() !== sessionId) return;
      void queryClient.invalidateQueries({ queryKey: [...printerOverviewKey, sessionId] });
      if (status.error) showError(status.error);
      else showToast(t('printers.forceRefreshSuccess'), 'success');
    },
    onError: showMutationError,
  });
  const test = useMutation({
    mutationFn: ({ id }: typeof savedPrinter) => printerPreviews.testSaved(id),
    onSuccess: (observation, { sessionId }) => {
      if (getAuthSessionId() !== sessionId) return;
      showToast([printer.name, t('moonrakerPreview.fresh'), observation.provider_version].filter(Boolean).join(' · '), 'success');
    },
    onError: showMutationError,
  });
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: printerOverviewKey });
    void queryClient.invalidateQueries({ queryKey: ['printer-scope-options'] });
    void queryClient.invalidateQueries({ queryKey: rawGcodeTargetsKey });
  };
  const remove = useMutation({
    mutationFn: printerPreviews.remove,
    onSuccess: () => {
      setRemoving(false);
      void queryClient.invalidateQueries({ queryKey: printerCostsKey });
      refresh();
    },
  });
  const editable = canManage && Boolean(printer.url);
  const closeEditor = () => { if (!editingBusy) setEditing(null); };
  const actions = [
    { key: 'common.edit', icon: Pencil, run: editable ? () => setEditing(printer) : undefined },
    { key: 'printers.printerInformation', icon: Info, run: () => setInfoOpen(true) },
    { key: 'common.refresh', icon: RotateCw, run: () => refreshStatus.mutate(savedPrinter), busy: refreshStatus.isPending },
    { key: 'moonrakerPreview.test', icon: Stethoscope, run: editable ? () => test.mutate(savedPrinter) : undefined, busy: test.isPending },
    { key: 'common.delete', icon: Trash2, run: editable ? () => { remove.reset(); setRemoving(true); } : undefined, danger: true },
  ];
  const menu = (
    <PrinterCardMenu open={actionsOpen} onOpenChange={setActionsOpen}>
      {actions.map(({ key, icon: Icon, run, busy, danger }) => run && (
        <button type="button" key={key} disabled={busy}
          className={`flex w-full items-center gap-2 px-4 py-2 text-left text-sm hover:bg-bambu-dark-tertiary disabled:opacity-50 ${danger ? 'text-red-700 dark:text-red-400' : ''}`}
          onClick={() => { setActionsOpen(false); run(); }}>
          <Icon className="h-4 w-4" aria-hidden="true" />{t(key)}
        </button>
      ))}
    </PrinterCardMenu>
  );

  return (
    <>
      <PreviewCard printer={printer} canViewCamera={canViewCamera} cardSize={cardSize} viewMode={viewMode}
        onOpenCompactCard={onOpenCompactCard} menu={menu} />
      {infoOpen && <PreviewPrinterInfo printer={printer} onClose={() => setInfoOpen(false)} />}
      {editing && <Modal open onClose={closeEditor} closeLabel={t('common.close')} closeDisabled={editingBusy}
        title={t('printers.editPrinter')} className="max-w-md">
        <PreviewForm provider={editing.provider} printer={editing} onClose={closeEditor}
          onBusyChange={setEditingBusy} onSaved={(updated) => { setEditing(updated); refresh(); }} />
        {/* The profile form seeds its fields on mount, so it has to remount
            when the dialog saves a different model. */}
        <div className="mt-4"><RawGcodeProfileForm key={`${editing.id}-${editing.model ?? ''}`} printer={editing}
          onUpdated={update => setEditing(current => current?.id === editing.id ? update(current) : current)} /></div>
      </Modal>}
      {remove.isError && <p role="alert" className="text-sm text-status-error">{t('moonrakerPreview.errors.generic')}</p>}
      {removing && <ConfirmModal
        onCancel={() => setRemoving(false)}
        variant="danger"
        isLoading={remove.isPending}
        onConfirm={() => { if (!remove.isPending) remove.mutate(printer.id); }}
        title={t('common.delete')}
        message={t('moonrakerPreview.remove', { name: printer.name })}
        confirmText={t('common.delete')}
      />}
    </>
  );
}

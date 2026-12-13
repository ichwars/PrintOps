import { useEffect, useState, type FormEvent } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ApiError, getAuthSessionId } from '../../api/client/core';
import { previewProviderNames, printerOverviewKey, printerPreviews, rawGcodeTargetsKey, type PreviewCamera, type PreviewPrinter, type PreviewProvider, type RawGcodeApproval } from '../../api/client/printer-previews';
import { Button } from '../../components/Button';
import { Card } from '../../components/Card';
import { PrinterModelSearch } from '../../components/PrinterModelFields';
import { MoreHorizontal } from 'lucide-react';
import { ToolbarMenu } from './printer-toolbar';
import { PrinterCardScaledContent } from './PrinterCardTextScale';
import { PrinterCardModelImage, PrinterCardProgress } from './printer-card-shared';
import { CoverImage, HeaterTemperatureReadings, PrinterConnectionIndicator } from './printer-card-visuals';
import type { ViewMode } from './types';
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

function PreviewCard({ printer, canViewCamera, onEdit, onRemove, cardSize, viewMode }: {
  printer: PreviewPrinter;
  canViewCamera: boolean;
  onEdit?: () => void;
  onRemove?: () => void;
  cardSize: number;
  viewMode: ViewMode;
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
  const temperature = [
    { label: 'moonrakerPreview.nozzle', actual: data?.nozzle_temperature },
    { label: 'moonrakerPreview.bed', actual: data?.bed_temperature },
  ];

  return (
    <Card id={`printer-card-${printer.id}`} className="relative flex h-full flex-col">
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
            {(onEdit || onRemove) && (
              <ToolbarMenu closeOnSelect label={t('printers.toolbar.actions')} icon={<MoreHorizontal className="h-4 w-4" />}>
                <div className="flex w-36 flex-col gap-1">
                  {onEdit && <Button size="sm" variant="ghost" onClick={onEdit}>{t('common.edit')}</Button>}
                  {onRemove && <Button size="sm" variant="ghost" onClick={onRemove}>{t('common.delete')}</Button>}
                </div>
              </ToolbarMenu>
            )}
          </div>
          {!compact && <div className="mt-2 flex flex-wrap items-center gap-2">
            <PrinterConnectionIndicator connected={connected} failed={Boolean(status.error)} />
          </div>}
        </div>

        {!compact && <div className="mb-2 flex items-center gap-2">
          <span className="text-[10px] font-medium text-bambu-gray">{t('printers.status.title')}</span>
          <div className="h-[2px] flex-1 bg-bambu-dark-tertiary" />
        </div>}
        <div className="flex min-w-0 items-center gap-3 rounded-[10px] bg-bambu-dark p-3">
          {!compact && <CoverImage url={null} printName={data?.filename ?? undefined} className="h-20 w-20" />}
          <div className="min-w-0 flex-1 space-y-2">
            <p className="truncate text-sm text-bambu-gray">{activity}</p>
            <p className="truncate text-sm text-white">{data?.filename ?? t('printers.noActiveJob')}</p>
            {data?.progress != null && <PrinterCardProgress progress={data.progress} paused={data.activity === 'paused'} />}
            {!compact && status.observed_at && (
              <p className="text-xs text-bambu-gray">{new Date(status.observed_at).toLocaleTimeString(i18n.language)}</p>
            )}
          </div>
        </div>
        {!compact && data && <div className="mt-2 grid grid-cols-2 gap-2">
          {temperature.map(({ label, actual }) => <div key={label} className="space-y-1 rounded-lg bg-bambu-dark p-2 text-center">
            <p className="text-xs text-bambu-gray">{t(label)}</p>
            <HeaterTemperatureReadings actual={actual ?? undefined} />
          </div>)}
        </div>}
        {status.error && <p className="mt-2 text-sm text-status-error">{t(`${prefix}.errors.${status.error}`, {
          defaultValue: t('moonrakerPreview.errors.generic'),
        })}</p>}
        {showCamera && <div className="mt-2 space-y-2">
          <Button size="sm" variant="secondary" aria-expanded={cameraOpen} onClick={() => setCameraOpen((open) => !open)}>
            {t(cameraOpen ? 'common.close' : 'camera.snapshot')}
          </Button>
          {cameraOpen && <PreviewSnapshot key={getAuthSessionId()} printerId={printer.id} />}
        </div>}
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
    onSuccess: onSaved,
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

function RawGcodeProfileForm({ printer, onUpdated }: {
  printer: PreviewPrinter;
  onUpdated: (updated: PreviewPrinter) => void;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [confirmation, setConfirmation] = useState<(RawGcodeApproval & { name: string }) | null>(null);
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
      onUpdated(updated);
      refresh();
    },
  });
  const approval = useMutation({
    mutationFn: ({ profile_sha256, approved }: RawGcodeApproval) =>
      printerPreviews.setRawGcodeApproval(printer.id, { profile_sha256, approved }),
    onSuccess: ({ approved }) => {
      onUpdated({ ...printer, can_dispatch_raw_gcode: approved });
      setConfirmation(null);
      refresh();
    },
    onError: () => {
      setConfirmation(null);
      refresh();
    },
  });
  const approved = printer.can_dispatch_raw_gcode === true;
  const approvalAction = (grant: boolean) => t(grant ? 'rawGcodeBeta.approveProfile' : 'rawGcodeBeta.revokeProfile');

  return (
    <div className="space-y-3">
      {!open && <Button type="button" variant="secondary" onClick={() => setOpen(true)}>{t('rawGcodeBeta.profile')}</Button>}
      {open && <form className="space-y-3 rounded-lg border border-bambu-dark-tertiary p-4" onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}>
        <h3 className="text-sm font-medium">{t('rawGcodeBeta.profile')}</h3>
        <TextField label={t('rawGcodeBeta.profile')} value={name} onValueChange={setName} maxLength={100} required />
        <TextField label={t('rawGcodeBeta.model')} value={model} onValueChange={setModel} maxLength={100} required />
        <NumberField label={t('rawGcodeBeta.nozzle')} value={nozzle} onValueChange={setNozzle}
          min="0.001" max="5" step="any" required />
        <Button type="submit" disabled={save.isPending || !name.trim() || !model.trim() || !nozzle}>{t('common.save')}</Button>
        <Button type="button" variant="ghost" onClick={() => setOpen(false)} disabled={save.isPending}>{t('common.close')}</Button>
        {save.isSuccess && <p role="status">{t('rawGcodeBeta.profileSaved')}</p>}
        {save.isError && <p role="alert" className="text-sm text-red-500">{t('common.error')}</p>}
      </form>}
      {profile && (
        <div className="flex flex-wrap items-center gap-3">
          <p role="status" className="text-sm text-bambu-gray">
            {profile.name} · {t(approved ? 'rawGcodeBeta.profileApproved' : 'rawGcodeBeta.profileUnapproved')}
          </p>
          <Button type="button" variant="secondary" disabled={save.isPending || approval.isPending}
            onClick={() => {
              approval.reset();
              setConfirmation({ profile_sha256: profile.sha256, approved: !approved, name: profile.name });
            }}>
            {approvalAction(!approved)}
          </Button>
        </div>
      )}
      {approval.isError && <p role="alert" className="text-sm text-red-500">{t('common.error')}</p>}
      {confirmation && (
        <ConfirmModal
          title={approvalAction(confirmation.approved)}
          message={t(confirmation.approved ? 'rawGcodeBeta.approveProfilePrompt' : 'rawGcodeBeta.revokeProfilePrompt', {
            name: confirmation.name,
          })}
          confirmText={approvalAction(confirmation.approved)}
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

export function PrinterProviderCard({ printer, canManage, canViewCamera, cardSize, viewMode }: {
  printer: PreviewPrinter;
  canManage: boolean;
  canViewCamera: boolean;
  cardSize: number;
  viewMode: ViewMode;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState<PreviewPrinter | null>(null);
  const [editingBusy, setEditingBusy] = useState(false);
  const [removing, setRemoving] = useState(false);
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: printerOverviewKey });
    void queryClient.invalidateQueries({ queryKey: ['printer-scope-options'] });
    void queryClient.invalidateQueries({ queryKey: rawGcodeTargetsKey });
  };
  const remove = useMutation({
    mutationFn: printerPreviews.remove,
    onSuccess: () => { setRemoving(false); refresh(); },
  });
  const editable = canManage && Boolean(printer.url);
  const closeEditor = () => { if (!editingBusy) setEditing(null); };

  return (
    <>
      <PreviewCard printer={printer} canViewCamera={canViewCamera} cardSize={cardSize} viewMode={viewMode}
        onEdit={editable ? () => setEditing(printer) : undefined}
        onRemove={editable ? () => { remove.reset(); setRemoving(true); } : undefined} />
      {editing && <Modal open onClose={closeEditor} closeLabel={t('common.close')} closeDisabled={editingBusy}
        title={t('printers.editPrinter')} className="max-w-md">
        <PreviewForm provider={editing.provider} printer={editing} onClose={closeEditor}
          onBusyChange={setEditingBusy} onSaved={(updated) => { setEditing(updated); refresh(); }} />
        <div className="mt-4"><RawGcodeProfileForm printer={editing} onUpdated={setEditing} /></div>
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

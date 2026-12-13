import { useEffect, useState, type FormEvent } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { ApiError, getAuthSessionId } from '../../api/client/core';
import { previewProviderNames, printerOverviewKey, printerPreviews, rawGcodeTargetsKey, type PreviewCamera, type PreviewPrinter, type PreviewProvider, type RawGcodeApproval } from '../../api/client/printer-previews';
import { Button } from '../../components/Button';
import { Card, CardContent } from '../../components/Card';
import { ConfirmModal } from '../../components/ConfirmModal';
import { Checkbox, NumberField, Select, TextField } from '../../components/ui';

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

function PreviewCard({ printer, canViewCamera, onEdit, onRemove }: {
  printer: PreviewPrinter;
  canViewCamera: boolean;
  onEdit?: () => void;
  onRemove?: () => void;
}) {
  const { t, i18n } = useTranslation();
  const [cameraOpen, setCameraOpen] = useState(false);
  const showCamera = canViewCamera && printer.has_camera;
  const { status } = printer;
  const prefix = `${printer.provider}Preview`;
  const providerName = previewProviderNames[printer.provider];
  const data = status.observation;
  const stale = status.freshness !== 'fresh';

  return (
    <Card>
      <CardContent className="space-y-3">
        <h3 className="text-base font-medium text-white break-words">{printer.name}</h3>
        <p className="text-sm break-words text-bambu-gray">
          {t(`moonrakerPreview.${status.freshness}`)}
          {!stale && data && ` · ${t(printer.provider !== 'moonraker' && data.activity === 'not_ready' ? `${prefix}.not_ready` : `moonrakerPreview.${data.activity}`)}`}
          {status.observed_at && ` · ${new Date(status.observed_at).toLocaleTimeString(i18n.language)}`}
        </p>
        {status.error && <p className="text-sm text-red-500">{t(`${prefix}.errors.${status.error}`, {
          defaultValue: t('moonrakerPreview.errors.generic'),
        })}</p>}
        {data && (
          <dl className="grid grid-cols-2 gap-2 text-sm">
            <dt className="text-bambu-gray">{t('moonrakerPreview.nozzle')}</dt>
            <dd>{data.nozzle_temperature === null ? '—' : `${data.nozzle_temperature.toFixed(1)} °C`}</dd>
            <dt className="text-bambu-gray">{t('moonrakerPreview.bed')}</dt>
            <dd>{data.bed_temperature === null ? '—' : `${data.bed_temperature.toFixed(1)} °C`}</dd>
            <dt className="text-bambu-gray">{t('moonrakerPreview.progress')}</dt>
            <dd>{data.progress === null ? '—' : `${data.progress}%`}</dd>
            {data.filename && <dd className="col-span-2 break-all">{data.filename}</dd>}
            {!!data.api_version && <dd className="col-span-2 break-words text-xs text-bambu-gray">
              {providerName} {data.provider_version} · API {data.api_version}
            </dd>}
          </dl>
        )}
        {(showCamera || (onEdit && onRemove)) && (
          <div className="flex flex-wrap gap-2">
            {showCamera && <Button size="sm" variant="secondary" aria-expanded={cameraOpen}
              onClick={() => setCameraOpen((open) => !open)}>{t(cameraOpen ? 'common.close' : 'camera.snapshot')}</Button>}
            {onEdit && <Button size="sm" variant="secondary" onClick={onEdit}>{t('common.edit')}</Button>}
            {onRemove && <Button size="sm" variant="ghost" onClick={onRemove}>{t('common.delete')}</Button>}
          </div>
        )}
        {showCamera && cameraOpen && <PreviewSnapshot key={getAuthSessionId()} printerId={printer.id} />}
      </CardContent>
    </Card>
  );
}

function PreviewForm({ provider, printer, onClose, onSaved }: {
  provider: PreviewProvider;
  printer: PreviewPrinter | null;
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useTranslation();
  const prefix = `${provider}Preview`;
  const requiresKey = provider !== 'moonraker';
  const [name, setName] = useState(printer?.name ?? '');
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
      if (!printer) return printerPreviews.create({ name: name.trim(), ...enrollment, ...(camera && { camera }) });
      return printerPreviews.update(printer.id, {
        name: name.trim(),
        url: connection.url,
        ...(cameraChanged && { camera }),
        ...(clearKey ? { api_key: null } : key ? { api_key: key } : {}),
      });
    },
    onSuccess: onSaved,
  });
  const test = useMutation({ mutationFn: () => printerPreviews.test(enrollment) });
  const pending = save.isPending || test.isPending;
  const error = save.error ?? test.error;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    test.reset();
    save.mutate();
  }

  return (
    <form onSubmit={submit} className="space-y-3 rounded-lg border border-bambu-dark-tertiary p-4">
      <TextField label={t('moonrakerPreview.name')} value={name} onValueChange={setName} maxLength={100} required />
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
        <Button type="submit" disabled={pending || !name.trim() || !url.trim() || (needsKey && !key)}>{t('common.save')}</Button>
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
  const [model, setModel] = useState(printer.raw_gcode_profile?.printer_model ?? '');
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
          variant={confirmation.approved ? 'warning' : 'default'}
          isLoading={approval.isPending}
          onCancel={() => setConfirmation(null)}
          onConfirm={() => { if (!approval.isPending) approval.mutate(confirmation); }}
        />
      )}
    </div>
  );
}

export function PrinterProviderPreview({ provider = 'moonraker', canManage, canViewCamera = false, enabled, previews, failed }: {
  provider?: PreviewProvider;
  canManage: boolean;
  canViewCamera?: boolean;
  enabled: boolean;
  previews: PreviewPrinter[] | undefined;
  failed: boolean;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const prefix = `${provider}Preview`;
  const titleId = `${provider}-preview-title`;
  const [editing, setEditing] = useState<PreviewPrinter | null | undefined>();
  const [removing, setRemoving] = useState<PreviewPrinter | null>(null);
  const remove = useMutation({
    mutationFn: printerPreviews.remove,
    onSuccess: () => {
      setRemoving(null);
      void queryClient.invalidateQueries({ queryKey: printerOverviewKey });
      void queryClient.invalidateQueries({ queryKey: ['printer-scope-options'] });
      void queryClient.invalidateQueries({ queryKey: rawGcodeTargetsKey });
    },
  });

  if (!enabled || (previews?.length === 0 && !canManage)) return null;

  return (
    <section aria-labelledby={titleId} className="mb-6 space-y-3">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 id={titleId} className="text-lg font-semibold text-white">{t(`${prefix}.title`)}</h2>
          <p className="text-sm text-bambu-gray">{t(`${prefix}.description`)}</p>
        </div>
        {canManage && (
          <Button variant="secondary" disabled={editing !== undefined} onClick={() => setEditing(null)}>
            {t(`${prefix}.add`)}
          </Button>
        )}
      </div>
      {canManage && editing !== undefined && (
        <PreviewForm
          provider={provider}
          key={editing?.id ?? 'new'}
          printer={editing}
          onClose={() => setEditing(undefined)}
          onSaved={() => {
            setEditing(undefined);
            void queryClient.invalidateQueries({ queryKey: printerOverviewKey });
            void queryClient.invalidateQueries({ queryKey: ['printer-scope-options'] });
            void queryClient.invalidateQueries({ queryKey: rawGcodeTargetsKey });
          }}
        />
      )}
      {canManage && editing && <RawGcodeProfileForm key={`profile-${editing.id}`} printer={editing}
        onUpdated={(updated) => setEditing((current) => current?.id === updated.id ? updated : current)} />}
      {failed && <p role="alert" className="text-sm text-red-500">{t('moonrakerPreview.errors.generic')}</p>}
      {previews && (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3">
          {previews.map((printer) => (
            <PreviewCard key={printer.id} printer={printer} canViewCamera={canViewCamera}
              onEdit={canManage && printer.url ? () => setEditing(printer) : undefined}
              onRemove={canManage && printer.url ? () => { remove.reset(); setRemoving(printer); } : undefined} />
          ))}
        </div>
      )}
      {remove.isError && <p role="alert" className="text-sm text-red-500">{t('moonrakerPreview.errors.generic')}</p>}
      {canManage && removing && <ConfirmModal
        onCancel={() => setRemoving(null)}
        variant="danger"
        isLoading={remove.isPending}
        onConfirm={() => { if (removing && !remove.isPending) remove.mutate(removing.id); }}
        title={t('common.delete')}
        message={t('moonrakerPreview.remove', { name: removing.name })}
        confirmText={t('common.delete')}
      />}
    </section>
  );
}

import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { api, type PrintQueueItem } from '../api/client';
import { useAuth } from '../contexts/AuthContext';
import { useToast } from '../contexts/ToastContext';
import { Button } from './Button';
import { ConfirmModal } from './ConfirmModal';
import { TextArea } from './ui';

type Action = 'start' | 'pause' | 'resume' | 'cancel' | 'resolve';

export function RawGcodeQueueActions({ item, printerId }: { item: PrintQueueItem; printerId: number }) {
  const { t } = useTranslation();
  const { isAdmin, hasPermission, canModify } = useAuth();
  const { showToast } = useToast();
  const client = useQueryClient();
  const [dialog, setDialog] = useState<Action>();
  const [reason, setReason] = useState('');
  const command = useMutation({
    mutationFn: (action: Action) => {
      if (action === 'start') return api.startRawGcode(printerId, item.id);
      if (action === 'resolve') return api.resolveRawGcode(printerId, item.id, reason.trim());
      return api.controlRawGcode(printerId, item.id, action);
    },
    onSuccess: (_, action) => {
      showToast(t(action === 'resolve' ? 'rawGcodeBeta.resolved' : 'rawGcodeBeta.awaitingObservation'), 'success');
      setDialog(undefined);
    },
    onError: () => showToast(t('rawGcodeBeta.actionsFailed'), 'error'),
    onSettled: () => { void client.invalidateQueries({ queryKey: ['queue'] }); },
  });
  const canControl = hasPermission('printers:control') && canModify('queue', 'update', item.created_by_id);
  const phase = item.raw_gcode_phase;
  const actions: Action[] = [];
  if (canControl && hasPermission('printers:files') && item.raw_gcode_dispatch_available) actions.push('start');
  if (canControl && phase === 'printing') actions.push('pause', 'cancel');
  if (canControl && phase === 'paused') actions.push('resume', 'cancel');
  if (isAdmin && phase === 'unknown') actions.push('resolve');
  const label = {
    start: t('queue.actions.startPrint'),
    pause: t('printers.pause'),
    resume: t('printers.resume'),
    cancel: t('queue.actions.stopPrint'),
    resolve: t('rawGcodeBeta.resolve'),
  };

  return <>
    {actions.map((action) => (
      <Button key={action} type="button" size="sm" variant="ghost" disabled={command.isPending}
        onClick={() => {
          if (action === 'pause' || action === 'resume') command.mutate(action);
          else setDialog(action);
        }}>
        {label[action]}
      </Button>
    ))}
    {dialog && (
      <ConfirmModal title={label[dialog]}
        message={t(dialog === 'start' ? 'rawGcodeBeta.plateReady'
          : dialog === 'resolve' ? 'rawGcodeBeta.resolutionMessage' : 'rawGcodeBeta.stopMessage')}
        variant="warning" isLoading={command.isPending}
        confirmDisabled={dialog === 'resolve' && reason.trim().length < 8}
        onConfirm={() => command.mutate(dialog)}
        onCancel={() => { setDialog(undefined); setReason(''); }}>
        {dialog === 'resolve' && <TextArea label={t('rawGcodeBeta.resolutionReason')} value={reason}
          onChange={(event) => setReason(event.target.value)} maxLength={500} />}
      </ConfirmModal>
    )}
  </>;
}

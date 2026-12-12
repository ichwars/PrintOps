import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Copy } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { api, type PrintQueueItem } from '../api/client';
import { useToast } from '../contexts/ToastContext';
import { Button } from './Button';

type CopyableQueueItem = Pick<PrintQueueItem, 'archive_id' | 'cleanup_library_after_dispatch' | 'id' | 'status'>;

export function QueueDuplicateButton({ item, canCreate }: { item: CopyableQueueItem; canCreate: boolean }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const { showToast } = useToast();
  const duplicate = useMutation({
    mutationFn: () => api.duplicateQueueItem(item.id),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['queue'] });
      showToast(t('queue.toast.duplicated'));
    },
    onError: () => showToast(t('queue.toast.duplicateFailed'), 'error'),
  });

  if (!canCreate || (item.status !== 'pending' && item.status !== 'printing')) return null;
  if (item.cleanup_library_after_dispatch && item.archive_id == null) return null;

  return (
    <Button
      variant="ghost"
      size="sm"
      onClick={() => duplicate.mutate()}
      aria-label={t('common.duplicate')}
      title={t('common.duplicate')}
      disabled={duplicate.isPending}
      className="p-1.5 sm:p-2"
    >
      <Copy className="w-4 h-4" />
    </Button>
  );
}

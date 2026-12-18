import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Play } from 'lucide-react';
import { api } from '../api/client';
import { useToast } from '../contexts/ToastContext';
import { Button } from './Button';

export function QueuePreheatStartButton({ itemId }: { itemId: number }) {
  const { t } = useTranslation();
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const release = useMutation({
    mutationFn: () => api.finishQueuePreheat(itemId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['queue'] });
      showToast(t('queue.toast.released'));
    },
    onError: () => showToast(t('queue.toast.startFailed'), 'error'),
  });

  return (
    <Button
      variant="ghost"
      size="sm"
      className="p-1.5 text-bambu-green"
      title={t('queue.startNow')}
      aria-label={t('queue.startNow')}
      disabled={release.isPending}
      onClick={() => release.mutate()}
    >
      <Play className="h-4 w-4" aria-hidden="true" />
    </Button>
  );
}

import { useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { api } from '../api/client';
import { formatDateTime } from '../utils/date';
import { Button } from './Button';

type ClosableRun = Awaited<ReturnType<typeof api.getClosableArchiveRuns>>[number];

export function CloseUnknownPrint({ archiveId }: { archiveId: number }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [selected, setSelected] = useState<ClosableRun | null>(null);
  const candidates = useQuery({
    queryKey: ['closable-archive-runs', archiveId],
    queryFn: () => api.getClosableArchiveRuns(archiveId),
    refetchInterval: 5000,
  });
  const closure = useMutation({
    mutationFn: (id: number) => api.closeArchiveRunWithoutOutcome(archiveId, id),
    onSuccess: async () => {
      setSelected(null);
      await Promise.all(
        [['archive-runs', archiveId], ['closable-archive-runs', archiveId], ['archives'], ['print-log'],
          ['archives-stats'], ['archivesSlim'], ['queue']]
          .map(queryKey => client.invalidateQueries({ queryKey })),
      );
    },
  });
  const label = (run: ClosableRun) => [run.printer_name, run.started_at && formatDateTime(run.started_at)]
    .filter(Boolean).join(' · ');

  if (selected) {
    return (
      <div className="mb-4 space-y-2 rounded-md border border-bambu-dark-tertiary p-3 text-sm">
        <p>{label(selected)}</p>
        <p>{t('archives.runLog.closeUnknown.confirmation')}</p>
        {closure.isError && <p role="alert" className="text-status-error">{t('archives.runLog.closeUnknown.error')}</p>}
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="secondary" disabled={closure.isPending} onClick={() => setSelected(null)}>
            {t('common.cancel')}
          </Button>
          <Button size="sm" disabled={closure.isPending} onClick={() => closure.mutate(selected.id)}>
            {t('archives.runLog.closeUnknown.confirm')}
          </Button>
        </div>
      </div>
    );
  }

  return (candidates.data ?? []).map(run => (
    <div key={run.id} className="mb-3 flex flex-wrap items-center justify-between gap-2 text-sm">
      <span>{label(run)}</span>
      <Button size="sm" variant="secondary" onClick={() => { closure.reset(); setSelected(run); }}>
        {t('archives.runLog.closeUnknown.action')}
      </Button>
    </div>
  ));
}

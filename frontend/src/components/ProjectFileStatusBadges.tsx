import { useTranslation } from 'react-i18next';
import type { ProjectFilePrintStatus } from '../api/client';

export function ProjectFileStatusBadges({ status }: { status?: ProjectFilePrintStatus }) {
  const { t } = useTranslation();
  if (!status) return null;

  const badges = [
    { key: 'queued', count: status.queued, label: t('queue.sections.queued'), color: 'bg-amber-50 text-amber-800 dark:bg-amber-400/10 dark:text-amber-300' },
    { key: 'printing', count: status.printing, label: t('queue.status.printing'), color: 'bg-blue-50 text-blue-700 dark:bg-blue-400/10 dark:text-blue-300' },
    { key: 'completed', count: status.completed, label: t('queue.status.completed'), color: 'bg-bambu-green/10 text-green-700 dark:text-green-300' },
    { key: 'failed', count: status.failed, label: t('queue.status.failed'), color: 'bg-red-50 text-red-700 dark:bg-red-400/10 dark:text-red-300' },
    { key: 'rejected', count: status.rejected, label: t('projectDetail.files.rejected'), color: 'bg-amber-50 text-amber-800 dark:bg-amber-400/10 dark:text-amber-300' },
  ];

  return (
    <div className="mt-1 flex flex-wrap gap-1">
      {badges.filter(({ count }) => count > 0).map(({ key, count, label, color }) => (
        <span key={key} className={'rounded px-1.5 py-0.5 text-xs font-medium ' + color}>{label} {count}</span>
      ))}
    </div>
  );
}

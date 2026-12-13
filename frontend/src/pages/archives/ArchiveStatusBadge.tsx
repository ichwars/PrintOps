import { useTranslation } from 'react-i18next';
import { unfinishedArchiveStatus } from './unfinishedArchiveStatus';

export function ArchiveStatusBadge({ status, className }: { status: string; className: string }) {
  const { t } = useTranslation();
  const unfinished = unfinishedArchiveStatus(status);
  if (status === 'outcome_unknown') {
    return <span className={`${className} bg-bambu-dark-tertiary text-white`}>{t('archives.runLog.status.outcome_unknown')}</span>;
  }
  return unfinished ? <span className={`${className} bg-status-error/80 text-white`}>{t(`archives.card.${unfinished}`)}</span> : null;
}

import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { api, type MaintenanceHistory, type MaintenanceStatus, type PrinterMaintenanceHistory } from '../api/client';
import { downloadTextFile } from '../utils/clipboard';
import { formatDateTime, parseUTCDate } from '../utils/date';
import { maintenanceStatusLabel } from '../utils/maintenanceFormatting';
import { formatSpreadsheetCsvCell } from '../utils/spreadsheetCsv';
import { Button } from './Button';
import { Modal, TextArea } from './ui';

interface MaintenanceModalProps {
  item: MaintenanceStatus;
  onClose: () => void;
}

interface PrinterHistoryModalProps {
  printerId: number;
  printerName: string;
  onClose: () => void;
  onExport: () => void;
  isExporting: boolean;
}

export function MaintenanceHistoryModal(props: MaintenanceModalProps | PrinterHistoryModalProps) {
  const { t, i18n } = useTranslation();
  const isPrinterHistory = 'printerId' in props;
  const { data: history, isPending, isError, isFetching, refetch } = useQuery<Array<MaintenanceHistory | PrinterMaintenanceHistory>>({
    queryKey: isPrinterHistory ? ['maintenanceHistory', 'printer', props.printerId] : ['maintenanceHistory', props.item.id],
    queryFn: () => isPrinterHistory ? api.getPrinterMaintenanceHistory(props.printerId) : api.getMaintenanceHistory(props.item.id),
  });
  const hourFormat = new Intl.NumberFormat(i18n.resolvedLanguage, { maximumFractionDigits: 2 });

  const exportHistory = () => {
    if (isPrinterHistory) {
      props.onExport();
      return;
    }
    if (!history?.length) return;
    const rows = [
      ['performed_at_utc', 'print_hours', 'notes', 'performed_by'],
      ...history.map(entry => [
        parseUTCDate(entry.performed_at)?.toJSON() ?? entry.performed_at,
        entry.hours_at_maintenance,
        entry.notes ?? '',
        entry.performed_by ?? '',
      ]),
    ];
    const csv = rows.map(row => row.map(formatSpreadsheetCsvCell).join(',')).join('\r\n');
    downloadTextFile(`\uFEFF${csv}\r\n`, `maintenance-history-${props.item.id}.csv`, 'text/csv;charset=utf-8');
  };

  return (
    <Modal
      open
      title={t('maintenance.history')}
      description={isPrinterHistory ? props.printerName : `${props.item.printer_name} · ${maintenanceStatusLabel(props.item, t)}`}
      closeLabel={t('common.close')}
      onClose={props.onClose}
      footer={
        <Button
          onClick={exportHistory}
          loading={isPrinterHistory && props.isExporting}
          disabled={!isPrinterHistory && (isError || isFetching || !history?.length)}
        >
          {t('maintenance.historyCsv')}
        </Button>
      }
    >
      {isPrinterHistory && <p className="mb-2 text-sm text-table-secondary">{t('maintenance.recentPrinterHistory')}</p>}
      {isPending ? (
        <p role="status" className="text-sm text-bambu-gray">{t('common.loading')}</p>
      ) : isError ? (
        <div className="space-y-3">
          <p role="alert" className="text-sm text-status-error">{t('errors.loadFailed')}</p>
          <Button size="sm" variant="secondary" onClick={() => void refetch()} disabled={isFetching}>
            {t('common.retry')}
          </Button>
        </div>
      ) : history?.length ? (
        <ul className="divide-y divide-bambu-dark-tertiary">
          {history.map(entry => (
            <li key={entry.id} className="space-y-1 py-3 first:pt-0 last:pb-0">
              {'maintenance_type_name' in entry && (
                <p className="break-words font-medium text-white">{maintenanceStatusLabel(entry, t)}</p>
              )}
              <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                <time dateTime={parseUTCDate(entry.performed_at)?.toJSON() || entry.performed_at} className="font-medium text-white">
                  {formatDateTime(entry.performed_at)}
                </time>
                <span className="text-sm text-bambu-gray">
                  {t('maintenance.historyPrintHours', { hours: hourFormat.format(entry.hours_at_maintenance) })}
                </span>
              </div>
              {entry.performed_by && (
                <p className="break-words text-sm text-table-secondary">
                  {t('login.username')} · {entry.performed_by}
                </p>
              )}
              {entry.notes && <p className="whitespace-pre-wrap break-words text-sm text-table-secondary">{entry.notes}</p>}
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-bambu-gray">{t('maintenance.noHistory')}</p>
      )}
    </Modal>
  );
}

interface MaintenanceResetModalProps extends MaintenanceModalProps {
  isPending: boolean;
  onConfirm: (notes?: string) => void;
}

export function MaintenanceResetModal({ item, isPending, onClose, onConfirm }: MaintenanceResetModalProps) {
  const { t } = useTranslation();
  const [notes, setNotes] = useState('');

  return (
    <Modal
      open
      title={t('common.reset')}
      description={t('maintenance.resetDescription', { task: maintenanceStatusLabel(item, t) })}
      closeLabel={t('common.close')}
      closeDisabled={isPending}
      onClose={isPending ? () => undefined : onClose}
      footer={
        <>
          <Button variant="secondary" disabled={isPending} onClick={onClose}>{t('common.cancel')}</Button>
          <Button disabled={isPending} onClick={() => onConfirm(notes.trim() || undefined)}>
            {t(isPending ? 'common.loading' : 'common.reset')}
          </Button>
        </>
      }
    >
      <TextArea label={t('maintenance.resetNote')} rows={3} value={notes} onValueChange={setNotes} disabled={isPending} />
    </Modal>
  );
}

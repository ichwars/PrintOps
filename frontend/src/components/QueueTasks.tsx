import { Link } from 'react-router';
import { useTranslation } from 'react-i18next';
import type { Printer, PrintQueueItem } from '../api/client';
import { Button } from './Button';
import { Card } from './Card';
import { parseUTCDate } from '../utils/date';
import { queueItemDisplayName } from '../utils/queueItemName';
import { materialPolicyMessage } from '../utils/materialPolicyMessage';

interface QueueTasksProps {
  items: PrintQueueItem[];
  printers: Printer[];
  plateClearRequired: boolean;
  statusByPrinter: ReadonlyMap<number, { awaitingPlateClear: boolean }>;
  now: number;
  canEdit: (item: PrintQueueItem) => boolean;
  onEdit: (item: PrintQueueItem) => void;
  onStart: (item: PrintQueueItem) => void;
  startPending: boolean;
}

interface TaskGroup {
  title: string;
  printer?: Printer;
  jobs: { item: PrintQueueItem; reasons: string[] }[];
}

export function QueueTasks({
  items, printers, plateClearRequired, statusByPrinter, now, canEdit, onEdit, onStart, startPending,
}: QueueTasksProps) {
  const { t } = useTranslation();
  const printersById = new Map(printers.map(printer => [printer.id, printer]));
  const groups = new Map<string, TaskGroup>();

  for (const item of items) {
    if (item.queue_preheat) continue;
    if (item.dispatching || (item.scheduled_time && (parseUTCDate(item.scheduled_time)?.getTime() ?? 0) > now)) continue;

    const printer = item.printer_id == null ? undefined : printersById.get(item.printer_id);
    const reasons: string[] = [];
    // A file in the library trash is the one thing the job asks for (#747):
    // it cannot start until the file is restored, so other waits are not named.
    // Compared against null: the backend names the file, which can be empty.
    if (item.trashed_file == null) {
      if (item.waiting_reason && item.wait_requires_attention) reasons.push(materialPolicyMessage(item.waiting_reason, t) ?? item.waiting_reason);
      if (item.filament_short) reasons.push(t('queue.filamentShort.rowBadge'));
      else if (item.manual_start) reasons.push(t('queue.cardPreview.manual'));
      if (printer && !printer.is_active) reasons.push(t('queue.tasks.inactivePrinter'));
      else if (printer && (printer.require_plate_clear ?? plateClearRequired) && statusByPrinter.get(printer.id)?.awaitingPlateClear) {
        reasons.push(t('queue.tasks.clearBed'));
      }
      if (!reasons.length) continue;
    }

    const models = item.variants?.length
      ? item.variants.map(variant => variant.target_model)
      : item.target_model ? [item.target_model] : [];
    const model = models.join(' / ');
    const location = item.target_location ? ' @ ' + item.target_location : '';
    const key = item.printer_id == null ? 'target:' + model + location : 'printer:' + item.printer_id;
    let group = groups.get(key);
    if (!group) {
      const title = printer?.name || (item.printer_id == null ? null : item.printer_name) || (model
        ? t('queue.filter.any') + ' ' + model + location
        : t('queue.filter.unassigned'));
      group = { title, printer, jobs: [] };
      groups.set(key, group);
    }
    group.jobs.push({ item, reasons });
  }

  if (!groups.size) {
    return <Card className="p-8 text-center text-bambu-gray">{t('queue.tasks.empty')}</Card>;
  }

  return (
    <div className="space-y-4">
      {[...groups.entries()].map(([key, { title, printer, jobs }], index) => {
        const headingId = 'queue-task-group-' + index;
        return (
          <section aria-labelledby={headingId} key={key}>
            <Card className="overflow-hidden">
              <h2 id={headingId} className="px-4 py-2 font-semibold text-white">
                {printer ? (
                  <Link
                    to={'/printers#printer-card-' + printer.id}
                    className="inline-flex min-h-11 items-center text-bambu-green underline-offset-4 hover:underline focus-visible:underline"
                  >
                    {title}
                  </Link>
                ) : <span className="flex min-h-11 items-center">{title}</span>}
              </h2>
              <ul className="divide-y divide-bambu-dark-tertiary border-t border-bambu-dark-tertiary">
                {jobs.map(({ item, reasons }) => (
                  <li key={item.id} className="flex flex-col gap-2 px-4 py-3 sm:flex-row sm:items-center sm:justify-between">
                    <div className="min-w-0 break-words">
                      <p className="font-medium text-white">
                        {queueItemDisplayName(item, count => t('common.plusNMore', { count }))}
                      </p>
                      {item.trashed_file != null ? (
                        <p className="text-sm text-bambu-gray">
                          {t('queue.tasks.fileInTrash', { filename: item.trashed_file })}{' '}
                          <Link
                            to="/files/trash"
                            className="text-bambu-green underline-offset-4 hover:underline focus-visible:underline"
                          >
                            {t('queue.tasks.openTrash')}
                          </Link>
                        </p>
                      ) : reasons.map(reason => <p key={reason} className="text-sm text-bambu-gray">{reason}</p>)}
                    </div>
                    {canEdit(item) && (
                      <div className="flex flex-wrap gap-2 sm:justify-end">
                        <Button variant="ghost" className="min-h-11" onClick={() => onEdit(item)}>{t('common.edit')}</Button>
                        {item.manual_start && item.trashed_file == null && (
                          <Button variant="secondary" className="min-h-11" disabled={startPending} onClick={() => onStart(item)}>
                            {t('queue.actions.startPrint')}
                          </Button>
                        )}
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            </Card>
          </section>
        );
      })}
    </div>
  );
}

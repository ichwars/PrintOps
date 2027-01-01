import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { CalendarClock, Check, Plus, RotateCcw, Trash2 } from 'lucide-react';

import { api } from '../../api/client';
import type { CustomerTask, CustomerTaskKind, CustomerTaskStatus } from '../../api/client/types/customerFile';
import { Button, LegacyDatePicker, TextArea, TextField } from '../ui';
import { OrderStatus } from './OrderLayout';
import { tableBodyCellClass, tableHeaderClass, tableHeaderRowClass } from '../ui/tableStyles';

type StatusFilter = CustomerTaskStatus | 'all';

const STATUS_FILTERS: StatusFilter[] = ['open', 'done', 'all'];

const tone = (status: CustomerTaskStatus) =>
  status === 'done' ? 'positive' : status === 'cancelled' ? 'neutral' : 'warning';

export function CustomerTasksTab({ customerId }: { customerId: number }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('open');
  const [adding, setAdding] = useState(false);
  const [title, setTitle] = useState('');
  const [details, setDetails] = useState('');
  const [dueDate, setDueDate] = useState('');
  const [kind, setKind] = useState<CustomerTaskKind>('task');

  const tasks = useQuery({
    queryKey: ['customer-tasks', customerId, statusFilter],
    queryFn: () =>
      api.getCustomerTasks(customerId, {
        status: statusFilter === 'all' ? undefined : statusFilter,
        sort: 'due_date',
        limit: 200,
      }),
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ['customer-tasks', customerId] });
    void queryClient.invalidateQueries({ queryKey: ['customer-tasks', 'due'] });
  };

  const create = useMutation({
    mutationFn: () =>
      api.createCustomerTask(customerId, {
        kind,
        title: title.trim(),
        details: details.trim() === '' ? null : details.trim(),
        due_date: dueDate === '' ? null : dueDate,
      }),
    onSuccess: () => {
      setTitle('');
      setDetails('');
      setDueDate('');
      setKind('task');
      setAdding(false);
      invalidate();
    },
  });

  const update = useMutation({
    mutationFn: (task: CustomerTask) =>
      api.updateCustomerTask(customerId, task.id, {
        kind: task.kind,
        title: task.title,
        details: task.details,
        due_date: task.due_date,
        assigned_user_id: task.assigned_user_id,
        status: task.status === 'done' ? 'open' : 'done',
        version: task.version,
      }),
    onSuccess: invalidate,
  });

  const remove = useMutation({
    mutationFn: (taskId: number) => api.deleteCustomerTask(customerId, taskId),
    onSuccess: invalidate,
  });

  const items = tasks.data?.items ?? [];
  const today = new Date().toISOString().slice(0, 10);
  const statusLabel = (status: CustomerTaskStatus) => t(`orders.customerFile.tasks.statuses.${status}`);
  const kindLabel = (taskKind: CustomerTaskKind) => t(`orders.customerFile.tasks.kinds.${taskKind}`);

  return (
    <div className="min-w-0 space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        {STATUS_FILTERS.map((value) => (
          <button
            key={value}
            type="button"
            aria-pressed={statusFilter === value}
            className={`rounded-md px-3 py-1.5 text-sm ${
              statusFilter === value
                ? 'bg-bambu-dark-tertiary text-white'
                : 'text-table-secondary hover:bg-bambu-dark-tertiary/50'
            }`}
            onClick={() => setStatusFilter(value)}
          >
            {value === 'all' ? t('common.all') : statusLabel(value)}
          </button>
        ))}
        <Button variant="secondary" size="sm" onClick={() => setAdding((open) => !open)}>
          <Plus aria-hidden="true" className="size-4" />
          {t('orders.customerFile.tasks.add')}
        </Button>
      </div>

      {adding && (
        <form
          className="space-y-2 rounded-lg border border-bambu-dark-tertiary p-3"
          onSubmit={(event) => {
            event.preventDefault();
            if (title.trim() === '') return;
            create.mutate();
          }}
        >
          <TextField
            value={title}
            placeholder={t('orders.customerFile.tasks.titleField')}
            aria-label={t('orders.customerFile.tasks.titleField')}
            className="w-full text-sm"
            onChange={(event) => setTitle(event.target.value)}
          />
          <TextArea
            value={details}
            placeholder={t('orders.customerFile.tasks.details')}
            aria-label={t('orders.customerFile.tasks.details')}
            rows={2}
            className="w-full text-sm"
            onChange={(event) => setDetails(event.target.value)}
          />
          <div className="flex flex-wrap items-center gap-2">
            <LegacyDatePicker
              value={dueDate}
              onValueChange={(value) => setDueDate(value)}
              aria-label={t('orders.customerFile.tasks.dueDate')}
            />
            <select
              value={kind}
              aria-label={t('orders.customerFile.tasks.kind')}
              className="rounded-md border border-bambu-dark-tertiary bg-bambu-dark-secondary px-2 py-1.5 text-sm"
              onChange={(event) => setKind(event.target.value as CustomerTaskKind)}
            >
              <option value="task">{kindLabel('task')}</option>
              <option value="follow_up">{kindLabel('follow_up')}</option>
            </select>
            <Button type="submit" size="sm" loading={create.isPending}>
              {t('common.save')}
            </Button>
            <Button type="button" variant="ghost" size="sm" onClick={() => setAdding(false)}>
              {t('common.cancel')}
            </Button>
          </div>
        </form>
      )}

      {tasks.isError && (
        <p role="alert" className="text-sm text-red-700 dark:text-red-300">
          {t('common.errorLoading')}
        </p>
      )}
      {!tasks.isLoading && !tasks.isError && items.length === 0 && (
        <p className="text-sm text-table-secondary">{t('orders.customerFile.tasks.empty')}</p>
      )}

      {items.length > 0 && (
        <table className="w-full text-sm">
          <thead className={tableHeaderClass}>
            <tr className={tableHeaderRowClass}>
              <th scope="col" className="px-4 py-3">{t('orders.customerFile.tasks.titleField')}</th>
              <th scope="col" className="px-4 py-3">{t('orders.customerFile.tasks.kind')}</th>
              <th scope="col" className="px-4 py-3">{t('orders.customerFile.tasks.dueDate')}</th>
              <th scope="col" className="px-4 py-3">{t('common.status')}</th>
              <th scope="col" className="px-4 py-3 text-right">{t('common.actions')}</th>
            </tr>
          </thead>
          <tbody>
            {items.map((task) => {
              const overdue = task.status === 'open' && task.due_date !== null && task.due_date < today;
              const actionLabel = task.status === 'done'
                ? t('orders.customerFile.tasks.reopen')
                : t('orders.customerFile.tasks.done');
              return (
                <tr key={task.id} className="border-b border-bambu-dark-tertiary/50 last:border-b-0">
                  <td className={tableBodyCellClass}>
                    <span className="text-white">{task.title}</span>
                    {task.details && <span className="block text-xs text-table-secondary">{task.details}</span>}
                  </td>
                  <td className={tableBodyCellClass}>{kindLabel(task.kind)}</td>
                  <td className={tableBodyCellClass}>
                    {task.due_date === null ? '—' : (
                      <span className="inline-flex items-center gap-1">
                        <CalendarClock aria-hidden="true" className="size-3.5" />
                        {task.due_date}
                        {overdue && <OrderStatus tone="danger">{t('common.overdue')}</OrderStatus>}
                      </span>
                    )}
                  </td>
                  <td className={tableBodyCellClass}>
                    <OrderStatus tone={tone(task.status)}>{statusLabel(task.status)}</OrderStatus>
                  </td>
                  <td className={`${tableBodyCellClass} text-right`}>
                    <Button
                      variant="ghost"
                      size="sm"
                      aria-label={`${actionLabel}: ${task.title}`}
                      loading={update.isPending && update.variables?.id === task.id}
                      onClick={() => update.mutate(task)}
                    >
                      {task.status === 'done'
                        ? <RotateCcw aria-hidden="true" className="size-4" />
                        : <Check aria-hidden="true" className="size-4" />}
                      {actionLabel}
                    </Button>
                    <Button
                      variant="ghost"
                      size="sm"
                      aria-label={`${t('common.delete')}: ${task.title}`}
                      loading={remove.isPending && remove.variables === task.id}
                      onClick={() => remove.mutate(task.id)}
                    >
                      <Trash2 aria-hidden="true" className="size-4" />
                    </Button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}

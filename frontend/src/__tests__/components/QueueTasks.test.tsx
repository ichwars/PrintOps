import { describe, expect, it } from 'vitest';
import { screen, within } from '@testing-library/react';
import { render } from '../utils';
import { QueueTasks } from '../../components/QueueTasks';
import type { Printer, PrintQueueItem } from '../../api/client';

function job(overrides: Partial<PrintQueueItem> = {}): PrintQueueItem {
  return {
    id: 1,
    printer_id: 1,
    target_model: null,
    target_location: null,
    archive_id: 1,
    library_file_id: null,
    archive_name: 'Benchy',
    status: 'pending',
    position: 1,
    scheduled_time: null,
    manual_start: false,
    filament_short: false,
    waiting_reason: null,
    wait_requires_attention: false,
    dispatching: false,
    ...overrides,
  } as PrintQueueItem;
}

function printer(id: number, name: string): Printer {
  return { id, name, is_active: true, require_plate_clear: false } as Printer;
}

function renderTasks(items: PrintQueueItem[], printers: Printer[]) {
  return render(
    <QueueTasks
      items={items}
      printers={printers}
      plateClearRequired={false}
      statusByPrinter={new Map()}
      now={Date.now()}
      canEdit={() => false}
      onEdit={() => {}}
      onStart={() => {}}
      startPending={false}
    />,
  );
}

describe('QueueTasks trash entries (#747)', () => {
  it('asks to restore a trashed file and names no other wait', () => {
    renderTasks(
      [job({ trashed_file: 'benchy.3mf', filament_short: true, waiting_reason: 'Insufficient filament' })],
      [printer(1, 'Alpha')],
    );

    const group = screen.getByRole('region', { name: 'Alpha' });
    expect(within(group).getByText('Benchy')).toBeInTheDocument();
    expect(within(group).getByText(/benchy\.3mf/)).toBeInTheDocument();
    expect(within(group).getByRole('link', { name: 'Open trash' })).toHaveAttribute('href', '/files/trash');
    expect(within(group).queryByText('Insufficient filament for the assigned spool')).not.toBeInTheDocument();
  });

  it('follows the job to its new printer', () => {
    const { rerender } = renderTasks([job({ trashed_file: 'benchy.3mf' })], [printer(1, 'Alpha'), printer(2, 'Beta')]);
    expect(within(screen.getByRole('region', { name: 'Alpha' })).getByText(/benchy\.3mf/)).toBeInTheDocument();

    rerender(
      <QueueTasks
        items={[job({ printer_id: 2, trashed_file: 'benchy.3mf' })]}
        printers={[printer(1, 'Alpha'), printer(2, 'Beta')]}
        plateClearRequired={false}
        statusByPrinter={new Map()}
        now={Date.now()}
        canEdit={() => false}
        onEdit={() => {}}
        onStart={() => {}}
        startPending={false}
      />,
    );

    expect(screen.queryByRole('region', { name: 'Alpha' })).not.toBeInTheDocument();
    expect(within(screen.getByRole('region', { name: 'Beta' })).getByText(/benchy\.3mf/)).toBeInTheDocument();
  });

  it('lists a model job under its model when its file is trashed', () => {
    renderTasks([job({ printer_id: null, target_model: 'P1S', trashed_file: 'a.3mf' })], []);

    const group = screen.getByRole('region', { name: 'Any P1S' });
    expect(within(group).getByRole('link', { name: 'Open trash' })).toHaveAttribute('href', '/files/trash');
  });

  it('treats an empty file name as trashed and offers no start', () => {
    render(
      <QueueTasks
        items={[job({
          trashed_file: '',
          manual_start: true,
          filament_short: true,
          waiting_reason: 'Insufficient filament for the assigned spool',
          wait_requires_attention: true,
        })]}
        printers={[printer(1, 'Alpha')]}
        plateClearRequired={false}
        statusByPrinter={new Map()}
        now={Date.now()}
        canEdit={() => true}
        onEdit={() => {}}
        onStart={() => {}}
        startPending={false}
      />,
    );

    const group = screen.getByRole('region', { name: 'Alpha' });
    expect(within(group).getByRole('link', { name: 'Open trash' })).toHaveAttribute('href', '/files/trash');
    expect(within(group).queryByText('Insufficient filament for the assigned spool')).not.toBeInTheDocument();
    expect(within(group).queryByRole('button', { name: 'Start Print' })).not.toBeInTheDocument();
  });

  it('offers the start for a staged job that is not trashed', () => {
    render(
      <QueueTasks
        items={[job({ trashed_file: null, manual_start: true })]}
        printers={[printer(1, 'Alpha')]}
        plateClearRequired={false}
        statusByPrinter={new Map()}
        now={Date.now()}
        canEdit={() => true}
        onEdit={() => {}}
        onStart={() => {}}
        startPending={false}
      />,
    );

    const group = screen.getByRole('region', { name: 'Alpha' });
    expect(within(group).getByRole('button', { name: 'Start Print' })).toBeInTheDocument();
  });
});

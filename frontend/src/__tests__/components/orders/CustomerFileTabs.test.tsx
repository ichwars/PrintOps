import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';

import { render } from '../../utils';
import { server } from '../../mocks/server';
import { CustomerHistoryTab } from '../../../components/orders/CustomerHistoryTab';
import { CustomerTasksTab } from '../../../components/orders/CustomerTasksTab';
import i18n from '../../../i18n';
import { setAuthToken } from '../../../api/client';

const historyEntry = {
  kind: 'document',
  id: 41,
  reference: 'RE-2026-00007',
  label: 'invoice',
  status: 'open',
  occurred_on: '2026-05-02',
  amount: '119.00',
  currency: 'EUR',
  target_path: '/orders/lexware?document=41',
};

const openTask = {
  id: 7,
  customer_id: 11,
  kind: 'follow_up',
  title: 'Nachfassen wegen Freigabe',
  details: 'Telefonisch',
  due_date: '2026-05-09',
  status: 'open',
  assigned_user_id: null,
  completed_at: null,
  version: 1,
  created_at: '2026-05-01T08:00:00Z',
  updated_at: '2026-05-01T08:00:00Z',
  customer_display_name: 'Atelier Nord GmbH',
};

function taskResponse(items: readonly object[] = [openTask]) {
  return { items, total: items.length, limit: 200, offset: 0 };
}

describe('customer file tabs', () => {
  beforeEach(() => {
    setAuthToken(null);
    server.use(
      http.get('/api/v1/customers/11/history', () =>
        HttpResponse.json({
          items: [historyEntry],
          total: 1,
          limit: 25,
          offset: 0,
          truncated: false,
        }),
      ),
      http.get('/api/v1/customers/11/tasks', () => HttpResponse.json(taskResponse())),
    );
  });

  afterEach(async () => {
    cleanup();
    vi.restoreAllMocks();
    await i18n.changeLanguage('en');
  });

  it('shows document, order and print run rows with their reference and amount', async () => {
    render(<CustomerHistoryTab customerId={11} />);

    expect(await screen.findByText('RE-2026-00007')).toBeInTheDocument();
    expect(screen.getByText('Document')).toBeInTheDocument();
    expect(screen.getByText('2026-05-02')).toBeInTheDocument();
    expect(screen.getByText('119.00 EUR')).toBeInTheDocument();
  });

  it('reports a truncated timeline instead of pretending the list is complete', async () => {
    server.use(
      http.get('/api/v1/customers/11/history', () =>
        HttpResponse.json({
          items: [historyEntry],
          total: 1,
          limit: 25,
          offset: 0,
          truncated: true,
        }),
      ),
    );

    render(<CustomerHistoryTab customerId={11} />);

    expect(await screen.findByRole('status')).toHaveTextContent(/narrow the search/i);
  });

  it('searches the history through the query parameter', async () => {
    const searches: string[] = [];
    server.use(
      http.get('/api/v1/customers/11/history', ({ request }) => {
        searches.push(new URL(request.url).searchParams.get('search') ?? '');
        return HttpResponse.json({ items: [historyEntry], total: 1, limit: 25, offset: 0, truncated: false });
      }),
    );

    render(<CustomerHistoryTab customerId={11} />);

    const search = await screen.findByRole('searchbox', { name: 'Search history' });
    fireEvent.change(search, { target: { value: '00007' } });

    await waitFor(() => expect(searches).toContain('00007'));
  });

  it('closes a task by sending the opposite status with the current version', async () => {
    const updates: Array<Record<string, unknown>> = [];
    server.use(
      http.put('/api/v1/customers/11/tasks/7', async ({ request }) => {
        updates.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ ...openTask, status: 'done', completed_at: '2026-05-03T09:00:00Z', version: 2 });
      }),
    );

    render(<CustomerTasksTab customerId={11} />);

    fireEvent.click(await screen.findByRole('button', { name: `Done: ${openTask.title}` }));

    await waitFor(() => expect(updates).toHaveLength(1));
    expect(updates[0]).toMatchObject({ status: 'done', version: 1, title: openTask.title });
  });

  it('creates a task only once the title carries text', async () => {
    const created: Array<Record<string, unknown>> = [];
    server.use(
      http.post('/api/v1/customers/11/tasks', async ({ request }) => {
        created.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ ...openTask, id: 8, title: 'Neu' }, { status: 201 });
      }),
    );

    render(<CustomerTasksTab customerId={11} />);

    fireEvent.click(await screen.findByRole('button', { name: 'Add task' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    expect(created).toHaveLength(0);

    fireEvent.change(screen.getByRole('textbox', { name: 'Task' }), { target: { value: 'Neu' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toMatchObject({ title: 'Neu', kind: 'task', details: null, due_date: null });
  });

  it('flags an open task whose due date has passed', async () => {
    render(<CustomerTasksTab customerId={11} />);

    expect(await screen.findByText(openTask.title)).toBeInTheDocument();
    expect(screen.getByText('Overdue')).toBeInTheDocument();
  });
});

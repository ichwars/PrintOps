/**
 * The group-as-batch modal can link the new batch to a customer order (#632).
 * The selector only offers orders that can still take production, and a batch
 * without a selected order stays exactly as it was before.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';

import { render } from '../utils';
import { server } from '../mocks/server';
import { GroupBatchModal } from '../../components/GroupBatchModal';

const t = (key: string) => key;

const order = (id: number, number: string, status: 'active' | 'cancelled') => ({
  id,
  business_profile_id: 1,
  customer_id: null,
  offer_id: id,
  project_id: id,
  number,
  status,
  accepted_snapshot: {},
  created_at: '2026-09-01T08:00:00Z',
  updated_at: '2026-09-01T08:00:00Z',
  reservations: [],
});

function respondWithOrders(orders: unknown[]) {
  server.use(http.get('/api/v1/orders', () => HttpResponse.json(orders)));
}

function renderModal(onSave = vi.fn(), onClose = vi.fn()) {
  render(<GroupBatchModal itemCount={2} defaultName="Widgets" isSaving={false} onSave={onSave} onClose={onClose} t={t} />);
  return { onSave, onClose };
}

describe('GroupBatchModal order link (#632)', () => {
  beforeEach(() => {
    respondWithOrders([]);
  });

  it('offers open orders and hands the chosen order to the batch', async () => {
    respondWithOrders([order(7, 'AUF-2026-00007', 'active'), order(8, 'AUF-2026-00008', 'cancelled')]);
    const { onSave } = renderModal();
    const user = userEvent.setup();

    await waitFor(() => expect(screen.getByRole('combobox', { name: t('queue.batch.orderLabel') })).toBeInTheDocument());
    await user.click(screen.getByRole('combobox', { name: t('queue.batch.orderLabel') }));

    // A cancelled order cannot take new production, so it is not offered.
    expect(screen.getByRole('option', { name: 'AUF-2026-00007' })).toBeInTheDocument();
    expect(screen.queryByRole('option', { name: 'AUF-2026-00008' })).not.toBeInTheDocument();

    await user.click(screen.getByRole('option', { name: 'AUF-2026-00007' }));
    await user.click(screen.getByRole('button', { name: t('queue.batch.create') }));

    expect(onSave).toHaveBeenCalledWith('Widgets', false, 7);
  });

  it('creates an unlinked batch when no order is chosen', async () => {
    respondWithOrders([order(7, 'AUF-2026-00007', 'active')]);
    const { onSave } = renderModal();
    const user = userEvent.setup();

    await waitFor(() => expect(screen.getByRole('combobox', { name: t('queue.batch.orderLabel') })).toBeInTheDocument());
    await user.click(screen.getByRole('button', { name: t('queue.batch.create') }));

    expect(onSave).toHaveBeenCalledWith('Widgets', false, null);
  });

  it('hides the selector when the user cannot see any order', async () => {
    respondWithOrders([]);
    renderModal();

    await waitFor(() => expect(screen.getByRole('button', { name: t('queue.batch.create') })).toBeInTheDocument());
    expect(screen.queryByRole('combobox', { name: t('queue.batch.orderLabel') })).not.toBeInTheDocument();
  });
});

/// <reference types="@testing-library/jest-dom" />

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useNavigate } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { ordersApi, type OrderDetail } from '../../api/offers';
import i18n from '../../i18n';
import { OrderDetailPage } from '../../pages/OrderDetailPage';

vi.mock('../../api/offers', () => ({
  ordersApi: { get: vi.fn(), getProduction: vi.fn(), issueSmallPart: vi.fn(), reconcileFilament: vi.fn(), cancel: vi.fn() },
}));
vi.mock('../../contexts/AuthContext', () => ({
  useAuth: () => ({ hasPermission: () => true }),
}));

const allocation = {
  id: 7,
  inventory_backend: 'internal',
  spool_id: 3,
  external_spool_id: null,
  small_part_id: null,
  allocated_quantity: '120.000000',
  consumed_quantity: '0.000000',
};

const order: OrderDetail = {
  id: 1,
  business_profile_id: 1,
  customer_id: null,
  offer_id: 4,
  project_id: 2,
  number: 'AUF-2026-00001',
  status: 'active',
  accepted_snapshot: {},
  created_at: '2026-07-18T12:00:00Z',
  updated_at: '2026-07-18T12:00:00Z',
  customer_display_name: null,
  confirmation: null,
  reservations: [
    {
      id: 5,
      source_key: 'plate-one',
      resource_kind: 'filament',
      material_code: 'PETG',
      requested_quantity: '120.000000',
      unit_code: 'GRM',
      status: 'active',
      released_at: null,
      allocations: [allocation],
    },
  ],
};

function GoToOrderButton({ orderId }: { orderId: number }) {
  const navigate = useNavigate();
  return <button type="button" onClick={() => navigate(`/orders/${orderId}`)}>Open order {orderId}</button>;
}

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  return render(
    <MemoryRouter initialEntries={['/orders/1']}>
      <QueryClientProvider client={client}>
        <Routes>
          <Route path="/orders/:id" element={<OrderDetailPage />} />
        </Routes>
        <GoToOrderButton orderId={2} />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

async function mountWithQuantity(quantity: string) {
  const view = mount();
  fireEvent.change(await screen.findByLabelText('Quantity'), { target: { value: quantity } });
  return view;
}

function deferred<T>() {
  let resolve: (value: T) => void = () => {};
  const promise = new Promise<T>((resolveFunction) => {
    resolve = resolveFunction;
  });
  return { promise, resolve };
}

describe('OrderDetailPage reservation commands', () => {
  beforeEach(async () => {
    vi.resetAllMocks();
    await i18n.changeLanguage('en');
    vi.mocked(ordersApi.get).mockResolvedValue(order);
    vi.mocked(ordersApi.getProduction).mockResolvedValue({
      order_id: 1,
      good_quantity: 0,
      reject_quantity: 0,
      unconfirmed_runs: 0,
    } as Awaited<ReturnType<typeof ordersApi.getProduction>>);
  });

  it('books a double clicked reservation command only once', async () => {
    const pending = deferred<OrderDetail>();
    vi.mocked(ordersApi.reconcileFilament).mockReturnValue(pending.promise);
    await mountWithQuantity('72');

    const button = screen.getByRole('button', { name: /Reconcile/ });
    fireEvent.click(button);
    fireEvent.click(button);

    await waitFor(() => expect(ordersApi.reconcileFilament).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(button).toBeDisabled());

    pending.resolve(order);
    await waitFor(() => expect(screen.getByLabelText('Quantity')).toHaveValue(null));
    expect(ordersApi.reconcileFilament).toHaveBeenCalledTimes(1);

    vi.mocked(ordersApi.reconcileFilament).mockResolvedValueOnce(order);
    fireEvent.change(screen.getByLabelText('Quantity'), { target: { value: '48' } });
    fireEvent.click(button);
    await waitFor(() => expect(ordersApi.reconcileFilament).toHaveBeenCalledTimes(2));
    const [firstKey, secondKey] = vi.mocked(ordersApi.reconcileFilament).mock.calls.map((call) => call[3]);
    expect(secondKey).not.toBe(firstKey);
  });

  it('reuses the idempotency key when a failed command is retried unchanged', async () => {
    vi.mocked(ordersApi.reconcileFilament).mockRejectedValueOnce(new Error('network down'));
    vi.mocked(ordersApi.reconcileFilament).mockResolvedValueOnce(order);
    await mountWithQuantity('72');

    fireEvent.click(screen.getByRole('button', { name: /Reconcile/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('network down');
    fireEvent.click(screen.getByRole('button', { name: /Reconcile/ }));

    await waitFor(() => expect(ordersApi.reconcileFilament).toHaveBeenCalledTimes(2));
    const [firstKey, secondKey] = vi.mocked(ordersApi.reconcileFilament).mock.calls.map((call) => call[3]);
    expect(secondKey).toBe(firstKey);
  });

  it('uses a new idempotency key when the quantity changed after a failure', async () => {
    vi.mocked(ordersApi.reconcileFilament).mockRejectedValueOnce(new Error('network down'));
    vi.mocked(ordersApi.reconcileFilament).mockResolvedValueOnce(order);
    await mountWithQuantity('72');

    fireEvent.click(screen.getByRole('button', { name: /Reconcile/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('network down');
    fireEvent.change(screen.getByLabelText('Quantity'), { target: { value: '48' } });
    fireEvent.click(screen.getByRole('button', { name: /Reconcile/ }));

    await waitFor(() => expect(ordersApi.reconcileFilament).toHaveBeenCalledTimes(2));
    const [firstKey, secondKey] = vi.mocked(ordersApi.reconcileFilament).mock.calls.map((call) => call[3]);
    expect(secondKey).not.toBe(firstKey);
  });

  it('cancels a double clicked order only once', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const pending = deferred<OrderDetail>();
    vi.mocked(ordersApi.cancel).mockReturnValue(pending.promise);
    mount();

    const button = await screen.findByRole('button', { name: 'Cancel' });
    fireEvent.click(button);
    fireEvent.click(button);

    await waitFor(() => expect(ordersApi.cancel).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(button).toBeDisabled());
    pending.resolve({ ...order, status: 'cancelled' });
    await waitFor(() => expect(ordersApi.cancel).toHaveBeenCalledTimes(1));
  });

  it('retries a cancel of another order with a new idempotency key', async () => {
    vi.spyOn(window, 'confirm').mockReturnValue(true);
    const otherOrder: OrderDetail = { ...order, id: 2, number: 'AUF-2026-00002' };
    vi.mocked(ordersApi.get).mockImplementation(async (id: number) => (id === 2 ? otherOrder : order));
    vi.mocked(ordersApi.cancel).mockRejectedValueOnce(new Error('network down'));
    vi.mocked(ordersApi.cancel).mockResolvedValueOnce(otherOrder);
    mount();

    fireEvent.click(await screen.findByRole('button', { name: 'Cancel' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('network down');

    fireEvent.click(screen.getByRole('button', { name: 'Open order 2' }));
    expect(await screen.findByText('AUF-2026-00002')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));

    await waitFor(() => expect(ordersApi.cancel).toHaveBeenCalledTimes(2));
    const [[firstOrderId, firstKey], [secondOrderId, secondKey]] = vi.mocked(ordersApi.cancel).mock.calls;
    expect([firstOrderId, secondOrderId]).toEqual([1, 2]);
    expect(secondKey).not.toBe(firstKey);
  });

  it('keeps the way back to the offer list as a real link with a visible label (#540)', async () => {
    mount();

    const back = await screen.findByRole('link', { name: 'Back to offers' });
    expect(back).toHaveAttribute('href', '/orders/offers');
  });
});

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { useQuery } from '@tanstack/react-query';
import { Link, useParams, useSearchParams } from 'react-router';
import { ArrowLeft, ContactRound, Receipt } from 'lucide-react';

import { api } from '../api/client';
import { OrderHeader, orderPageClass, orderPanelClass } from '../components/orders/OrderLayout';
import { BatchInvoiceDialog } from '../components/orders/BatchInvoiceDialog';
import { CustomerHistoryTab } from '../components/orders/CustomerHistoryTab';
import { CustomerTasksTab } from '../components/orders/CustomerTasksTab';
import { Button, Tabs } from '../components/ui';

type CustomerFileTab = 'history' | 'tasks';

export default function CustomerFilePage() {
  const { t } = useTranslation();
  const params = useParams();
  const [searchParams, setSearchParams] = useSearchParams();
  const [batchInvoiceOpen, setBatchInvoiceOpen] = useState(false);
  const customerId = Number(params.id);
  const customer = useQuery({
    queryKey: ['customer', customerId],
    queryFn: () => api.getCustomer(customerId),
    enabled: Number.isFinite(customerId) && customerId > 0,
  });

  const tab: CustomerFileTab = searchParams.get('tab') === 'tasks' ? 'tasks' : 'history';
  const setTab = (next: CustomerFileTab) => {
    const updated = new URLSearchParams(searchParams);
    updated.set('tab', next);
    setSearchParams(updated, { replace: true });
  };

  const contacts = customer.data?.contacts ?? [];
  const primary = contacts.find((contact) => contact.is_primary) ?? contacts[0];
  const defaultAddress = customer.data?.addresses.find((address) => address.is_default) ?? customer.data?.addresses[0];
  const contactName = primary === undefined
    ? '—'
    : [primary.first_name, primary.last_name].filter(Boolean).join(' ') || primary.email || '—';

  return (
    <div className={orderPageClass}>
      <OrderHeader
        icon={ContactRound}
        title={customer.data?.display_name ?? t('orders.customerFile.title')}
        description={t('orders.customerFile.subtitle')}
      >
        <Button variant="secondary" size="sm" onClick={() => setBatchInvoiceOpen(true)}>
          <Receipt aria-hidden="true" className="size-4" />
          {t('orders.customerFile.batchInvoice.open')}
        </Button>
        <Link
          to="/orders/customers"
          className="inline-flex items-center gap-1.5 text-sm text-table-secondary hover:text-white"
        >
          <ArrowLeft aria-hidden="true" className="size-4" />
          {t('common.back')}
        </Link>
      </OrderHeader>

      {batchInvoiceOpen && (
        <BatchInvoiceDialog customerId={customerId} onClose={() => setBatchInvoiceOpen(false)} />
      )}

      {customer.isError && <p role="alert" className={`${orderPanelClass} text-sm`}>{t('common.errorLoading')}</p>}

      <div className={orderPanelClass}>
        <dl className="grid grid-cols-1 gap-3 text-sm sm:grid-cols-3">
          <div>
            <dt className="text-xs text-table-secondary">{t('orders.customerFile.account')}</dt>
            <dd className="text-white">{customer.data?.accounts[0]?.number ?? '—'}</dd>
          </div>
          <div>
            <dt className="text-xs text-table-secondary">{t('orders.customerFile.contact')}</dt>
            <dd className="text-white">{contactName}</dd>
          </div>
          <div>
            <dt className="text-xs text-table-secondary">{t('orders.customerFile.city')}</dt>
            <dd className="text-white">{defaultAddress?.city ?? '—'}</dd>
          </div>
        </dl>
      </div>

      <Tabs<CustomerFileTab>
        value={tab}
        onValueChange={setTab}
        ariaLabel={t('orders.customerFile.title')}
        items={[
          {
            value: 'history',
            label: t('orders.customerFile.tabs.history'),
            content: <CustomerHistoryTab customerId={customerId} />,
          },
          {
            value: 'tasks',
            label: t('orders.customerFile.tabs.tasks'),
            content: <CustomerTasksTab customerId={customerId} />,
          },
        ]}
      />
    </div>
  );
}

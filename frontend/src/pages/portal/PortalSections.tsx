import { useState, type FormEvent } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';

import { Button } from '../../components/Button';
import { TextField } from '../../components/ui';
import { portalApi, type PortalPayment, type PortalOrder } from '../../api/portal';
import { formatDate, formatMoney, MIN_PASSWORD, sortRows, statusLabelKey, useTableSort } from './portalLogic';
import { SortableHeader } from './portalShared';

const tableFrame = 'min-w-0 overflow-clip rounded-lg border border-bambu-dark-tertiary bg-bambu-dark-secondary';
const cell = 'px-4 py-3 align-middle text-table-secondary';
const header = 'bg-bambu-dark-tertiary/60 text-table-secondary';

// Payment methods are fixed codes; PayPal stays a brand name in every language.
const METHOD_LABELS: Record<string, string> = {
  bank_transfer: 'portal.methodBankTransfer',
  cash: 'portal.methodCash',
  card: 'portal.methodCard',
  other: 'portal.methodOther',
};

function methodLabel(translate: TFunction, method: string): string {
  const key = METHOD_LABELS[method];
  if (key) return translate(key);
  return method === 'paypal' ? 'PayPal' : method;
}

export function PortalOrdersSection() {
  const { t, i18n } = useTranslation();
  const locale = i18n.language;
  const orders = useQuery({ queryKey: ['portal', 'orders'], queryFn: portalApi.orders });
  const { sort, toggle, direction } = useTableSort('orders', { key: 'created_on', direction: 'desc' });

  const rows = sortRows<PortalOrder>(
    orders.data ?? [],
    sort,
    (row, key) => {
      switch (key) {
        case 'number':
          return row.number;
        case 'document_count':
          return row.document_count;
        case 'open_amount':
          return Number(row.open_amount);
        case 'status':
          return row.status;
        default:
          return row.created_on;
      }
    },
    locale,
  );

  return (
    <section className="space-y-4">
      <div>
        <h1 className="text-2xl font-bold">{t('portal.ordersTitle')}</h1>
        <p className="mt-1 text-base text-table-secondary">{t('portal.ordersSubtitle')}</p>
      </div>
      {orders.isLoading ? (
        <p className="text-sm text-table-secondary">{t('common.loading')}</p>
      ) : orders.isError ? (
        <p className="text-sm text-red-600 dark:text-red-400">{t('common.errorLoading')}</p>
      ) : rows.length === 0 ? (
        <p className="text-sm text-table-secondary">{t('portal.empty')}</p>
      ) : (
        <div className={tableFrame}>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className={header}>
                <tr className="border-b border-bambu-dark-tertiary">
                  <SortableHeader label={t('portal.colOrder')} direction={direction('number')} onSort={() => toggle('number')} />
                  <SortableHeader label={t('portal.colDate')} direction={direction('created_on')} onSort={() => toggle('created_on', 'desc')} />
                  <SortableHeader label={t('portal.colPositions')} direction={direction('document_count')} onSort={() => toggle('document_count', 'desc')} align="right" />
                  <SortableHeader label={t('portal.colOpen')} direction={direction('open_amount')} onSort={() => toggle('open_amount', 'desc')} align="right" />
                  <SortableHeader label={t('portal.colStatus')} direction={direction('status')} onSort={() => toggle('status')} />
                </tr>
              </thead>
              <tbody>
                {rows.map((order) => (
                  <tr key={order.id} className="border-b border-bambu-dark-tertiary/50 last:border-b-0 hover:bg-bambu-dark-tertiary/30">
                    <td className={cell}>
                      <span className="font-mono text-white">{order.number}</span>
                    </td>
                    <td className={`${cell} whitespace-nowrap tabular-nums`}>{formatDate(order.created_on, locale)}</td>
                    <td className={`${cell} whitespace-nowrap text-right tabular-nums`}>{order.document_count}</td>
                    <td className={`${cell} whitespace-nowrap text-right tabular-nums`}>
                      {formatMoney(order.open_amount, order.currency, locale)}
                    </td>
                    <td className={cell}>{t(statusLabelKey(order.status))}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
}

export function PortalPaymentsSection() {
  const { t, i18n } = useTranslation();
  const locale = i18n.language;
  const payments = useQuery({ queryKey: ['portal', 'payments'], queryFn: portalApi.payments });
  const { sort, toggle, direction } = useTableSort('payments', { key: 'paid_at', direction: 'desc' });

  const rows = sortRows<PortalPayment>(
    payments.data ?? [],
    sort,
    (row, key) => {
      switch (key) {
        case 'document':
          return row.document_number;
        case 'amount':
          return Number(row.amount);
        case 'method':
          return methodLabel(t, row.method);
        case 'reference':
          return row.reference;
        default:
          return row.paid_at;
      }
    },
    locale,
  );

  return (
    <section className="space-y-4">
      <div>
        <h1 className="text-2xl font-bold">{t('portal.paymentsTitle')}</h1>
        <p className="mt-1 text-base text-table-secondary">{t('portal.paymentsSubtitle')}</p>
      </div>
      {payments.isLoading ? (
        <p className="text-sm text-table-secondary">{t('common.loading')}</p>
      ) : payments.isError ? (
        <p className="text-sm text-red-600 dark:text-red-400">{t('common.errorLoading')}</p>
      ) : rows.length === 0 ? (
        <p className="text-sm text-table-secondary">{t('portal.empty')}</p>
      ) : (
        <div className={tableFrame}>
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className={header}>
                <tr className="border-b border-bambu-dark-tertiary">
                  <SortableHeader label={t('portal.colDate')} direction={direction('paid_at')} onSort={() => toggle('paid_at', 'desc')} />
                  <SortableHeader label={t('portal.colDocument')} direction={direction('document')} onSort={() => toggle('document')} />
                  <SortableHeader label={t('portal.colAmount')} direction={direction('amount')} onSort={() => toggle('amount', 'desc')} align="right" />
                  <SortableHeader label={t('portal.colMethod')} direction={direction('method')} onSort={() => toggle('method')} />
                  <SortableHeader label={t('portal.colReference')} direction={direction('reference')} onSort={() => toggle('reference')} />
                </tr>
              </thead>
              <tbody>
                {rows.map((payment) => (
                  <tr key={payment.id} className="border-b border-bambu-dark-tertiary/50 last:border-b-0 hover:bg-bambu-dark-tertiary/30">
                    <td className={`${cell} whitespace-nowrap tabular-nums`}>{formatDate(payment.paid_at, locale)}</td>
                    <td className={cell}>
                      <span className="font-mono text-white">{payment.document_number ?? '—'}</span>
                    </td>
                    <td className={`${cell} whitespace-nowrap text-right tabular-nums`}>
                      {formatMoney(payment.amount, payment.currency, locale)}
                    </td>
                    <td className={cell}>{methodLabel(t, payment.method)}</td>
                    <td className={cell}>{payment.reference ?? '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </section>
  );
}

export function PortalDataSection() {
  const { t } = useTranslation();
  const me = useQuery({ queryKey: ['portal', 'me'], queryFn: portalApi.me });
  const [street, setStreet] = useState('');
  const [postalCode, setPostalCode] = useState('');
  const [city, setCity] = useState('');
  const [phone, setPhone] = useState('');
  const [email, setEmail] = useState('');
  const [billingState, setBillingState] = useState<'idle' | 'busy' | 'sent' | 'failed'>('idle');
  const [emailState, setEmailState] = useState<'idle' | 'busy' | 'sent' | 'failed'>('idle');
  const [phoneState, setPhoneState] = useState<'idle' | 'busy' | 'saved' | 'failed'>('idle');

  if (me.isLoading) return <p className="text-sm text-table-secondary">{t('common.loading')}</p>;
  if (me.isError || !me.data) return <p className="text-sm text-red-600 dark:text-red-400">{t('common.errorLoading')}</p>;

  const data = me.data;
  const currentStreet = street || data.billing?.street || '';
  const currentPostalCode = postalCode || data.billing?.postal_code || '';
  const currentCity = city || data.billing?.city || '';
  const currentPhone = phone || data.phone || '';
  const currentEmail = email || data.email;

  async function request(kind: 'billing' | 'email') {
    const setRequestState = kind === 'billing' ? setBillingState : setEmailState;
    setRequestState('busy');
    try {
      const payload =
        kind === 'billing'
          ? ({ kind, street: currentStreet, postal_code: currentPostalCode, city: currentCity } as const)
          : ({ kind, email: currentEmail } as const);
      await portalApi.requestChange(payload);
      setRequestState('sent');
    } catch {
      setRequestState('failed');
    }
  }

  // A phone number reaches no document, so it is the one field that saves at once.
  async function savePhone() {
    setPhoneState('busy');
    try {
      await portalApi.updatePhone(currentPhone.trim() || null);
      setPhoneState('saved');
    } catch {
      setPhoneState('failed');
    }
  }

  return (
    <section className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">{t('portal.dataTitle')}</h1>
        <p className="mt-1 text-base text-table-secondary">{t('portal.dataSubtitle')}</p>
      </div>

      <div className="rounded-lg border border-bambu-dark-tertiary bg-bambu-dark-secondary p-4">
        <div className="mb-3 flex items-center justify-between gap-3">
          <h2 className="text-sm font-semibold">{t('portal.lockedSection')}</h2>
          <span className="text-xs text-bambu-gray">{t('portal.lockedHint')}</span>
        </div>
        <div className="grid gap-4 sm:grid-cols-3">
          <TextField label={t('portal.fieldName')} value={data.display_name} readOnly disabled />
          <TextField label={t('portal.fieldCompany')} value={data.company_name ?? '—'} readOnly disabled />
          <TextField label={t('portal.fieldVat')} value={data.vat_id ?? '—'} readOnly disabled />
        </div>
      </div>

      <div className="rounded-lg border border-bambu-dark-tertiary bg-bambu-dark-secondary p-4">
        <h2 className="text-sm font-semibold">{t('portal.billing')}</h2>
        <p className="mb-3 text-xs text-bambu-gray">{t('portal.billingHint')}</p>
        <div className="grid gap-4 sm:grid-cols-3">
          <TextField label={t('portal.fieldStreet')} value={currentStreet} onValueChange={setStreet} />
          <TextField label={t('portal.fieldPostal')} value={currentPostalCode} onValueChange={setPostalCode} />
          <TextField label={t('portal.fieldCity')} value={currentCity} onValueChange={setCity} />
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <Button type="button" loading={billingState === 'busy'} onClick={() => void request('billing')}>
            {t('portal.request')}
          </Button>
          {billingState === 'sent' && (
            <span className="text-sm text-green-700 dark:text-green-300">{t('portal.requested')}</span>
          )}
          {billingState === 'failed' && (
            <span className="text-sm text-red-600 dark:text-red-400">{t('common.error')}</span>
          )}
        </div>
      </div>

      <div className="rounded-lg border border-bambu-dark-tertiary bg-bambu-dark-secondary p-4">
        <h2 className="text-sm font-semibold">{t('portal.delivery')}</h2>
        <p className="mb-3 text-xs text-bambu-gray">{t('portal.deliveryHint')}</p>
        <div className="grid gap-4 sm:grid-cols-2">
          <TextField label={t('portal.fieldStreet')} value={data.delivery?.street ?? data.billing?.street ?? ''} readOnly disabled />
          <TextField
            label={t('portal.fieldCity')}
            value={[data.delivery?.postal_code ?? data.billing?.postal_code, data.delivery?.city ?? data.billing?.city]
              .filter(Boolean)
              .join(' ')}
            readOnly
            disabled
          />
        </div>
      </div>

      <div className="rounded-lg border border-bambu-dark-tertiary bg-bambu-dark-secondary p-4">
        <div className="grid gap-4 sm:grid-cols-2">
          <div className="space-y-3">
            <TextField
              label={t('portal.fieldPhone')}
              value={currentPhone}
              onValueChange={setPhone}
              helperText={t('portal.phoneHint')}
            />
            <div className="flex flex-wrap items-center gap-2">
              <Button type="button" loading={phoneState === 'busy'} onClick={() => void savePhone()}>
                {t('portal.save')}
              </Button>
              {phoneState === 'saved' && (
                <span className="text-sm text-green-700 dark:text-green-300">{t('portal.saved')}</span>
              )}
              {phoneState === 'failed' && (
                <span className="text-sm text-red-600 dark:text-red-400">{t('common.error')}</span>
              )}
            </div>
          </div>
          <TextField
            label={t('portal.fieldEmail')}
            type="email"
            value={currentEmail}
            onValueChange={setEmail}
            helperText={t('portal.emailHint')}
          />
        </div>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <Button type="button" loading={emailState === 'busy'} onClick={() => void request('email')}>
            {t('portal.request')}
          </Button>
          {emailState === 'sent' && (
            <span className="text-sm text-green-700 dark:text-green-300">{t('portal.requested')}</span>
          )}
          {emailState === 'failed' && (
            <span className="text-sm text-red-600 dark:text-red-400">{t('common.error')}</span>
          )}
        </div>
        <p className="mt-3 text-xs text-bambu-gray">{t('portal.futureNote')}</p>
      </div>
    </section>
  );
}

export function PortalAccessSection({ onSignedOut }: { onSignedOut: () => void }) {
  const { t } = useTranslation();
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [repeat, setRepeat] = useState('');
  const [password, setPassword] = useState('');
  const [state, setState] = useState<'idle' | 'busy' | 'failed'>('idle');
  const [closeState, setCloseState] = useState<'idle' | 'busy' | 'failed'>('idle');

  async function changePassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setState('busy');
    try {
      await portalApi.changePassword(current, next);
      // The backend ends every session, this one included: the old cookie is
      // dead, so the page must not keep a dashboard that cannot load anything.
      setCurrent('');
      setNext('');
      setRepeat('');
      onSignedOut();
    } catch {
      setState('failed');
    }
  }

  async function closeAccess(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setCloseState('busy');
    try {
      await portalApi.closeAccess(password);
      // The account is gone: the page hands the visitor back to the sign-in form.
      onSignedOut();
    } catch {
      setCloseState('failed');
    }
  }

  return (
    <section className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">{t('portal.accessTitle')}</h1>
        <p className="mt-1 text-base text-table-secondary">{t('portal.accessSubtitle')}</p>
      </div>

      <form onSubmit={changePassword} className="space-y-4 rounded-lg border border-bambu-dark-tertiary bg-bambu-dark-secondary p-4">
        <h2 className="text-sm font-semibold">{t('portal.passwordTitle')}</h2>
        <div className="grid gap-4 sm:grid-cols-3">
          <TextField
            label={t('changePassword.currentPassword')}
            type="password"
            autoComplete="current-password"
            value={current}
            onValueChange={setCurrent}
          />
          <TextField
            label={t('changePassword.newPassword')}
            type="password"
            autoComplete="new-password"
            value={next}
            onValueChange={setNext}
            helperText={t('portal.passwordRule', { min: MIN_PASSWORD })}
          />
          <TextField
            label={t('changePassword.confirmPassword')}
            type="password"
            autoComplete="new-password"
            value={repeat}
            onValueChange={setRepeat}
          />
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <Button type="submit" loading={state === 'busy'} disabled={next.length < MIN_PASSWORD || next !== repeat || !current}>
            {t('changePassword.title')}
          </Button>
          {state === 'failed' && <span className="text-sm text-red-600 dark:text-red-400">{t('changePassword.failed')}</span>}
        </div>
      </form>

      <form
        onSubmit={closeAccess}
        className="space-y-3 rounded-lg border border-red-500/40 bg-bambu-dark-secondary p-4"
      >
        <h2 className="text-sm font-semibold text-red-700 dark:text-red-300">{t('portal.dangerTitle')}</h2>
        <p className="text-xs text-bambu-gray">{t('portal.dangerHint')}</p>
        <p className="text-xs text-bambu-gray">{t('portal.retention')}</p>
        <TextField
          label={t('login.password')}
          type="password"
          autoComplete="current-password"
          value={password}
          onValueChange={setPassword}
        />
        <Button type="submit" variant="danger" loading={closeState === 'busy'} disabled={!password}>
          {t('portal.closeAccess')}
        </Button>
        {closeState === 'failed' && (
          <span className="text-sm text-red-600 dark:text-red-400">{t('common.error')}</span>
        )}
      </form>
    </section>
  );
}

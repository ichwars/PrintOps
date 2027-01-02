import { useMemo, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import type { TFunction } from 'i18next';
import { Download, FileText, LogOut } from 'lucide-react';

import { Button } from '../../components/Button';
import { portalApi, type PortalDocument, type PortalSession } from '../../api/portal';
import { formatDate, formatMoney, sortRows, statusLabelKey, useTableSort } from './portalLogic';
import { PortalStatus, SortableHeader } from './portalShared';
import { PortalAccessSection, PortalDataSection, PortalOrdersSection, PortalPaymentsSection } from './PortalSections';

type PortalView = 'overview' | 'documents' | 'orders' | 'payments' | 'data' | 'access';

const VIEWS: PortalView[] = ['overview', 'documents', 'orders', 'payments', 'data', 'access'];

const NAV_KEYS: Record<PortalView, string> = {
  overview: 'portal.navOverview',
  documents: 'portal.navDocuments',
  orders: 'portal.navOrders',
  payments: 'portal.navPayments',
  data: 'portal.navData',
  access: 'portal.navAccess',
};

// The document type names live in the app's shared catalog, so a new type needs
// no portal key: the label follows whatever the backend issues.
const DOCUMENT_TYPE_LABELS = 'settings.documents.documentTypes';

const FILTERS: { type: string | undefined; label: string }[] = [
  { type: undefined, label: 'portal.filterAll' },
  { type: 'invoice', label: 'portal.filterInvoice' },
  { type: 'quotation', label: 'portal.filterQuote' },
  { type: 'commercial_credit_note', label: 'portal.filterCredit' },
];

const tableFrame = 'min-w-0 overflow-clip rounded-lg border border-bambu-dark-tertiary bg-bambu-dark-secondary';
const cell = 'px-4 py-3 align-middle text-table-secondary';
const header = 'bg-bambu-dark-tertiary/60 text-table-secondary';

type Translate = TFunction;

function typeLabel(translate: Translate, documentType: string): string {
  return translate(`${DOCUMENT_TYPE_LABELS}.${documentType}`, { defaultValue: documentType });
}

function PdfLink({ document }: { document: PortalDocument }) {
  const { t } = useTranslation();
  if (!document.artifact_id) return <span className="text-bambu-gray">—</span>;
  return (
    <a
      href={portalApi.documentPdfUrl(document.id)}
      target="_blank"
      rel="noreferrer"
      className="inline-flex min-h-[34px] items-center gap-1.5 rounded-md px-2.5 text-sm font-medium text-table-secondary transition-colors hover:bg-bambu-dark-tertiary hover:text-white"
    >
      <Download aria-hidden="true" className="h-4 w-4" />
      {t('portal.download')}
    </a>
  );
}

function DocumentsTable({ limit }: { limit?: number }) {
  const { t, i18n } = useTranslation();
  const locale = i18n.language;
  const [kind, setKind] = useState<string | undefined>(undefined);
  const documents = useQuery({
    queryKey: ['portal', 'documents', kind ?? 'all'],
    queryFn: () => portalApi.documents(kind),
  });
  const { sort, toggle, direction } = useTableSort('documents', { key: 'issue_date', direction: 'desc' });

  const rows = useMemo(() => {
    const sorted = sortRows<PortalDocument>(
      documents.data?.items ?? [],
      sort,
      (row, key) => {
        switch (key) {
          case 'number':
            return row.number;
          case 'type':
            return typeLabel(t, row.document_type);
          case 'due_date':
            return row.due_date;
          case 'open_amount':
            return Number(row.open_amount);
          case 'total_amount':
            return Number(row.total_amount);
          case 'status':
            return t(statusLabelKey(row.payment_status));
          case 'order':
            return row.order_number;
          default:
            return row.issue_date;
        }
      },
      locale,
    );
    return limit ? sorted.slice(0, limit) : sorted;
  }, [documents.data, sort, locale, limit, t]);

  if (documents.isLoading) return <p className="text-sm text-table-secondary">{t('common.loading')}</p>;
  if (documents.isError) return <p className="text-sm text-red-600 dark:text-red-400">{t('common.errorLoading')}</p>;

  const filters = FILTERS.map((filter) => ({ value: filter.type, label: t(filter.label) }));

  return (
    <div className="space-y-4">
      {!limit && (
        <div className="flex flex-wrap gap-2">
          {filters.map((filter) => (
            <button
              key={filter.value ?? 'all'}
              type="button"
              aria-pressed={kind === filter.value}
              onClick={() => setKind(filter.value)}
              className={`min-h-[34px] rounded-md border px-2.5 text-sm font-medium transition-colors ${
                kind === filter.value
                  ? 'border-bambu-green bg-bambu-green text-white'
                  : 'border-bambu-dark-tertiary text-table-secondary hover:bg-bambu-dark-tertiary hover:text-white'
              }`}
            >
              {filter.label}
            </button>
          ))}
        </div>
      )}

      {rows.length === 0 ? (
        <p className="text-sm text-table-secondary">{t('portal.empty')}</p>
      ) : (
        <div className={tableFrame}>
          <div className="overflow-x-auto">
            <table className={`w-full text-sm ${limit ? '' : 'min-w-[900px]'}`}>
              <thead className={header}>
                <tr className="border-b border-bambu-dark-tertiary">
                  <SortableHeader label={t('portal.colNumber')} direction={direction('number')} onSort={() => toggle('number')} />
                  <SortableHeader label={t('portal.colType')} direction={direction('type')} onSort={() => toggle('type')} />
                  <SortableHeader label={t('portal.colDate')} direction={direction('issue_date')} onSort={() => toggle('issue_date', 'desc')} />
                  {!limit && (
                    <SortableHeader label={t('portal.colDue')} direction={direction('due_date')} onSort={() => toggle('due_date', 'desc')} />
                  )}
                  {!limit && (
                    <SortableHeader
                      label={t('portal.colOpen')}
                      direction={direction('open_amount')}
                      onSort={() => toggle('open_amount', 'desc')}
                      align="right"
                    />
                  )}
                  <SortableHeader
                    label={t('portal.colAmount')}
                    direction={direction('total_amount')}
                    onSort={() => toggle('total_amount', 'desc')}
                    align="right"
                  />
                  <SortableHeader label={t('portal.colStatus')} direction={direction('status')} onSort={() => toggle('status')} />
                  {!limit && (
                    <SortableHeader label={t('portal.colOrder')} direction={direction('order')} onSort={() => toggle('order')} />
                  )}
                  <th scope="col" className="px-4 py-3 text-right text-[11px] font-semibold uppercase tracking-wide">
                    {t('portal.download')}
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((document) => (
                  <tr
                    key={document.id}
                    className="border-b border-bambu-dark-tertiary/50 last:border-b-0 hover:bg-bambu-dark-tertiary/30"
                  >
                    <td className={cell}>
                      <span className="font-mono text-white">{document.number ?? '—'}</span>
                    </td>
                    <td className={cell}>{typeLabel(t, document.document_type)}</td>
                    <td className={`${cell} whitespace-nowrap tabular-nums`}>{formatDate(document.issue_date, locale)}</td>
                    {!limit && (
                      <td className={`${cell} whitespace-nowrap tabular-nums`}>{formatDate(document.due_date, locale)}</td>
                    )}
                    {!limit && (
                      <td className={`${cell} whitespace-nowrap text-right tabular-nums`}>
                        {formatMoney(document.open_amount, document.currency, locale)}
                      </td>
                    )}
                    <td className={`${cell} whitespace-nowrap text-right tabular-nums`}>
                      {formatMoney(document.total_amount, document.currency, locale)}
                    </td>
                    <td className={cell}>
                      <PortalStatus tone={document.payment_status}>{t(statusLabelKey(document.payment_status))}</PortalStatus>
                    </td>
                    {!limit && (
                      <td className={cell}>
                        <span className="font-mono text-white">{document.order_number ?? '—'}</span>
                      </td>
                    )}
                    <td className={`${cell} text-right`}>
                      <PdfLink document={document} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {documents.data?.truncated && <p className="text-xs text-bambu-gray">{t('portal.truncated')}</p>}
    </div>
  );
}

function OverviewSection({ onOpen }: { onOpen: (view: PortalView) => void }) {
  const { t, i18n } = useTranslation();
  const locale = i18n.language;
  const documents = useQuery({ queryKey: ['portal', 'documents', 'all'], queryFn: () => portalApi.documents() });
  const orders = useQuery({ queryKey: ['portal', 'orders'], queryFn: portalApi.orders });

  const open = (documents.data?.items ?? []).filter((item) => item.payment_status === 'unpaid' || item.payment_status === 'partially_paid');
  // Documents may carry different currencies; a single sum would mislabel them.
  const openByCurrency = new Map<string, number>();
  for (const item of open) {
    openByCurrency.set(item.currency, (openByCurrency.get(item.currency) ?? 0) + Number(item.open_amount));
  }
  const openTotals = [...openByCurrency.entries()].map(([currency, sum]) => formatMoney(sum, currency, locale));
  const nextDue = [...open].sort((left, right) => (left.due_date ?? '9999').localeCompare(right.due_date ?? '9999'))[0];
  const activeOrders = (orders.data ?? []).filter((order) => order.status !== 'completed' && order.status !== 'cancelled');
  const metricsLoading = documents.isLoading || orders.isLoading;
  const metricsFailed = documents.isError || orders.isError;

  return (
    <section className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">{t('portal.overviewTitle')}</h1>
        <p className="mt-1 text-base text-table-secondary">{t('portal.overviewSubtitle')}</p>
      </div>

      {metricsLoading && <p className="text-sm text-table-secondary">{t('common.loading')}</p>}
      {!metricsLoading && metricsFailed && (
        <p className="text-sm text-red-600 dark:text-red-400">{t('common.errorLoading')}</p>
      )}
      {!metricsLoading && !metricsFailed && (
        <div className="grid gap-4 sm:grid-cols-3">
          <div className="rounded-xl border border-bambu-dark-tertiary bg-bambu-dark-secondary p-4">
            <div className="text-xs font-semibold uppercase tracking-wide text-bambu-gray">{t('portal.metricOpen')}</div>
            <div className="mt-1 text-xl font-bold tabular-nums text-white">
              {openTotals.length ? openTotals.join(' · ') : '—'}
            </div>
            <div className="text-sm text-table-secondary">
              {open.length} {t('portal.metricOpenHint')}
            </div>
          </div>
          <div className="rounded-xl border border-bambu-dark-tertiary bg-bambu-dark-secondary p-4">
            <div className="text-xs font-semibold uppercase tracking-wide text-bambu-gray">{t('portal.metricNextDue')}</div>
            <div className="mt-1 text-xl font-bold tabular-nums text-white">{formatDate(nextDue?.due_date, locale)}</div>
            <div className="font-mono text-sm text-table-secondary">{nextDue?.number ?? '—'}</div>
          </div>
          <div className="rounded-xl border border-bambu-dark-tertiary bg-bambu-dark-secondary p-4">
            <div className="text-xs font-semibold uppercase tracking-wide text-bambu-gray">{t('portal.metricActive')}</div>
            <div className="mt-1 text-xl font-bold tabular-nums text-white">{activeOrders.length}</div>
            <div className="text-sm text-table-secondary">{t('portal.metricActiveHint')}</div>
          </div>
        </div>
      )}

      <div className="space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold">{t('portal.recentDocuments')}</h2>
          <Button type="button" variant="ghost" onClick={() => onOpen('documents')}>
            {t('portal.allDocuments')}
          </Button>
        </div>
        <DocumentsTable limit={5} />
      </div>
    </section>
  );
}

export function PortalDashboard({ session, onSignedOut }: { session: PortalSession; onSignedOut: () => void }) {
  const { t } = useTranslation();
  const [view, setView] = useState<PortalView>('overview');

  async function signOut() {
    try {
      await portalApi.logout();
    } catch {
      // A failed logout still drops the local view; the cookie dies with the request.
    }
    onSignedOut();
  }

  return (
    <div className="mx-auto flex w-full max-w-6xl flex-col gap-6 p-4 md:p-8">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0">
          <div className="flex items-center gap-2 text-sm text-table-secondary">
            <FileText aria-hidden="true" className="h-4 w-4 text-bambu-green" />
            <span className="truncate">{session.display_name}</span>
          </div>
        </div>
        <Button type="button" variant="ghost" onClick={() => void signOut()}>
          <LogOut aria-hidden="true" className="h-4 w-4" />
          {t('nav.logout')}
        </Button>
      </div>

      <nav className="flex flex-wrap gap-1" aria-label={t('portal.title')}>
        {VIEWS.map((item) => (
          <button
            key={item}
            type="button"
            onClick={() => setView(item)}
            aria-current={view === item ? 'page' : undefined}
            className={`min-h-[34px] rounded-lg px-3 text-sm font-medium transition-colors ${
              view === item
                ? 'bg-bambu-green text-white'
                : 'text-table-secondary hover:bg-bambu-dark-tertiary hover:text-white'
            }`}
          >
            {t(NAV_KEYS[item])}
          </button>
        ))}
      </nav>

      {view === 'overview' && <OverviewSection onOpen={setView} />}
      {view === 'documents' && (
        <section className="space-y-4">
          <div>
            <h1 className="text-2xl font-bold">{t('portal.documentsTitle')}</h1>
            <p className="mt-1 text-base text-table-secondary">{t('portal.documentsSubtitle')}</p>
          </div>
          <DocumentsTable />
        </section>
      )}
      {view === 'orders' && <PortalOrdersSection />}
      {view === 'payments' && <PortalPaymentsSection />}
      {view === 'data' && <PortalDataSection />}
      {view === 'access' && <PortalAccessSection onSignedOut={onSignedOut} />}
    </div>
  );
}

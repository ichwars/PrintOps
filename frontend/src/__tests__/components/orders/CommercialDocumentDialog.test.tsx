import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { documentManagementApi, type CommercialDocument } from '../../../api/documentManagement';
import i18n from '../../../i18n';
import { CommercialDocumentDialog } from '../../../components/orders/CommercialDocumentDialog';

const permissions = vi.hoisted(() => ({ draft: true, approve: true, issue: true, export: false }));
vi.mock('../../../contexts/AuthContext', () => ({
  useAuth: () => ({
    hasPermission: (permission: string) =>
      permission === 'commercial_documents:read' ||
      permission === 'payments:read' ||
      (permission === 'commercial_documents:draft' && permissions.draft) ||
      (permission === 'commercial_documents:approve' && permissions.approve) ||
      (permission === 'commercial_documents:issue' && permissions.issue) ||
      (permission === 'commercial_documents:export' && permissions.export),
  }),
}));

function document(overrides: Partial<CommercialDocument> = {}): CommercialDocument {
  return {
    id: 42,
    document_type: 'quotation',
    business_profile_id: 1,
    customer_id: null,
    source_offer_id: null,
    source_order_id: null,
    number: 'AG-42',
    external_issuer_number: null,
    technical_status: 'draft',
    business_status: 'open',
    payment_status: 'not_applicable',
    issue_date: '2026-08-01',
    service_date: null,
    due_date: null,
    language: 'de-DE',
    currency: 'EUR',
    subtotal_amount: '100.00',
    tax_amount: '19.00',
    total_amount: '119.00',
    open_amount: '0.00',
    content_options: {},
    tax_decision: {},
    lock_version: 4,
    created_at: '2026-08-01',
    updated_at: '2026-08-01',
    lines: [
      {
        id: 1,
        position: 1,
        description: 'Bauteil',
        quantity: '1.000',
        unit_code: 'C62',
        unit_price: '100.00',
        net_amount: '100.00',
        tax_category_code: 'S',
        tax_rate: '19.00',
        product_identifier: null,
      },
    ],
    artifacts: [],
    payments: [],
    relations: [],
    snapshot_sha256: null,
    ...overrides,
  };
}

function mount(id: number) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <MemoryRouter>
      <QueryClientProvider client={client}>
        <CommercialDocumentDialog id={id} onClose={vi.fn()} />
      </QueryClientProvider>
    </MemoryRouter>,
  );
}

const catalog = {
  document_types: [
    {
      key: 'quotation' as const,
      einvoice: false,
      issuer_role: 'seller' as const,
      has_payment_terms: false,
      has_tax: true,
      allowed_successors: ['order_confirmation' as const, 'invoice' as const],
    },
  ],
  tax_rule_version: '2026.1',
  einvoice_rule_versions: {},
};

beforeEach(async () => {
  permissions.draft = true;
  permissions.approve = true;
  permissions.issue = true;
  permissions.export = false;
  await i18n.changeLanguage('en');
  vi.spyOn(documentManagementApi, 'getDocument').mockResolvedValue(document());
  vi.spyOn(documentManagementApi, 'getCatalog').mockResolvedValue(catalog);
});

afterEach(() => vi.restoreAllMocks());

describe('CommercialDocumentDialog chain', () => {
  it('shows both ends of the chain and opens the linked document in place', async () => {
    vi.mocked(documentManagementApi.getDocument).mockImplementation(async (id: number) =>
      id === 42
        ? document({
            relations: [
              {
                id: 7,
                direction: 'predecessor',
                relation_type: 'successor',
                document_id: 41,
                document_type: 'order_confirmation',
                number: 'AB-41',
                relation_data: {},
              },
            ],
          })
        : document({ id: 41, number: 'AB-41', document_type: 'order_confirmation', technical_status: 'issued' }),
    );
    mount(42);

    expect(await screen.findByText('Document chain')).toBeInTheDocument();
    const link = screen.getByRole('button', { name: 'Order confirmation AB-41' });
    await userEvent.click(link);

    await waitFor(() => expect(documentManagementApi.getDocument).toHaveBeenCalledWith(41));
    expect(await screen.findByRole('heading', { name: 'Order confirmation AB-41' })).toBeInTheDocument();
  });

  it('offers no chain section for a document that stands alone', async () => {
    mount(42);

    await screen.findByRole('heading', { name: 'Quotation AG-42' });
    expect(screen.queryByText('Document chain')).not.toBeInTheDocument();
  });
});

describe('CommercialDocumentDialog actions', () => {
  it('marks a draft ready with the version it read', async () => {
    vi.spyOn(documentManagementApi, 'markDocumentReady').mockResolvedValue(
      document({ technical_status: 'ready', lock_version: 5 }),
    );
    mount(42);

    await userEvent.click(await screen.findByRole('button', { name: 'Mark as ready' }));

    await waitFor(() => expect(documentManagementApi.markDocumentReady).toHaveBeenCalledWith(42, 4));
  });

  it('issues a ready document and then shows the issued state', async () => {
    vi.mocked(documentManagementApi.getDocument).mockResolvedValue(
      document({ technical_status: 'ready', number: 'AG-42' }),
    );
    vi.spyOn(documentManagementApi, 'issueDocument').mockResolvedValue(
      document({ technical_status: 'issued', lock_version: 5 }),
    );
    mount(42);

    await userEvent.click(await screen.findByRole('button', { name: 'Issue' }));

    await waitFor(() =>
      expect(documentManagementApi.issueDocument).toHaveBeenCalledWith(42, 4, expect.stringMatching(/^issue-42-/)),
    );
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Issue' })).not.toBeInTheDocument());
  });

  it('creates only the successors the catalog allows and opens the new document', async () => {
    vi.mocked(documentManagementApi.getDocument).mockImplementation(async (id: number) =>
      id === 42
        ? document({ technical_status: 'issued', number: 'AG-42' })
        : document({ id: 50, number: 'AB-50', document_type: 'order_confirmation', technical_status: 'draft' }),
    );
    vi.spyOn(documentManagementApi, 'createDocumentSuccessor').mockResolvedValue(
      document({ id: 50, number: 'AB-50', document_type: 'order_confirmation' }),
    );
    mount(42);

    const picker = await screen.findByRole('combobox', { name: 'Follow-up document' });
    await userEvent.click(picker);
    const listbox = await screen.findByRole('listbox');
    expect(within(listbox).getByRole('option', { name: 'Order confirmation' })).toBeInTheDocument();
    expect(within(listbox).getByRole('option', { name: 'Invoice' })).toBeInTheDocument();
    await userEvent.click(within(listbox).getByRole('option', { name: 'Order confirmation' }));
    await userEvent.click(screen.getByRole('button', { name: 'Create follow-up' }));

    await waitFor(() =>
      expect(documentManagementApi.createDocumentSuccessor).toHaveBeenCalledWith(42, 4, 'order_confirmation'),
    );
    expect(await screen.findByRole('heading', { name: 'Order confirmation AB-50' })).toBeInTheDocument();
  });

  it('reports a rejected command and keeps the dialog open', async () => {
    permissions.approve = false;
    vi.mocked(documentManagementApi.getDocument).mockResolvedValue(document({ technical_status: 'ready' }));
    vi.spyOn(documentManagementApi, 'issueDocument').mockRejectedValue(new Error('Document is not ready to issue'));
    mount(42);

    await userEvent.click(await screen.findByRole('button', { name: 'Issue' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('Document is not ready to issue');
  });

  it('hides the actions a viewer may not run', async () => {
    permissions.draft = false;
    permissions.approve = false;
    permissions.issue = false;
    vi.mocked(documentManagementApi.getDocument).mockResolvedValue(
      document({ technical_status: 'issued', number: 'AG-42' }),
    );
    mount(42);

    await screen.findByRole('heading', { name: 'Quotation AG-42' });
    expect(screen.queryByRole('button', { name: 'Mark as ready' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Issue' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Create follow-up' })).not.toBeInTheDocument();
  });
});

describe('CommercialDocumentDialog cache', () => {
  it('keeps the resolved customer when a command answers without one', async () => {
    vi.mocked(documentManagementApi.getDocument).mockResolvedValue(
      document({ customer_id: 7, customer_display_name: 'Musterkunde GmbH' }),
    );
    vi.spyOn(documentManagementApi, 'markDocumentReady').mockResolvedValue(
      document({ technical_status: 'ready', lock_version: 5, customer_display_name: null }),
    );
    mount(42);

    await userEvent.click(await screen.findByRole('button', { name: 'Mark as ready' }));

    await waitFor(() => expect(documentManagementApi.markDocumentReady).toHaveBeenCalledWith(42, 4));
    expect(screen.getByText('Musterkunde GmbH')).toBeInTheDocument();
  });
});

describe('CommercialDocumentDialog e-invoice output', () => {
  const invoiceCatalog = {
    document_types: [
      {
        key: 'invoice' as const,
        einvoice: true,
        issuer_role: 'seller' as const,
        has_payment_terms: true,
        has_tax: true,
        allowed_successors: [],
      },
    ],
    tax_rule_version: '2026.1',
    einvoice_rule_versions: { xrechnung: '3.0.2-2026-01-31' },
  };

  it('produces the chosen XRechnung format for an issued invoice', async () => {
    permissions.export = true;
    vi.mocked(documentManagementApi.getCatalog).mockResolvedValue(invoiceCatalog);
    vi.mocked(documentManagementApi.getDocument).mockResolvedValue(
      document({ document_type: 'invoice', technical_status: 'issued', number: 'RE-42' }),
    );
    vi.spyOn(documentManagementApi, 'produceDocumentArtifact').mockResolvedValue({
      id: 99,
      kind: 'xrechnung_xml',
      content_type: 'application/xml',
      sha256: 'a'.repeat(64),
      validation_status: 'valid',
      rule_versions: {},
      original_role: 'original',
      layout_configuration_id: null,
      layout_version: null,
      layout_effective_sha256: null,
      renderer_version: null,
      validator_version: null,
      export_manifest: {},
      created_at: '2026-08-01',
    });
    mount(42);

    await userEvent.click(await screen.findByRole('button', { name: 'Produce E-invoice' }));

    await waitFor(() =>
      expect(documentManagementApi.produceDocumentArtifact).toHaveBeenCalledWith(42, {
        standard: 'xrechnung',
        syntax: 'ubl_2_1',
        profile: 'xrechnung',
      }),
    );
  });

  it('offers no format choice without export permission', async () => {
    vi.mocked(documentManagementApi.getCatalog).mockResolvedValue(invoiceCatalog);
    vi.mocked(documentManagementApi.getDocument).mockResolvedValue(
      document({ document_type: 'invoice', technical_status: 'issued', number: 'RE-42' }),
    );
    mount(42);

    await screen.findByRole('heading', { name: 'Invoice RE-42' });
    expect(screen.queryByRole('button', { name: 'Produce E-invoice' })).not.toBeInTheDocument();
  });
});

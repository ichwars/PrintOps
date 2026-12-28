import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { PrintQueueItem } from '../../api/client';
import { ArchiveReprintModal, QueueReprintModal } from '../../components/ReprintModal';

const getArchive = vi.hoisted(() => vi.fn());
const configuration = vi.hoisted(() => vi.fn());

vi.mock('../../api/client', () => ({ api: { getArchive } }));
vi.mock(import('../../api/client/printer-previews'), async (load) => {
  const actual = await load();
  return { ...actual, printerPreviews: { ...actual.printerPreviews, rawGcodeConfiguration: configuration } };
});
vi.mock('../../contexts/AuthContext', () => ({
  useAuth: () => ({ authEnabled: true, hasPermission: () => true }),
}));
vi.mock('../../components/PrintModal', () => ({ PrintModal: () => <div data-testid="classic-reprint" /> }));
vi.mock('../../components/PrintModal/RawGcodeQueueForm', () => ({
  RawGcodeQueueForm: ({ source, sha256, fileType }: { source: { archive_id: number }; sha256: string; fileType: string }) =>
    <div data-testid="raw-reprint" data-format={fileType}>{source.archive_id} {sha256}</div>,
}));

const open = (filename: string) => render(
  <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
    <ArchiveReprintModal archive={{ id: 21, filename, print_name: null, plate_id: null }} onClose={() => {}} />
  </QueryClientProvider>,
);

describe('raw archive reprint', () => {
  beforeEach(() => {
    configuration.mockReset();
    getArchive.mockReset();
  });

  it('passes the original archive ID and hash to fresh staging', async () => {
    const sha256 = 'a'.repeat(64);
    configuration.mockResolvedValue({ enabled: true });
    getArchive.mockResolvedValue({ content_hash: sha256, extra_data: { raw_gcode: {} } });
    open('original.GCODE');
    expect(await screen.findByTestId('raw-reprint')).toHaveTextContent(`21 ${sha256}`);
    expect(getArchive).toHaveBeenCalledWith(21);
    expect(screen.queryByTestId('classic-reprint')).toBeNull();
  });

  it('reprints a verified binary archive using its stored format and hash', async () => {
    const sha256 = 'a'.repeat(64);
    configuration.mockResolvedValue({ enabled: true });
    getArchive.mockResolvedValue({ content_hash: sha256, filename: 'original.BGCODE', extra_data: { bgcode: {} } });
    open('original.BGCODE');
    const form = await screen.findByTestId('raw-reprint');
    expect(form).toHaveTextContent(`21 ${sha256}`);
    expect(form).toHaveAttribute('data-format', 'bgcode');
    expect(screen.queryByTestId('classic-reprint')).toBeNull();
  });

  it('uses the archived filename for a binary queue reprint with a friendly display name', async () => {
    const sha256 = 'a'.repeat(64);
    configuration.mockResolvedValue({ enabled: true });
    getArchive.mockResolvedValue({ content_hash: sha256, filename: 'original.bgcode', extra_data: { bgcode: {} } });
    const item = { archive_id: 21, raw_gcode_staged: true, archive_name: 'Benchy' } as PrintQueueItem;
    render(
      <QueryClientProvider client={new QueryClient()}>
        <QueueReprintModal item={item} onClose={() => {}} />
      </QueryClientProvider>,
    );
    expect(await screen.findByTestId('raw-reprint')).toHaveAttribute('data-format', 'bgcode');
  });

  it('refuses binary archives without verified metadata without falling into the 3MF dialog', async () => {
    configuration.mockResolvedValue({ enabled: true });
    getArchive.mockResolvedValue({ content_hash: 'a'.repeat(64), filename: 'original.bgcode', extra_data: { raw_gcode: {} } });
    open('original.bgcode');
    expect(await screen.findByRole('alert')).toHaveTextContent('The file could not be staged.');
    expect(screen.queryByTestId('raw-reprint')).toBeNull();
    expect(screen.queryByTestId('classic-reprint')).toBeNull();
  });

  it('keeps sliced 3MF on the existing path', () => {
    open('existing.gcode.3mf');
    expect(screen.getByTestId('classic-reprint')).toBeInTheDocument();
    expect(configuration).not.toHaveBeenCalled();
  });
});

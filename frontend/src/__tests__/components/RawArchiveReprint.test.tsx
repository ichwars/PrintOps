import { render, screen } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ArchiveReprintModal } from '../../components/ReprintModal';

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
  RawGcodeQueueForm: ({ source, sha256 }: { source: { archive_id: number }; sha256: string }) =>
    <div data-testid="raw-reprint">{source.archive_id} {sha256}</div>,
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

  it('keeps sliced 3MF on the existing path', () => {
    open('existing.gcode.3mf');
    expect(screen.getByTestId('classic-reprint')).toBeInTheDocument();
    expect(configuration).not.toHaveBeenCalled();
  });
});

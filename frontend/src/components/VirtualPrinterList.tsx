import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { wikiUrl } from '../lib/wikiLinks';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { Loader2, Plus, Printer, ExternalLink, AlertTriangle, Info, FileText, ShieldCheck, Copy, Check, Download } from 'lucide-react';
import { multiVirtualPrinterApi, virtualPrinterApi } from '../api/client';
import { Card, CardContent, CardHeader } from './Card';
import { Button } from './Button';
import { Toggle } from './Toggle';
import { useToast } from '../contexts/ToastContext';
import { copyTextToClipboard, downloadTextFile } from '../utils/clipboard';
import { VirtualPrinterCard } from './VirtualPrinterCard';
import { VirtualPrinterAddDialog } from './VirtualPrinterAddDialog';

export function VirtualPrinterList() {
  const { t, i18n } = useTranslation();
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const [showAddDialog, setShowAddDialog] = useState(false);

  const { data, isLoading } = useQuery({
    queryKey: ['virtual-printers'],
    queryFn: multiVirtualPrinterApi.list,
    refetchInterval: 10000,
  });

  const { data: globalSettings } = useQuery({
    queryKey: ['virtual-printer-settings'],
    queryFn: virtualPrinterApi.getSettings,
  });

  const archiveNameSourceMutation = useMutation({
    mutationFn: (source: 'metadata' | 'filename') =>
      virtualPrinterApi.updateSettings({ archive_name_source: source }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['virtual-printer-settings'] });
      showToast(t('virtualPrinter.toast.updated'));
    },
    onError: (error: Error) => {
      showToast(error.message || t('virtualPrinter.toast.failedToUpdate'), 'error');
    },
  });

  const useFilename = globalSettings?.archive_name_source === 'filename';

  // Shared CA certificate — the slicer imports it once to trust every VP's
  // TLS connection. Generated on demand by the backend, never changes.
  const { data: caCert } = useQuery({
    queryKey: ['vp-ca-certificate'],
    queryFn: multiVirtualPrinterApi.getCaCertificate,
    staleTime: Infinity,
  });
  const [caCopied, setCaCopied] = useState(false);

  const handleCopyCert = async () => {
    if (!caCert) return;
    const ok = await copyTextToClipboard(caCert.pem);
    if (ok) {
      setCaCopied(true);
      showToast(t('virtualPrinter.caCert.copied'));
      setTimeout(() => setCaCopied(false), 2000);
    } else {
      showToast(t('virtualPrinter.toast.copyFailed'), 'error');
    }
  };

  const handleDownloadCert = () => {
    if (!caCert) return;
    downloadTextFile(caCert.pem, 'printops-virtual-printer-ca.crt', 'application/x-pem-file');
  };

  if (isLoading) {
    return (
      <Card>
        <CardContent className="py-8 flex justify-center">
          <Loader2 className="w-6 h-6 animate-spin text-bambu-green" />
        </CardContent>
      </Card>
    );
  }

  const printers = data?.printers || [];
  const models = data?.models || {};

  return (
    <div className="space-y-4">
      {/* Top row - Setup Required (1 col) + How it works (2 cols) */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 items-stretch">
        <Card className="border-l-4 border-l-yellow-500">
          <CardContent className="py-3 px-4">
            <div className="flex items-start gap-2">
              <AlertTriangle className="w-4 h-4 text-yellow-500 flex-shrink-0 mt-0.5" />
              <div className="text-xs">
                <p className="text-white font-medium">{t('virtualPrinter.setupRequired.title')}</p>
                <p className="text-table-secondary mt-1">{t('virtualPrinter.setupRequired.description')}</p>
                <a
                  href={wikiUrl(i18n?.resolvedLanguage ?? i18n?.language, 'reference/virtual-printer-docker-networking/')}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1.5 mt-2 px-3 py-1.5 bg-yellow-100 dark:bg-yellow-500/20 border border-yellow-500/50 rounded text-yellow-800 dark:text-yellow-400 hover:bg-yellow-500/30 transition-colors text-xs"
                >
                  <ExternalLink className="w-3 h-3" />
                  {t('virtualPrinter.setupRequired.readGuide')}
                </a>
              </div>
            </div>
          </CardContent>
        </Card>

        <Card className="lg:col-span-2">
          <CardContent className="py-3 px-4">
            <div className="flex items-start gap-2">
              <Info className="w-4 h-4 text-blue-600 dark:text-blue-400 flex-shrink-0 mt-0.5" />
              <div className="text-xs text-table-secondary">
                <p className="text-white font-medium mb-1">{t('virtualPrinter.howItWorks.title')}</p>
                <ul className="space-y-1 list-disc list-inside">
                  <li>{t('virtualPrinter.howItWorks.step1')}</li>
                  <li>{t('virtualPrinter.howItWorks.step2')}</li>
                  <li>{t('virtualPrinter.howItWorks.step3')}</li>
                </ul>
              </div>
            </div>
          </CardContent>
        </Card>
      </div>

      {/* Global VP behavior settings — two side-by-side cards, not full width */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4 items-stretch">
        {/* Slicer CA certificate — shared by every VP, imported into the
            slicer's trust store once instead of fetching it from the CLI. */}
        <Card>
          <CardContent className="py-3 px-4">
            <div className="flex items-start gap-3">
              <ShieldCheck className="w-4 h-4 text-bambu-green flex-shrink-0 mt-1" />
              <div className="flex-1 min-w-0">
                <div className="flex items-center justify-between gap-3">
                  <p className="text-sm text-white font-medium">
                    {t('virtualPrinter.caCert.title')}
                  </p>
                  <div className="flex items-center gap-2 flex-shrink-0">
                    <Button variant="unstyled"
                      onClick={handleCopyCert}
                      disabled={!caCert}
                      className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs rounded bg-bambu-dark-secondary border border-bambu-dark-tertiary text-white hover:border-bambu-gray disabled:opacity-50 transition-colors"
                    >
                      {caCopied
                        ? <Check className="w-3.5 h-3.5 text-bambu-green" />
                        : <Copy className="w-3.5 h-3.5" />}
                      {caCopied ? t('virtualPrinter.caCert.copied') : t('virtualPrinter.caCert.copy')}
                    </Button>
                    <Button variant="unstyled"
                      onClick={handleDownloadCert}
                      disabled={!caCert}
                      className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs rounded bg-bambu-dark-secondary border border-bambu-dark-tertiary text-white hover:border-bambu-gray disabled:opacity-50 transition-colors"
                    >
                      <Download className="w-3.5 h-3.5" />
                      {t('virtualPrinter.caCert.download')}
                    </Button>
                  </div>
                </div>
                <p className="text-xs text-table-secondary mt-1">
                  {t('virtualPrinter.caCert.description')}
                </p>
                {caCert && (
                  <p
                    className="text-[10px] text-table-secondary font-mono mt-1 truncate"
                    title={caCert.fingerprint_sha256}
                  >
                    {t('virtualPrinter.caCert.fingerprint')}: {caCert.fingerprint_sha256}
                  </p>
                )}
              </div>
            </div>
          </CardContent>
        </Card>

        {/* Archive name source */}
        <Card>
          <CardContent className="py-3 px-4">
            <div className="flex items-start gap-3">
              <FileText className="w-4 h-4 text-bambu-green flex-shrink-0 mt-1" />
              <div className="flex-1 min-w-0">
                <div className="flex items-center justify-between gap-3">
                  <p className="text-sm text-white font-medium">
                    {t('virtualPrinter.archiveNameSource.title')}
                  </p>
                  <div className="flex items-center gap-2 flex-shrink-0">
                    <span className={`text-xs ${useFilename ? 'text-table-secondary' : 'text-white'}`}>
                      {t('virtualPrinter.archiveNameSource.metadata')}
                    </span>
                    <Toggle
                      checked={useFilename}
                      onChange={(checked) => archiveNameSourceMutation.mutate(checked ? 'filename' : 'metadata')}
                      disabled={archiveNameSourceMutation.isPending}
                    />
                    <span className={`text-xs ${useFilename ? 'text-white' : 'text-table-secondary'}`}>
                      {t('virtualPrinter.archiveNameSource.filename')}
                    </span>
                  </div>
                </div>
                <p className="text-xs text-table-secondary mt-1">
                  {t('virtualPrinter.archiveNameSource.description')}
                </p>
              </div>
            </div>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 items-center gap-2">
            <Printer className="h-4 w-4 shrink-0 text-bambu-green" />
            <h2 className="text-sm font-medium text-white">{t('virtualPrinter.list.title')}</h2>
            <span className="text-sm text-table-secondary">({printers.length})</span>
          </div>
          <Button size="sm" className="text-black!" onClick={() => setShowAddDialog(true)}>
            <Plus className="h-4 w-4" />
            {t('virtualPrinter.list.add')}
          </Button>
        </CardHeader>
        <CardContent>
          {printers.length === 0 ? (
            <div className="py-4 text-center">
              <Printer className="mx-auto mb-3 h-10 w-10 text-table-secondary" />
              <p className="mb-4 text-table-secondary">{t('virtualPrinter.list.empty')}</p>
              <Button className="text-black!" onClick={() => setShowAddDialog(true)}>
                <Plus className="h-4 w-4" />
                {t('virtualPrinter.list.addFirst')}
              </Button>
            </div>
          ) : (
            <div className="grid grid-cols-1 items-start gap-4 md:grid-cols-2 xl:grid-cols-3">
              {printers.map((printer) => (
                <VirtualPrinterCard key={printer.id} printer={printer} models={models} />
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      {showAddDialog && (
        <VirtualPrinterAddDialog onClose={() => setShowAddDialog(false)} />
      )}
    </div>
  );
}

import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { multiVirtualPrinterApi } from '../api/client';
import { Button } from '../components/Button';
import { Card, CardContent, CardHeader } from '../components/Card';
import { useAuth } from '../contexts/AuthContext';
import { useToast } from '../contexts/ToastContext';
import { copyTextToClipboard, downloadTextFile } from '../utils/clipboard';

export function ConnectSlicerPage() {
  const { user, authEnabled } = useAuth();
  const { t } = useTranslation();
  if (!authEnabled || !user) return <p>{t('connectSlicer.authRequired')}</p>;
  return <SlicerConnection key={user.id} ownerId={user.id} />;
}

function SlicerConnection({ ownerId }: { ownerId: number }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const [code, setCode] = useState<string>();
  const [rotating, setRotating] = useState(false);
  const queryKey = ['personal-slicer-connection', ownerId];
  const connection = useQuery({ queryKey, queryFn: multiVirtualPrinterApi.getSlicerConnection });

  const rotate = async () => {
    setRotating(true);
    try {
      // The code belongs in this mounted account view, outside the shared query cache.
      const result = await multiVirtualPrinterApi.rotateSlicerCode();
      setCode(result.access_code);
      void queryClient.invalidateQueries({ queryKey });
    } catch {
      showToast(t('connectSlicer.codeError'), 'error');
    } finally {
      setRotating(false);
    }
  };

  const downloadCertificate = async () => {
    try {
      const cert = await multiVirtualPrinterApi.getPersonalCaCertificate();
      downloadTextFile(cert.pem, 'printops-virtual-printer-ca.crt', 'application/x-pem-file');
    } catch {
      showToast(t('connectSlicer.loadError'), 'error');
    }
  };

  return (
    <section aria-labelledby="connect-slicer-heading" className="mx-auto max-w-3xl space-y-4">
      <h1 id="connect-slicer-heading" className="text-xl font-semibold">{t('connectSlicer.title')}</h1>
      {connection.isPending && <p role="status">{t('common.loading')}</p>}
      {connection.isError && <p role="alert">{t('connectSlicer.loadError')}</p>}
      {connection.data && (connection.data.printers.length ? (
        <>
          <Card>
            <CardHeader><h2 className="font-medium">{t('connectSlicer.accessCode')}</h2></CardHeader>
            <CardContent className="space-y-3">
              <p>{t('connectSlicer.instructions')}</p>
              {connection.data.has_personal_code && !code && <p>{t('connectSlicer.rotation')}</p>}
              {code && (
                <div className="flex flex-wrap items-center gap-3">
                  <output className="font-mono text-lg" aria-label={t('connectSlicer.accessCode')}>{code}</output>
                  <Button variant="secondary" onClick={async () => {
                    const copied = await copyTextToClipboard(code);
                    showToast(t(copied ? 'virtualPrinter.caCert.copied' : 'virtualPrinter.toast.copyFailed'), copied ? 'success' : 'error');
                  }}>{t('common.copy')}</Button>
                </div>
              )}
              <div className="flex flex-wrap gap-2">
                <Button loading={rotating} onClick={rotate}>{t('connectSlicer.generate')}</Button>
                <Button variant="secondary" onClick={downloadCertificate}>{t('virtualPrinter.caCert.download')}</Button>
              </div>
            </CardContent>
          </Card>
          {connection.data.printers.map((printer) => (
            <Card key={printer.id}>
              <CardHeader><h2 className="font-medium">{printer.name} · {printer.model_name}</h2></CardHeader>
              <CardContent>
                <dl className="grid gap-x-4 gap-y-1 sm:grid-cols-[auto_1fr]">
                  <dt>{t('printers.ipAddress')}</dt>
                  <dd>{printer.advertised_ip || printer.remote_interface_ip || printer.bind_ip || '—'}</dd>
                  <dt>{t('printers.serialNumber')}</dt>
                  <dd><code>{printer.serial}</code></dd>
                </dl>
              </CardContent>
            </Card>
          ))}
        </>
      ) : <p>{t('connectSlicer.noPrinters')}</p>)}
    </section>
  );
}

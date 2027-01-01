import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Loader2 } from 'lucide-react';
import { Button } from './Button';
import { ModelViewer } from './ModelViewer';
import { Modal } from './ui/Modal';

interface SliceResultPreviewProps {
  /** Off while the slice settings are not complete, or another action owns the dialog. */
  disabled?: boolean;
  /**
   * One slicer run for the settings on screen.
   *
   * The dialog owns the request body — it is the same one the Slice button
   * would send — so it owns the call, and the button only decides when. The
   * signal is how an abandoned run is cancelled: a preview holds one of the
   * backend's sixteen queue slots until its caller hangs up.
   */
  requestPreview: (signal: AbortSignal) => Promise<Blob>;
}

/**
 * Show what the slicer would produce, without creating a slice (#835).
 *
 * The geometry preview is a full slicer run behind a bounded queue, so it is
 * asked for on a button and never on an edit: a drag would queue runs faster
 * than they finish. What it shows is the sliced result — the mesh the printer
 * gets, not the source — which is exactly what the number fields and the drag
 * handles cannot show while they are being edited.
 */
export function SliceResultPreview({ disabled = false, requestPreview }: SliceResultPreviewProps) {
  const { t } = useTranslation();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [url, setUrl] = useState<string | null>(null);
  // The blob URL is created outside React's render pass, so its lifetime is
  // tracked by hand: replaced on every run, revoked when the dialog closes.
  const urlRef = useRef<string | null>(null);
  const mountedRef = useRef(true);
  // The run in flight. Closing the dialog does not stop the slicer by itself —
  // the backend releases the queue slot when the caller disconnects — so the
  // abort is what keeps an abandoned preview from holding a slot.
  const runRef = useRef<AbortController | null>(null);

  const releaseUrl = () => {
    if (urlRef.current) {
      URL.revokeObjectURL(urlRef.current);
      urlRef.current = null;
    }
  };

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      runRef.current?.abort();
      runRef.current = null;
      releaseUrl();
    };
  }, []);

  const show = async () => {
    runRef.current?.abort();
    const run = new AbortController();
    runRef.current = run;
    setLoading(true);
    setError(null);
    try {
      const blob = await requestPreview(run.signal);
      if (!mountedRef.current || run.signal.aborted) return;
      releaseUrl();
      const next = URL.createObjectURL(blob);
      urlRef.current = next;
      setUrl(next);
    } catch (err) {
      // An abandoned run is not a failure; it has nothing to report.
      if (!run.signal.aborted && mountedRef.current) {
        setError(err instanceof Error ? err.message : String(err));
      }
    } finally {
      if (mountedRef.current && !run.signal.aborted) setLoading(false);
      if (runRef.current === run) runRef.current = null;
    }
  };

  const close = () => {
    releaseUrl();
    setUrl(null);
    setError(null);
  };

  return (
    <>
      <Button variant="secondary" onClick={() => void show()} disabled={disabled || loading}>
        {loading ? (
          <>
            <Loader2 className="w-4 h-4 animate-spin" />
            {t('slice.resultPreview.loading')}
          </>
        ) : (
          t('slice.resultPreview.action')
        )}
      </Button>
      <Modal
        open={url != null || error != null}
        onClose={close}
        title={t('slice.resultPreview.title')}
        description={error ? undefined : t('slice.resultPreview.hint')}
        className="max-w-4xl"
        footer={
          <Button variant="secondary" onClick={close}>
            {t('common.close')}
          </Button>
        }
      >
        {error ? (
          <p className="text-sm text-status-error">
            {t('slice.resultPreview.failed', { message: error })}
          </p>
        ) : url ? (
          <ModelViewer
            url={url}
            fileType="3mf"
            className="h-[420px] rounded overflow-hidden bg-bambu-dark"
          />
        ) : null}
      </Modal>
    </>
  );
}

import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Camera, ImageUp, X } from 'lucide-react';

import { Button } from '../Button';
import { FileInput } from '../ui';

/** A phone photo is a few megapixels; the backend refuses anything bigger. */
const PHOTO_MAX_SIDE = 2600;

interface Props {
  disabled?: boolean;
  onCaptured: (file: File) => void;
}

async function frameToFile(video: HTMLVideoElement): Promise<File | null> {
  const width = video.videoWidth;
  const height = video.videoHeight;
  if (!width || !height) return null;
  const scale = Math.min(1, PHOTO_MAX_SIDE / Math.max(width, height));
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  const context = canvas.getContext('2d');
  if (!context) return null;
  context.drawImage(video, 0, 0, canvas.width, canvas.height);
  const blob = await new Promise<Blob | null>((resolve) => {
    canvas.toBlob((value) => resolve(value), 'image/jpeg', 0.92);
  });
  canvas.width = 0;
  canvas.height = 0;
  if (!blob) return null;
  return new File([blob], 'receipt.jpg', { type: 'image/jpeg' });
}

/**
 * Capturing a receipt (#641): the camera when the browser offers one, and a
 * file picker either way. Nothing here reads the picture — it only produces the
 * file the scan panel uploads.
 */
export function ReceiptCapture({ disabled = false, onCaptured }: Props) {
  const { t } = useTranslation();
  const text = (key: string) => t(`orders.runtimeDomain.incomingDocuments.${key}`);
  const [camera, setCamera] = useState(false);
  const [error, setError] = useState(false);
  const [busy, setBusy] = useState(false);
  const videoRef = useRef<HTMLVideoElement>(null);
  // Read on every render: a desktop browser without a camera simply gets the
  // upload path, and a test can install or remove the API.
  const cameraAvailable = typeof navigator !== 'undefined' && Boolean(navigator.mediaDevices?.getUserMedia);

  useEffect(() => {
    if (!camera || disabled) return;
    let cancelled = false;
    let stream: MediaStream | undefined;
    const video = videoRef.current;

    async function start() {
      try {
        if (!video || !navigator.mediaDevices?.getUserMedia) throw new Error('Camera unavailable');
        stream = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: { ideal: 'environment' } },
          audio: false,
        });
        if (cancelled) {
          stream.getTracks().forEach((track) => track.stop());
          return;
        }
        video.srcObject = stream;
        // A browser may refuse autoplay until the element is visible; the
        // capture button still works once it is, so nothing fails here.
        void Promise.resolve(video.play()).catch(() => undefined);
      } catch {
        if (!cancelled) {
          setError(true);
          setCamera(false);
        }
      }
    }

    void start();
    return () => {
      cancelled = true;
      stream?.getTracks().forEach((track) => track.stop());
      if (video) video.srcObject = null;
    };
  }, [camera, disabled]);

  async function takePhoto() {
    const video = videoRef.current;
    if (!video) return;
    setBusy(true);
    try {
      const file = await frameToFile(video);
      if (file) {
        setCamera(false);
        onCaptured(file);
      } else {
        setError(true);
      }
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        {cameraAvailable && !camera && (
          <Button variant="secondary" disabled={disabled} onClick={() => { setError(false); setCamera(true); }}>
            <Camera aria-hidden="true" size={16} />
            {text('scanOpenCamera')}
          </Button>
        )}
        <FileInput
          accept="image/jpeg,image/png,image/webp"
          aria-label={text('scanChooseFile')}
          disabled={disabled}
          onChange={(event) => {
            const file = event.target.files?.[0];
            // The same picture may be chosen twice; the input keeps no memory.
            event.target.value = '';
            if (file) onCaptured(file);
          }}
        />
      </div>

      {camera && (
        <div className="overflow-hidden rounded-lg border border-bambu-dark-tertiary">
          <div className="relative">
            <video
              ref={videoRef}
              aria-label={text('scanCameraPreview')}
              className="h-64 w-full bg-black object-cover"
              muted
              playsInline
            />
            {/* A guide, not a crop: the whole picture stays the preserved original. */}
            <div aria-hidden="true" className="pointer-events-none absolute inset-6 rounded border-2 border-white/70" />
          </div>
          <div className="flex flex-wrap items-center gap-2 p-2">
            <Button loading={busy} disabled={disabled || busy} onClick={() => void takePhoto()}>
              {text('scanCapture')}
            </Button>
            <Button variant="ghost" onClick={() => setCamera(false)}>
              <X aria-hidden="true" size={16} />
              {text('scanCancel')}
            </Button>
          </div>
          <p className="px-2 pb-2 text-xs text-table-secondary">{text('scanCameraFrame')}</p>
        </div>
      )}

      {error && (
        <p role="alert" className="text-sm text-red-700 dark:text-red-300">
          {text('scanCameraDenied')}
        </p>
      )}
      <p className="text-xs text-table-secondary">
        <ImageUp aria-hidden="true" className="mr-1 inline" size={14} />
        {text('scanHint')}
      </p>
    </div>
  );
}

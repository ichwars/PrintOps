import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, Box, Flame, RectangleHorizontal, RefreshCw, VideoOff, WifiOff } from 'lucide-react';
import { getAuthToken, type QueuePreheatStatus } from '../api/client';
import { QueuePreheatBadge } from './QueuePreheatBadge';
import { formatDuration, formatETA, type TimeFormat } from '../utils/date';
import { useStreamImgRef } from '../hooks/useStreamImgRef';
import { useCameraViewport } from '../hooks/useCameraViewport';
import { useCameraFeedRecovery } from '../hooks/useCameraFeedRecovery';
import { useCameraFeedAccess } from '../hooks/useCameraStreamToken';

export type CameraTileMode = 'live' | 'snapshot' | 'paused';
export type CameraTileStatusMode = 'off' | 'compact' | 'full';

/** The heater readings a tile shows in the full overlay (#3479). */
export interface CameraTileTemperatures {
  nozzle?: number;
  nozzle_2?: number;
  bed?: number;
  chamber?: number;
}

interface CameraTileProps {
  printerId: number;
  printerName: string;
  cameraRotation?: number;
  mode: CameraTileMode;
  snapshotIntervalMs: number;
  connected: boolean;
  cameraToken?: string | null;
  disabled?: boolean;
  onClick?: () => void;
  // Optional status overlay — wired by CameraWall from the shared
  // ['printerStatus', id] query. All optional so existing tests don't break.
  statusMode?: CameraTileStatusMode;
  printerState?: string | null;
  preheat?: QueuePreheatStatus | null;
  progress?: number | null;
  remainingMin?: number | null;
  layerNum?: number | null;
  totalLayers?: number | null;
  printName?: string | null;
  hmsErrorCount?: number;
  // Full overlay only (#3479): the heaters, on every connected tile, and the
  // finish time beside the time left while printing.
  temperatures?: CameraTileTemperatures | null;
  timeFormat?: TimeFormat;
}

// Tiles render lighter than EmbeddedCameraViewer's full window: lower fps,
// no drag/resize/zoom shell, and snapshot fallback when off-cap. The server
// still does the MJPEG fan-out, so per-tile cost is one TLS pull on the wire.
const LIVE_FPS = 8;

type StatusBucket = 'printing' | 'paused' | 'finished' | 'error' | 'idle';

function classifyState(state: string | null | undefined, hmsErrorCount: number): StatusBucket {
  if (hmsErrorCount > 0) return 'error';
  switch (state) {
    case 'RUNNING':
      return 'printing';
    case 'PAUSE':
      return 'paused';
    case 'FINISH':
    case 'FAILED':
      return 'finished';
    default:
      return 'idle';
  }
}

const BUCKET_CHIP_CLASS: Record<StatusBucket, string> = {
  printing: 'bg-bambu-green/85 text-black',
  paused: 'bg-amber-500/85 text-black',
  finished: 'bg-sky-500/80 text-white',
  error: 'bg-red-500/85 text-white',
  idle: 'bg-bambu-dark-tertiary/80 text-bambu-gray',
};

export function CameraTile({
  printerId,
  printerName,
  cameraRotation = 0,
  mode,
  snapshotIntervalMs,
  connected,
  cameraToken,
  onClick,
  disabled = false,
  statusMode = 'off',
  printerState = null,
  preheat = null,
  progress = null,
  remainingMin = null,
  layerNum = null,
  totalLayers = null,
  printName = null,
  hmsErrorCount = 0,
  temperatures = null,
  timeFormat = 'system',
}: CameraTileProps) {
  const { t } = useTranslation();
  const [bust, setBust] = useState(0);
  const [errored, setErrored] = useState(false);
  // No frame has arrived yet for the current feed — show a subtle placeholder
  // instead of an unexplained black tile for the 1-3s the connection takes.
  const [loaded, setLoaded] = useState(false);
  const access = useCameraFeedAccess(cameraToken);
  const recovery = useCameraFeedRecovery(
    access.enabled && connected && mode === 'live',
    `${printerId}:${access.token ?? ''}`,
  );
  const lastModeRef = useRef<CameraTileMode>(mode);
  const snapshotRetriedRef = useRef(false);
  const viewportRef = useRef<HTMLButtonElement>(null);
  const frameBounds = useCameraViewport(viewportRef, cameraRotation);

  // Tell the backend to release its MJPEG transcoder when this tile stops
  // being live — either by unmounting or by transitioning to snapshot/paused.
  // EmbeddedCameraViewer uses the same /camera/stop with keepalive on unmount.
  useEffect(() => {
    const wasLive = lastModeRef.current === 'live';
    const isLive = mode === 'live';
    lastModeRef.current = mode;
    if (wasLive && !isLive) {
      const headers: Record<string, string> = {};
      const token = getAuthToken();
      if (token) headers['Authorization'] = `Bearer ${token}`;
      fetch(`/api/v1/printers/${printerId}/camera/stop`, {
        method: 'POST',
        keepalive: true,
        headers,
      }).catch(() => {});
    }
    setErrored(false);
    setLoaded(false);
    snapshotRetriedRef.current = false;
  }, [mode, printerId, access.token]);

  useEffect(() => {
    return () => {
      if (lastModeRef.current === 'live') {
        const headers: Record<string, string> = {};
        const token = getAuthToken();
        if (token) headers['Authorization'] = `Bearer ${token}`;
        fetch(`/api/v1/printers/${printerId}/camera/stop`, {
          method: 'POST',
          keepalive: true,
          headers,
        }).catch(() => {});
      }
    };
  }, [printerId]);

  useEffect(() => {
    if (mode !== 'snapshot') return;
    const interval = setInterval(() => setBust((b) => b + 1), snapshotIntervalMs);
    return () => clearInterval(interval);
  }, [mode, snapshotIntervalMs]);

  const tokenParam = access.token ? `&token=${encodeURIComponent(access.token)}` : '';
  const liveUrl = `/api/v1/printers/${printerId}/camera/stream?fps=${LIVE_FPS}&t=${recovery.imageKey}`;
  const snapshotUrl = `/api/v1/printers/${printerId}/camera/snapshot?t=${bust}`;
  const source = mode === 'live' ? liveUrl : snapshotUrl;
  const attachImage = useStreamImgRef(access.enabled && !recovery.waiting ? source + tokenParam : undefined, recovery.imageRef);

  const handleClick = () => {
    if (onClick) onClick();
  };

  const rotation = cameraRotation ? `rotate(${cameraRotation}deg)` : undefined;

  const cameraStyle = frameBounds ? {
    ...frameBounds, maxWidth: 'none', position: 'absolute' as const, top: '50%', left: '50%',
    transform: `translate(-50%, -50%) ${rotation}`,
  } : { transform: rotation };
  const bucket = classifyState(printerState, hmsErrorCount);
  // Hide chip for idle to keep cold walls clean; always show when something
  // is happening (printing/paused/finished/error).
  const isPrintingOrPaused = bucket === 'printing' || bucket === 'paused';
  const activePreheat = !isPrintingOrPaused && bucket !== 'error' && printerState !== 'FAILED' ? preheat : null;
  const showChip = connected && statusMode !== 'off' && (activePreheat || bucket !== 'idle');
  const showInfoStrip = connected && statusMode === 'full' && isPrintingOrPaused;
  const fileLabel = printName ?? null;
  const progressPct = progress != null ? Math.round(progress) : null;
  const hasLayers = layerNum != null && totalLayers != null && totalLayers > 0;
  const hasRemaining = remainingMin != null && remainingMin > 0;
  // Heaters a printer has no sensor for are absent from its status, not 0.
  const showTemps = connected && statusMode === 'full' && temperatures != null;
  const nozzleTemps = [temperatures?.nozzle, temperatures?.nozzle_2].filter(
    (v): v is number => v != null,
  );

  return (
    <button
      ref={viewportRef}
      type="button"
      disabled={disabled}
      onClick={handleClick}
      className="group relative aspect-video w-full overflow-hidden rounded-lg border border-bambu-dark-tertiary bg-black text-left focus:outline-none focus:ring-2 focus:ring-bambu-green disabled:cursor-not-allowed disabled:opacity-50"
      title={printerName}
    >
      {!connected || mode === 'paused' || !access.enabled ? (
        <div className="absolute inset-0 flex items-center justify-center bg-bambu-dark/60">
          {connected ? (
            <VideoOff className="h-8 w-8 text-bambu-gray/70" aria-hidden="true" />
          ) : (
            <WifiOff className="h-8 w-8 text-bambu-gray/70" aria-hidden="true" />
          )}
        </div>
      ) : errored || recovery.failed ? (
        <div className="absolute inset-0 flex flex-col items-center justify-center gap-1 bg-black/80 text-bambu-gray">
          <VideoOff className="h-7 w-7" aria-hidden="true" />
          <span className="text-xs">{t('printers.camWall.noSignal')}</span>
        </div>
      ) : (
        <>
          <img
            key={`${mode}-${mode === 'live' ? recovery.imageKey : bust}`}
            ref={attachImage}
            data-camera-token-managed
            alt={printerName}
            draggable={false}
            loading="lazy"
            className="h-full w-full select-none object-contain"
            style={cameraStyle}
            onLoad={() => {
              setLoaded(true);
              if (mode === 'live') recovery.onLoad();
              snapshotRetriedRef.current = false;
            }}
            onError={(event) => {
              if (!event.currentTarget.getAttribute('src')) return;
              if (mode === 'live') {
                recovery.onError();
                return;
              }
              if (mode === 'snapshot' && !snapshotRetriedRef.current) {
                snapshotRetriedRef.current = true;
                return;
              }
              setErrored(true);
            }}
          />
          {mode === 'live' && (
            <canvas
              ref={recovery.lastFrameRef}
              hidden
              aria-hidden="true"
              className="absolute inset-0 h-full w-full select-none object-contain"
              style={cameraStyle}
            />
          )}
          {(!loaded || recovery.waiting) && (
            // Deliberately not reset when the img remounts on a snapshot
            // bust or a 60 s live renewal — that path swaps the frame within
            // a tick and a spinner flash every poll would read as flicker.
            // The waiting case (src released entirely) does show it.
            <span className="absolute inset-0 flex items-center justify-center bg-black/40" aria-hidden="true">
              <RefreshCw className="h-5 w-5 animate-spin text-bambu-gray/70" />
            </span>
          )}
        </>
      )}

      {/* Status chip (top-left) */}
      {showChip && (activePreheat ? (
        <QueuePreheatBadge className="absolute left-2 top-2 right-16" phase={activePreheat} />
      ) : (
        <span
          className={`absolute left-2 top-2 flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${BUCKET_CHIP_CLASS[bucket]}`}
        >
          {hmsErrorCount > 0 && (
            <AlertTriangle
              className="h-3 w-3"
              aria-hidden="true"
            />
          )}
          <span>{t(`printers.status.${bucket}`)}</span>
        </span>
      ))}

      {/* Mode indicator (top-right) */}
      <span
        className={`absolute right-2 top-2 rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${
          mode === 'live'
            ? 'bg-red-500/80 text-white'
            : mode === 'snapshot'
              ? 'bg-amber-500/70 text-black'
              : 'bg-bambu-dark-tertiary/70 text-bambu-gray'
        }`}
      >
        {mode === 'live'
          ? t('printers.camWall.live')
          : mode === 'snapshot'
            ? t('printers.camWall.snap')
            : t('printers.camWall.off')}
      </span>

      {/* Bottom overlay: name + (when full) print info */}
      <div className="absolute inset-x-0 bottom-0 bg-gradient-to-t from-black/85 via-black/55 to-transparent px-2 pb-1.5 pt-3 text-white">
        {showInfoStrip && (
          <div className="mb-0.5 space-y-0.5 text-[11px] leading-tight text-white/90">
            {fileLabel && (
              <div className="truncate" title={fileLabel}>
                {fileLabel}
              </div>
            )}
            <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-bambu-gray">
              {progressPct != null && (
                <span className="font-semibold text-white">{progressPct}%</span>
              )}
              {hasLayers && (
                <span>
                  {t('printers.camWall.layer', {
                    cur: layerNum,
                    total: totalLayers,
                  })}
                </span>
              )}
              {hasRemaining && (
                <span>
                  {t('printers.camWall.timeLeft', {
                    time: formatDuration((remainingMin ?? 0) * 60),
                  })}
                </span>
              )}
              {/* A paused print has no finish time: it moves with the pause. */}
              {hasRemaining && bucket === 'printing' && (
                <span>
                  {t('printers.camWall.eta', { time: formatETA(remainingMin ?? 0, timeFormat, t) })}
                </span>
              )}
            </div>
          </div>
        )}
        {showTemps && (
          <div className="mb-0.5 flex flex-wrap items-center gap-x-2 text-[11px] leading-tight text-bambu-gray">
            {nozzleTemps.length > 0 && (
              <span className="flex items-center gap-0.5" title={t('printers.temperatures.nozzle')}>
                <Flame className="h-3 w-3" aria-label={t('printers.temperatures.nozzle')} />
                {nozzleTemps.map((v) => `${Math.round(v)}°`).join(' / ')}
              </span>
            )}
            {temperatures?.bed != null && (
              <span className="flex items-center gap-0.5" title={t('printers.temperatures.bed')}>
                <RectangleHorizontal className="h-3 w-3" aria-label={t('printers.temperatures.bed')} />
                {Math.round(temperatures.bed)}°
              </span>
            )}
            {temperatures?.chamber != null && (
              <span className="flex items-center gap-0.5" title={t('printers.temperatures.chamber')}>
                <Box className="h-3 w-3" aria-label={t('printers.temperatures.chamber')} />
                {Math.round(temperatures.chamber)}°
              </span>
            )}
          </div>
        )}
        <span className="block truncate text-xs font-medium">{printerName}</span>
      </div>
    </button>
  );
}

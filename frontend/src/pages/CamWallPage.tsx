import { saveCamWallControlsMode, savedCamWallControlsMode } from '../components/camWallControls';
import { useMemo, useState } from 'react';
import { Navigate, useLocation, useNavigate, useSearchParams } from 'react-router';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { CameraWall, type CameraWallStatus } from '../components/CameraWall';
import { type CameraTileStatusMode } from '../components/CameraTile';
import { ApiError, api } from '../api/client';
import { AuthRetrying } from '../components/AuthRetrying';
import { useAuth } from '../contexts/AuthContext';
import { isIosHomeScreenApp, openCameraWindow } from '../utils/cameraWindow';
import { readCameraWallSize } from '../utils/cameraWallSize';

const KIOSK_POLL_MS = 5000;

function retryableKioskError(error: unknown): boolean {
  return !(error instanceof ApiError) || error.status >= 500 || error.status === 408 || error.status === 429;
}
const DEFAULT_MAX_LIVE = 4;
const DEFAULT_SNAPSHOT_SEC = 8;
const MIN_MAX_LIVE = 1;
const MAX_MAX_LIVE = 16;
const MIN_SNAPSHOT_SEC = 2;
const MAX_SNAPSHOT_SEC = 60;

function clampInt(raw: string | null, fallback: number, min: number, max: number): number {
  const n = parseInt(raw ?? '', 10);
  if (!Number.isFinite(n)) return fallback;
  return Math.min(max, Math.max(min, n));
}

function fromUrlOrStorage(
  params: URLSearchParams,
  urlKey: string,
  storageKey: string,
  fallback: number,
  min: number,
  max: number,
): number {
  if (params.has(urlKey)) return clampInt(params.get(urlKey), fallback, min, max);
  return clampInt(localStorage.getItem(storageKey), fallback, min, max);
}

export function CamWallPage() {
  const { t } = useTranslation();
  const location = useLocation();
  const navigate = useNavigate();
  const { authEnabled, loading: authLoading, authRetrying, user } = useAuth();
  const [searchParams] = useSearchParams();

  const token = searchParams.get('token');
  const kiosk = token != null && token !== '';

  const [maxLive, setMaxLive] = useState(() =>
    fromUrlOrStorage(searchParams, 'maxLive', 'camWallMaxLive', DEFAULT_MAX_LIVE, MIN_MAX_LIVE, MAX_MAX_LIVE),
  );
  const [snapshotIntervalSec, setSnapshotIntervalSec] = useState(() =>
    fromUrlOrStorage(
      searchParams,
      'interval',
      'camWallSnapshotSec',
      DEFAULT_SNAPSHOT_SEC,
      MIN_SNAPSHOT_SEC,
      MAX_SNAPSHOT_SEC,
    ),
  );
  const [controlsMode, setControlsMode] = useState(savedCamWallControlsMode);
  const [statusMode, setStatusMode] = useState<CameraTileStatusMode>(() => {
    const requested = searchParams.get('status') ?? localStorage.getItem('camWallStatusMode');
    const allowed: CameraTileStatusMode[] = kiosk ? ['off', 'compact'] : ['off', 'compact', 'full'];
    return allowed.includes(requested as CameraTileStatusMode)
      ? (requested as CameraTileStatusMode)
      : 'compact';
  });

  const kioskQuery = useQuery({
    queryKey: ['camwall-printers', token],
    queryFn: () => api.getCamWallPrinters(token ?? undefined),
    enabled: kiosk,
    retry: false,
    refetchInterval: query => retryableKioskError(query.state.error) ? KIOSK_POLL_MS : false,
  });

  const printersQuery = useQuery({
    queryKey: ['printers'],
    queryFn: () => api.getPrinters(),
    enabled: !kiosk && !authLoading && !authRetrying && (!authEnabled || user !== null),
    refetchInterval: KIOSK_POLL_MS,
  });

  // The finish time on the tiles follows the user's 12h/24h choice (#3479).
  // A kiosk token reaches no settings: its tiles show no finish time anyway.
  const signedIn = !kiosk && !authLoading && (!authEnabled || user !== null);
  const { data: uiSettings } = useQuery({ queryKey: ['settings', 'ui-flags'], queryFn: api.getUiFlags, enabled: signedIn });

  const kioskStatuses = useMemo(() => {
    const map = new Map<number, CameraWallStatus | undefined>();
    for (const printer of kioskQuery.data ?? []) {
      map.set(printer.id, {
        connected: printer.connected,
        state: printer.state,
        queue_preheat: printer.queue_preheat,
        progress: printer.progress,
        remaining_time: printer.remaining_time,
        layer_num: printer.layer_num,
        total_layers: printer.total_layers,
        hms_errors: printer.hms_errors,
      });
    }
    return map;
  }, [kioskQuery.data]);

  if ((!kiosk && authRetrying) || (kiosk && kioskQuery.isError && retryableKioskError(kioskQuery.error))) {
    return <AuthRetrying />;
  }

  if (!kiosk && authLoading) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-bambu-dark text-bambu-gray">
        {t('common.loading')}
      </div>
    );
  }

  if (!kiosk && authEnabled && !user) {
    return <Navigate to="/login" replace state={{ from: location }} />;
  }

  const query = kiosk ? kioskQuery : printersQuery;
  const printers = kiosk ? (kioskQuery.data ?? []) : (printersQuery.data ?? []);

  if (query.isError) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-bambu-dark p-6 text-center">
        <p className="max-w-md text-sm text-red-400">
          {kiosk ? t('printers.camWall.page.tokenRejected') : t('printers.camWall.page.loadFailed')}
        </p>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-bambu-dark p-4">
      <CameraWall
        cameraToken={token}
        tileSize={readCameraWallSize(searchParams.get('size'))}
        printers={printers}
        maxLive={maxLive}
        snapshotIntervalSec={snapshotIntervalSec}
        statusMode={statusMode}
        statuses={kiosk ? kioskStatuses : undefined}
        showSettings={!kiosk}
        // Read-only on a kiosk wall: its token cannot control a printer, and
        // nobody stands at the screen (#3479).
        showControls={!kiosk}
        controlsMode={controlsMode}
        onChangeControlsMode={(next) => {
          setControlsMode(next);
          saveCamWallControlsMode(next);
        }}
        timeFormat={uiSettings?.time_format || 'system'}
        onTileClick={kiosk ? undefined : (id) => {
          if (isIosHomeScreenApp()) navigate(`/camera/${id}`, { state: { fromCamWall: true } });
          else openCameraWindow(id);
        }}
        onChangeMaxLive={(next) => {
          setMaxLive(next);
          localStorage.setItem('camWallMaxLive', String(next));
        }}
        onChangeSnapshotIntervalSec={(next) => {
          setSnapshotIntervalSec(next);
          localStorage.setItem('camWallSnapshotSec', String(next));
        }}
        onChangeStatusMode={(next) => {
          setStatusMode(next);
          localStorage.setItem('camWallStatusMode', next);
        }}
      />
    </div>
  );
}

export default CamWallPage;

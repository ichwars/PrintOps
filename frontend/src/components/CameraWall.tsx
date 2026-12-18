import { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { cameraWallGrid } from '../utils/cameraWallSize';
import { NumberField } from './ui';
import { useQueries } from '@tanstack/react-query';
import { Settings as SettingsIcon } from 'lucide-react';
import { CameraTile, type CameraTileMode, type CameraTileStatusMode } from './CameraTile';
import { CameraTileControls } from './CameraTileControls';
import type { CamWallControlsMode } from './camWallControls';
import { usePageVisibility } from '../hooks/usePageVisibility';
import { filterKnownHMSErrors } from './HMSErrorModal';
import { api, type PrinterStatus } from '../api/client';
import type { TimeFormat } from '../utils/date';

export interface CameraWallPrinter {
  id: number;
  name: string;
  camera_rotation?: number;
}

export interface CameraWallStatus {
  connected?: boolean;
  state?: string | null;
  queue_preheat?: PrinterStatus['queue_preheat'];
  progress?: number | null;
  remaining_time?: number | null;
  layer_num?: number | null;
  total_layers?: number | null;
  subtask_name?: string | null;
  gcode_file?: string | null;
  hms_errors?: PrinterStatus['hms_errors'];
  // Not in the kiosk feed: a kiosk tile shows neither (#3479).
  temperatures?: PrinterStatus['temperatures'];
  chamber_light?: boolean;
}

interface CameraWallProps {
  printers: CameraWallPrinter[];
  maxLive: number;
  snapshotIntervalSec: number;
  statusMode: CameraTileStatusMode;
  launchDisabled?: boolean;
  onTileClick?: (printerId: number, printerName: string) => void;
  onChangeMaxLive: (next: number) => void;
  onChangeSnapshotIntervalSec: (next: number) => void;
  onChangeStatusMode: (next: CameraTileStatusMode) => void;
  statuses?: Map<number, CameraWallStatus | undefined>;
  cameraToken?: string | null;
  showSettings?: boolean;
  tileSize?: number;
  // Pause/resume, stop and the chamber light on each tile (#3479), for a user
  // with printers:control. Never on a kiosk wall: nobody stands at a TV, and
  // its token is read-only.
  showControls?: boolean;
  // Whether those controls wait for hover or are always shown. The setting is
  // offered only on a wall that has the controls.
  controlsMode?: CamWallControlsMode;
  onChangeControlsMode?: (next: CamWallControlsMode) => void;
  timeFormat?: TimeFormat;
}

const MIN_MAX_LIVE = 1;
const MAX_MAX_LIVE = 16;
const MIN_SNAPSHOT_SEC = 2;
const MAX_SNAPSHOT_SEC = 60;
const STATUS_MODES: CameraTileStatusMode[] = ['off', 'compact', 'full'];
const CONTROLS_MODES: CamWallControlsMode[] = ['hover', 'always'];

export function CameraWall({
  printers,
  maxLive,
  snapshotIntervalSec,
  statusMode,
  onTileClick,
  launchDisabled = false,
  onChangeMaxLive,
  onChangeSnapshotIntervalSec,
  onChangeStatusMode,
  statuses,
  cameraToken,
  showSettings: settingsEnabled = true,
  tileSize = 2,
  showControls = false,
  controlsMode = 'hover',
  onChangeControlsMode,
  timeFormat = 'system',
}: CameraWallProps) {
  const { t } = useTranslation();
  const tileRefs = useRef<Map<number, HTMLDivElement | null>>(new Map());
  // A background tab pulls no frames at all — pause every tile (snapshot
  // polling included) until the wall is foreground again.
  const pageVisible = usePageVisibility();

  // Reuses the same ['printerStatus', id] cache that each PrinterCard
  // populates, so flipping between Cards and Cam Wall is instant.
  const ownQueries = statuses ? [] : printers;
  const statusQueries = useQueries({
    queries: ownQueries.map((p) => ({
      queryKey: ['printerStatus', p.id],
      queryFn: () => api.getPrinterStatus(p.id),
      staleTime: 5000,
    })),
  });
  const fetchedStatuses = useMemo(() => {
    const map = new Map<number, CameraWallStatus | undefined>();
    ownQueries.forEach((p, i) => {
      map.set(p.id, statusQueries[i]?.data);
    });
    return map;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [printers, statusQueries, statuses]);
  const statusByPrinter = statuses ?? fetchedStatuses;
  const [visibleIds, setVisibleIds] = useState<Set<number>>(() => new Set());
  const [showSettings, setShowSettings] = useState(false);
  const settingsRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!showSettings) return;
    const handler = (e: MouseEvent) => {
      if (settingsRef.current && !settingsRef.current.contains(e.target as Node)) {
        setShowSettings(false);
      }
    };
    document.addEventListener('mousedown', handler);
    return () => document.removeEventListener('mousedown', handler);
  }, [showSettings]);

  // IntersectionObserver with hysteresis: a tile becomes "visible" once
  // ≥40% of it is on-screen, but only drops back out below 10%. Without the
  // lower exit threshold, slow-scrolling a tile across the 40% line flips
  // it between live and paused — each flip tears the whole stream down
  // (POST /camera/stop) and rebuilds it, which reads as flicker and burns
  // bandwidth and battery.
  useEffect(() => {
    const observer = new IntersectionObserver(
      (entries) => {
        setVisibleIds((prev) => {
          const next = new Set(prev);
          for (const entry of entries) {
            const id = Number((entry.target as HTMLElement).dataset.printerId);
            if (!Number.isFinite(id)) continue;
            if (entry.intersectionRatio >= 0.4) next.add(id);
            else if (entry.intersectionRatio < 0.1) next.delete(id);
          }
          return next;
        });
      },
      { threshold: [0, 0.1, 0.4] },
    );

    for (const [, el] of tileRefs.current) {
      if (el) observer.observe(el);
    }
    return () => observer.disconnect();
  }, [printers]);

  // Live slot allocation: visible tiles get live up to `maxLive`, in printer
  // list order so the assignment is stable. Visible-but-over-cap fall back to
  // snapshot polling. Off-screen tiles render paused (no network). Disconnected
  // printers also render paused regardless of visibility — there's nothing to
  // stream and burning a live-budget slot on them would starve a working tile.
  const modeByPrinter = useMemo(() => {
    const map = new Map<number, CameraTileMode>();
    let liveBudget = Math.max(0, maxLive);
    for (const p of printers) {
      const connected = statusByPrinter.get(p.id)?.connected ?? false;
      if (!pageVisible || !visibleIds.has(p.id) || !connected) {
        map.set(p.id, 'paused');
        continue;
      }
      if (liveBudget > 0) {
        map.set(p.id, 'live');
        liveBudget -= 1;
      } else {
        map.set(p.id, 'snapshot');
      }
    }
    return map;
  }, [printers, visibleIds, maxLive, statusByPrinter, pageVisible]);

  if (printers.length === 0) {
    return (
      <div className="rounded-lg border border-bambu-dark-tertiary bg-bambu-dark p-6 text-center text-bambu-gray">
        {t('printers.camWall.noPrinters')}
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between text-xs text-bambu-gray">
        <span>
          {t('printers.camWall.summary', {
            live: Array.from(modeByPrinter.values()).filter((m) => m === 'live').length,
            snap: Array.from(modeByPrinter.values()).filter((m) => m === 'snapshot').length,
            total: printers.length,
          })}
        </span>
        {settingsEnabled && (
        <div className="relative" ref={settingsRef}>
          <button
            type="button"
            onClick={() => setShowSettings((v) => !v)}
            className="flex h-7 items-center gap-1 rounded-md border border-bambu-dark-tertiary bg-bambu-dark px-2 text-white hover:bg-bambu-dark-tertiary"
            title={t('printers.camWall.settings.title')}
          >
            <SettingsIcon className="h-3.5 w-3.5" />
            <span>{t('printers.camWall.settings.title')}</span>
          </button>
          {showSettings && (
            <div className="absolute right-0 top-9 z-30 w-72 space-y-3 rounded-lg border border-bambu-dark-tertiary bg-bambu-dark-secondary p-3 shadow-xl">
              <label className="block space-y-1">
                <span className="text-xs font-medium text-white">
                  {t('printers.camWall.settings.maxLive')}
                </span>
                <NumberField
                  min={MIN_MAX_LIVE}
                  max={MAX_MAX_LIVE}
                  value={maxLive}
                  onChange={(e) => {
                    const n = Math.min(
                      MAX_MAX_LIVE,
                      Math.max(MIN_MAX_LIVE, Number(e.target.value) || MIN_MAX_LIVE),
                    );
                    onChangeMaxLive(n);
                  }}
                  className="w-full rounded-md border border-bambu-dark-tertiary bg-bambu-dark px-2 py-1 text-sm text-white"
                />
                <span className="block text-[11px] text-bambu-gray">
                  {t('printers.camWall.settings.maxLiveHint')}
                </span>
              </label>
              <label className="block space-y-1">
                <span className="text-xs font-medium text-white">
                  {t('printers.camWall.settings.snapshotInterval')}
                </span>
                <NumberField
                  min={MIN_SNAPSHOT_SEC}
                  max={MAX_SNAPSHOT_SEC}
                  value={snapshotIntervalSec}
                  onChange={(e) => {
                    const n = Math.min(
                      MAX_SNAPSHOT_SEC,
                      Math.max(MIN_SNAPSHOT_SEC, Number(e.target.value) || MIN_SNAPSHOT_SEC),
                    );
                    onChangeSnapshotIntervalSec(n);
                  }}
                  className="w-full rounded-md border border-bambu-dark-tertiary bg-bambu-dark px-2 py-1 text-sm text-white"
                />
                <span className="block text-[11px] text-bambu-gray">
                  {t('printers.camWall.settings.snapshotIntervalHint')}
                </span>
              </label>
              <div className="space-y-1">
                <span className="block text-xs font-medium text-white">
                  {t('printers.camWall.settings.statusOverlay')}
                </span>
                <div
                  role="radiogroup"
                  aria-label={t('printers.camWall.settings.statusOverlay')}
                  className="flex overflow-hidden rounded-md border border-bambu-dark-tertiary"
                >
                  {STATUS_MODES.map((m) => (
                    <button
                      key={m}
                      type="button"
                      role="radio"
                      aria-checked={statusMode === m}
                      onClick={() => onChangeStatusMode(m)}
                      className={`flex-1 px-2 py-1 text-xs ${
                        statusMode === m
                          ? 'bg-bambu-green text-black font-semibold'
                          : 'bg-bambu-dark text-white hover:bg-bambu-dark-tertiary'
                      }`}
                    >
                      {t(`printers.camWall.statusMode.${m}`)}
                    </button>
                  ))}
                </div>
                <span className="block text-[11px] text-bambu-gray">
                  {t('printers.camWall.settings.statusOverlayHint')}
                </span>
              </div>
              {showControls && onChangeControlsMode && (
                <div className="space-y-1">
                  <span className="block text-xs font-medium text-white">
                    {t('printers.camWall.settings.controls')}
                  </span>
                  <div
                    role="radiogroup"
                    aria-label={t('printers.camWall.settings.controls')}
                    className="flex overflow-hidden rounded-md border border-bambu-dark-tertiary"
                  >
                    {CONTROLS_MODES.map((m) => (
                      <button
                        key={m}
                        type="button"
                        role="radio"
                        aria-checked={controlsMode === m}
                        onClick={() => onChangeControlsMode(m)}
                        className={`flex-1 px-2 py-1 text-xs ${
                          controlsMode === m
                            ? 'bg-bambu-green text-black font-semibold'
                            : 'bg-bambu-dark text-white hover:bg-bambu-dark-tertiary'
                        }`}
                      >
                        {t(`printers.camWall.controlsMode.${m}`)}
                      </button>
                    ))}
                  </div>
                  <span className="block text-[11px] text-bambu-gray">
                    {t('printers.camWall.settings.controlsHint')}
                  </span>
                </div>
              )}
            </div>
          )}
        </div>
        )}
      </div>

      <div className={`grid gap-3 ${cameraWallGrid(tileSize)}`} data-testid="camwall-grid">
        {printers.map((p) => {
          const mode = modeByPrinter.get(p.id) ?? 'paused';
          const status = statusByPrinter.get(p.id);
          return (
            <div
              key={p.id}
              ref={(el) => {
                tileRefs.current.set(p.id, el);
              }}
              data-printer-id={p.id}
              className="group/tile relative"
            >
              <CameraTile
                cameraToken={cameraToken}
                printerId={p.id}
                printerName={p.name}
                cameraRotation={p.camera_rotation}
                mode={mode}
                snapshotIntervalMs={snapshotIntervalSec * 1000}
                connected={statusByPrinter.get(p.id)?.connected ?? false}
                statusMode={statusMode}
                printerState={statusByPrinter.get(p.id)?.state ?? null}
                preheat={status?.queue_preheat}
                progress={statusByPrinter.get(p.id)?.progress ?? null}
                remainingMin={statusByPrinter.get(p.id)?.remaining_time ?? null}
                layerNum={statusByPrinter.get(p.id)?.layer_num ?? null}
                totalLayers={statusByPrinter.get(p.id)?.total_layers ?? null}
                printName={
                  statusByPrinter.get(p.id)?.subtask_name ??
                  statusByPrinter.get(p.id)?.gcode_file ??
                  null
                }
                hmsErrorCount={
                  filterKnownHMSErrors(statusByPrinter.get(p.id)?.hms_errors ?? []).length
                }
                disabled={launchDisabled}
                temperatures={status?.temperatures ?? null}
                timeFormat={timeFormat}
                onClick={onTileClick ? () => onTileClick(p.id, p.name) : undefined}
              />
              {/* Beside the tile, not in it: the tile is a button. Shown on
                  hover or focus where there is a pointer, always on a touch
                  screen, which has no hover. */}
              {showControls && (
                <div
                  data-testid="camwall-tile-controls"
                  className={`absolute right-2 top-8 ${
                    controlsMode === 'always'
                      ? ''
                      : 'opacity-0 transition-opacity focus-within:opacity-100 group-hover/tile:opacity-100 [@media(hover:none)]:opacity-100'
                  }`}
                >
                  <CameraTileControls
                    printerId={p.id}
                    printerName={p.name}
                    connected={status?.connected ?? false}
                    printerState={status?.state ?? null}
                    chamberLight={status?.chamber_light ?? null}
                  />
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

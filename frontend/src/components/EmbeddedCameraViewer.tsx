import { useState, useEffect, useRef, useCallback } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { X, RefreshCw, AlertTriangle, Maximize2, Minimize2, GripVertical, WifiOff, ZoomIn, ZoomOut, Fullscreen, Minimize, Stethoscope, ExternalLink } from 'lucide-react';
import { api, getAuthToken, withStreamToken } from '../api/client';
import { useToast } from '../contexts/ToastContext';
import { useAuth } from '../contexts/AuthContext';
import { useCameraStream } from '../hooks/useCameraStream';
import { useStreamImgRef } from '../hooks/useStreamImgRef';
import { useCameraViewport } from '../hooks/useCameraViewport';
import { ChamberLight } from './icons/ChamberLight';
import { SkipObjectsModal, SkipObjectsIcon } from './SkipObjectsModal';
import { CameraDiagnoseModal } from './CameraDiagnoseModal';
import { useCameraViewPreference } from '../hooks/useCameraViewPreference';
import { usePageVisibility } from '../hooks/usePageVisibility';
import { CameraViewPreferenceSelect } from './CameraViewPreferenceSelect';
import { isIosHomeScreenApp, openCameraWindow } from '../utils/cameraWindow';

export interface EmbeddedCameraViewerProps {
  printerId: number;
  printerName: string;
  viewerIndex?: number;  // Used to offset multiple viewers
  onClose: () => void;
}

const STORAGE_KEY_PREFIX = 'embeddedCameraState_';
const MAX_RECONNECT_ATTEMPTS = 5;
const INITIAL_RECONNECT_DELAY = 2000;
const MAX_RECONNECT_DELAY = 30000;
const STALL_CHECK_INTERVAL = 5000;

interface CameraState {
  x: number;
  y: number;
  width: number;
  height: number;
}

/** Viewport rectangle clear of the status bar, Dynamic Island and home indicator. */
function safeBounds() {
  // Custom properties do not resolve env() to pixels, a padding using them does.
  const probe = document.createElement('div');
  probe.dataset.safeAreaProbe = '';
  probe.style.cssText = 'position:fixed;visibility:hidden;padding:var(--safe-top) var(--safe-right) var(--safe-bottom) var(--safe-left)';
  document.body.appendChild(probe);
  const style = getComputedStyle(probe);
  const inset = (value: string) => parseFloat(value) || 0;
  const bounds = {
    left: inset(style.paddingLeft),
    top: inset(style.paddingTop),
    right: window.innerWidth - inset(style.paddingRight),
    bottom: window.innerHeight - inset(style.paddingBottom),
  };
  probe.remove();
  return bounds;
}

function clampPosition(x: number, y: number, width: number, height: number, bounds = safeBounds()) {
  return {
    x: Math.max(bounds.left, Math.min(x, bounds.right - width)),
    y: Math.max(bounds.top, Math.min(y, bounds.bottom - height)),
  };
}

function fitToViewport(candidate: Partial<CameraState>): CameraState {
  const finite = (value: unknown, fallback: number) => typeof value === 'number' && Number.isFinite(value) ? value : fallback;
  const bounds = safeBounds();
  const width = Math.min(Math.max(200, finite(candidate.width, 400)), Math.max(1, bounds.right - bounds.left - 20));
  const height = Math.min(Math.max(150, finite(candidate.height, 300)), Math.max(1, bounds.bottom - bounds.top - 20));
  return {
    width,
    height,
    ...clampPosition(finite(candidate.x, window.innerWidth - 420), finite(candidate.y, 20), width, height, bounds),
  };
}

export function EmbeddedCameraViewer({ printerId, printerName, viewerIndex = 0, onClose }: EmbeddedCameraViewerProps) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const { showToast } = useToast();
  const { hasPermission } = useAuth();
  // Background tabs must not keep pulling a live stream: gate every stream
  // source, the MSE socket and the stall polling on foreground visibility.
  const pageVisible = usePageVisibility();
  const { data: printer, isPending: printerPending } = useQuery({
    queryKey: ['printer', printerId],
    queryFn: () => api.getPrinter(printerId),
    enabled: printerId > 0,
  });
  const { mode: streamMode, preference, setPreference, ready: preferenceReady, identity: preferenceIdentity } = useCameraViewPreference(printer?.serial_number);

  // Printer-specific storage key
  const storageKey = `${STORAGE_KEY_PREFIX}${printerId}`;

  // Load saved state or use defaults (offset for new viewers without saved state)
  const loadState = (): CameraState => {
    try {
      const saved = localStorage.getItem(storageKey);
      if (saved) {
        const savedState: unknown = JSON.parse(saved);
        if (savedState && typeof savedState === 'object') return fitToViewport(savedState);
      }
    } catch {
      // Ignore parse errors
    }
    // Offset new viewers so they don't stack exactly on top of each other
    const offset = viewerIndex * 30;
    return fitToViewport({ x: window.innerWidth - 420 - offset, y: safeBounds().top + 20 + offset });
  };

  const [state, setState] = useState<CameraState>(loadState);
  useEffect(() => {
    const keepVisible = () => setState((current) => fitToViewport(current));
    window.addEventListener('resize', keepVisible);
    return () => window.removeEventListener('resize', keepVisible);
  }, []);
  const [isDragging, setIsDragging] = useState(false);
  const [isResizing, setIsResizing] = useState(false);
  const [dragOffset, setDragOffset] = useState({ x: 0, y: 0 });
  const [isMinimized, setIsMinimized] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [zoomLevel, setZoomLevel] = useState(1);
  const [panOffset, setPanOffset] = useState({ x: 0, y: 0 });
  const [isPanning, setIsPanning] = useState(false);
  const [panStart, setPanStart] = useState({ x: 0, y: 0 });
  const [lastTouchDistance, setLastTouchDistance] = useState<number | null>(null);
  const [lastTouchCenter, setLastTouchCenter] = useState<{ x: number; y: number } | null>(null);

  // Stream state
  const [streamError, setStreamError] = useState(false);
  const [streamLoading, setStreamLoading] = useState(true);
  const [imageKey, setImageKey] = useState(Date.now());
  const [reconnectAttempts, setReconnectAttempts] = useState(0);
  const [isReconnecting, setIsReconnecting] = useState(false);
  const [reconnectCountdown, setReconnectCountdown] = useState(0);

  // MSE (fMP4-over-WebSocket, via go2rtc) is the primary player — see
  // useCameraStream. It only applies to built-in RTSP cameras (X1/X2D/H2/P2);
  // external cameras and chamber-image models (A1/P1) go straight to the
  // existing MJPEG <img> path below. Once MSE reports 'error' or
  // 'unsupported' we fall back permanently for this component's lifetime —
  // no flip-flopping between players on a flaky connection.
  const [mseGaveUp, setMseGaveUp] = useState(false);
  const useMjpeg = mseGaveUp || printer?.external_camera_enabled === true;

  const containerRef = useRef<HTMLDivElement>(null);
  const viewportRef = useRef<HTMLDivElement>(null);
  const frameBounds = useCameraViewport(viewportRef, printer?.camera_rotation ?? 0, !isMinimized);
  const frameLimits = frameBounds && { maxWidth: frameBounds.width, maxHeight: frameBounds.height, flexShrink: 0 };
  const imgRef = useRef<HTMLImageElement>(null);
  const reconnectTimerRef = useRef<NodeJS.Timeout | null>(null);
  const countdownIntervalRef = useRef<NodeJS.Timeout | null>(null);
  const stallCheckIntervalRef = useRef<NodeJS.Timeout | null>(null);

  const [showSkipObjectsModal, setShowSkipObjectsModal] = useState(false);
  // Modal opens from the error-state "Diagnose" button when the user
  // hits "Camera unavailable" — saves a round trip through "open a
  // ticket → wait for response → check setting". See #1395 follow-up.
  const [showDiagnoseModal, setShowDiagnoseModal] = useState(false);

  // Fetch printer status for light toggle and skip objects
  const { data: status } = useQuery({
    queryKey: ['printerStatus', printerId],
    queryFn: () => api.getPrinterStatus(printerId),
    refetchInterval: 30000,
    enabled: printerId > 0,
  });

  const { videoRef: mseVideoRef, status: mseStatus, reconnect: mseReconnect } = useCameraStream({
    printerId,
    enabled: preferenceReady && !isMinimized && pageVisible && streamMode === 'stream' && printerId > 0 && !!printer && !useMjpeg,
    onPlaying: () => {
      setStreamLoading(false);
      setStreamError(false);
    },
    onError: () => setMseGaveUp(true),
  });

  // Chamber light mutation with optimistic update
  const chamberLightMutation = useMutation({
    mutationFn: (on: boolean) => api.setChamberLight(printerId, on),
    onMutate: async (on) => {
      await queryClient.cancelQueries({ queryKey: ['printerStatus', printerId] });
      const previousStatus = queryClient.getQueryData(['printerStatus', printerId]);
      queryClient.setQueryData(['printerStatus', printerId], (old: typeof status) => ({
        ...old,
        chamber_light: on,
      }));
      return { previousStatus };
    },
    onSuccess: (_, on) => {
      showToast(t(`orders.runtimeDomain.cameraControls.${on ? 'lightOn' : 'lightOff'}`));
    },
    onError: (error: Error, _, context) => {
      if (context?.previousStatus) {
        queryClient.setQueryData(['printerStatus', printerId], context.previousStatus);
      }
      showToast(error.message || t('printers.toast.failedToControlChamberLight'), 'error');
    },
  });

  const isPrintingWithObjects = (status?.state === 'RUNNING' || status?.state === 'PAUSE') && (status?.printable_objects_count ?? 0) >= 2;

  // Save state to localStorage (printer-specific)
  useEffect(() => {
    const saveTimeout = setTimeout(() => {
      try { localStorage.setItem(storageKey, JSON.stringify(state)); } catch { /* Viewer stays usable without storage. */ }
    }, 500);
    return () => clearTimeout(saveTimeout);
  }, [state, storageKey]);

  // Cleanup on unmount
  const stopSentRef = useRef(false);
  useEffect(() => {
    stopSentRef.current = false;
    const stopUrl = `/api/v1/printers/${printerId}/camera/stop`;

    const sendStopOnce = () => {
      if (printerId > 0 && !stopSentRef.current) {
        stopSentRef.current = true;
        const headers: Record<string, string> = {};
        const token = getAuthToken();
        if (token) headers['Authorization'] = `Bearer ${token}`;
        fetch(stopUrl, { method: 'POST', keepalive: true, headers }).catch(() => {});
      }
    };

    // Closing the tab or navigating away unmounts nothing — the transcoder
    // would keep running until a server-side timeout. pagehide fires on real
    // unloads; a persisted (bfcache) pagehide is a freeze, not an unload —
    // the viewer resumes right where it left off, so the one-shot stop must
    // survive it. SPA navigations hit the unmount cleanup below.
    const handlePageHide = (event: PageTransitionEvent) => {
      if (event.persisted) return;
      sendStopOnce();
    };

    window.addEventListener('pagehide', handlePageHide);

    return () => {
      window.removeEventListener('pagehide', handlePageHide);
      sendStopOnce();
      if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
      if (countdownIntervalRef.current) clearInterval(countdownIntervalRef.current);
      if (stallCheckIntervalRef.current) clearInterval(stallCheckIntervalRef.current);
    };
  }, [printerId]);

  // A card or another viewer can change this printer's default in the same tab.
  useEffect(() => {
    setStreamLoading(true);
    setStreamError(false);
    setReconnectAttempts(0);
    setIsReconnecting(false);
    setZoomLevel(1);
    setPanOffset({ x: 0, y: 0 });
    setImageKey(Date.now());
    if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
    if (countdownIntervalRef.current) clearInterval(countdownIntervalRef.current);
    return () => {
      if (streamMode !== 'stream' || !preferenceReady) return;
      const headers: Record<string, string> = {};
      const token = getAuthToken();
      if (token) headers['Authorization'] = `Bearer ${token}`;
      fetch(`/api/v1/printers/${printerId}/camera/stop`, { method: 'POST', headers }).catch(() => {});
    };
  }, [streamMode, preferenceReady, preferenceIdentity, printerId]);

  // Auto-hide loading after timeout. A source that never delivers a frame
  // must not sit on a silent black viewport: surface it as a retryable
  // error instead. MSE gets longer — it retries with backoff internally
  // (see useCameraStream) and its handshake needs the printer round trip.
  // mseStatus is a dependency so the window restarts whenever MSE moves:
  // a mid-stream drop that goes back to 'connecting' must not inherit the
  // remaining time of the initial connect.
  useEffect(() => {
    if (streamLoading && !isMinimized && pageVisible) {
      const timeoutMs = streamMode === 'stream' ? (useMjpeg ? 3000 : 15000) : 20000;
      const timer = setTimeout(() => {
        setStreamLoading(false);
        setStreamError(true);
      }, timeoutMs);
      return () => clearTimeout(timer);
    }
  }, [streamMode, streamLoading, imageKey, isMinimized, pageVisible, useMjpeg, mseStatus]);

  // A mid-stream MSE drop hides the video element while the hook retries
  // with backoff — without this the viewport sits fully black with neither
  // frame nor spinner for the whole backoff window.
  useEffect(() => {
    if (streamMode === 'stream' && !useMjpeg && mseStatus === 'connecting' && !isMinimized && pageVisible) {
      setStreamLoading(true);
      setStreamError(false);
    }
  }, [streamMode, useMjpeg, mseStatus, isMinimized, pageVisible]);

  // Auto-reconnect logic
  const attemptReconnect = useCallback(() => {
    // A second error while a reconnect is already pending must not stack a
    // parallel countdown + reconnect timer: the old ones would leak past
    // unmount cleanup and double-fire the refresh.
    if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
    if (countdownIntervalRef.current) clearInterval(countdownIntervalRef.current);

    if (reconnectAttempts >= MAX_RECONNECT_ATTEMPTS) {
      setIsReconnecting(false);
      setStreamError(true);
      return;
    }

    const delay = Math.min(
      INITIAL_RECONNECT_DELAY * Math.pow(2, reconnectAttempts),
      MAX_RECONNECT_DELAY
    );

    setIsReconnecting(true);
    setReconnectCountdown(Math.ceil(delay / 1000));

    countdownIntervalRef.current = setInterval(() => {
      setReconnectCountdown((prev) => {
        if (prev <= 1) {
          if (countdownIntervalRef.current) clearInterval(countdownIntervalRef.current);
          return 0;
        }
        return prev - 1;
      });
    }, 1000);

    reconnectTimerRef.current = setTimeout(() => {
      setReconnectAttempts((prev) => prev + 1);
      setIsReconnecting(false);
      setStreamLoading(true);
      setStreamError(false);
      imgRef.current?.removeAttribute('src');
      setImageKey(Date.now());
    }, delay);
  }, [reconnectAttempts]);

  // Stall detection — MJPEG path only. /camera/status's `active` flag
  // reflects the MJPEG fan-out broadcaster (camera_fanout.py), not an
  // MSE-only viewer (which only touches go2rtc_registry) — running this
  // while MSE is still playing would see active=false and trigger a
  // needless reconnect on a perfectly healthy MSE stream.
  useEffect(() => {
    if (streamMode !== 'stream' || !useMjpeg || streamLoading || isReconnecting || isMinimized || !pageVisible) {
      if (stallCheckIntervalRef.current) {
        clearInterval(stallCheckIntervalRef.current);
        stallCheckIntervalRef.current = null;
      }
      return;
    }

    stallCheckIntervalRef.current = setInterval(async () => {
      try {
        const status = await api.getCameraStatus(printerId);
        if (status.stalled || (!status.active && !streamError)) {
          if (stallCheckIntervalRef.current) {
            clearInterval(stallCheckIntervalRef.current);
            stallCheckIntervalRef.current = null;
          }
          setStreamLoading(false);
          attemptReconnect();
        }
      } catch {
        // Ignore errors
      }
    }, STALL_CHECK_INTERVAL);

    return () => {
      if (stallCheckIntervalRef.current) {
        clearInterval(stallCheckIntervalRef.current);
        stallCheckIntervalRef.current = null;
      }
    };
  }, [streamMode, useMjpeg, streamLoading, streamError, isReconnecting, isMinimized, pageVisible, printerId, attemptReconnect]);

  // Fullscreen change listener
  useEffect(() => {
    const handleFullscreenChange = () => {
      const nowFullscreen = !!document.fullscreenElement;
      setIsFullscreen(nowFullscreen);
      // Reset zoom and pan when exiting fullscreen
      if (!nowFullscreen) {
        setZoomLevel(1);
        setPanOffset({ x: 0, y: 0 });
      }
    };
    document.addEventListener('fullscreenchange', handleFullscreenChange);
    return () => document.removeEventListener('fullscreenchange', handleFullscreenChange);
  }, []);

  const toggleFullscreen = () => {
    if (!containerRef.current) return;
    if (document.fullscreenElement) {
      document.exitFullscreen();
    } else {
      containerRef.current.requestFullscreen();
    }
  };

  const handleZoomIn = () => {
    setZoomLevel(prev => Math.min(prev + 0.5, 4));
  };

  const handleZoomOut = () => {
    setZoomLevel(prev => {
      const newZoom = Math.max(prev - 0.5, 1);
      if (newZoom === 1) setPanOffset({ x: 0, y: 0 });
      return newZoom;
    });
  };

  const handleWheel = (e: React.WheelEvent) => {
    e.preventDefault();
    if (e.deltaY < 0) {
      handleZoomIn();
    } else {
      handleZoomOut();
    }
  };

  const handleImageMouseDown = (e: React.MouseEvent) => {
    if (zoomLevel > 1) {
      e.preventDefault();
      setIsPanning(true);
      setPanStart({ x: e.clientX - panOffset.x, y: e.clientY - panOffset.y });
    }
  };

  // Calculate max pan based on container size and zoom level
  const getMaxPan = useCallback(() => {
    if (!containerRef.current || (!imgRef.current && !mseVideoRef.current)) {
      return { x: 200, y: 150 };
    }
    const container = containerRef.current.getBoundingClientRect();
    // Allow panning up to half the zoomed overflow in each direction
    const maxX = (container.width * (zoomLevel - 1)) / 2;
    const maxY = (container.height * (zoomLevel - 1)) / 2;
    return { x: Math.max(50, maxX), y: Math.max(50, maxY) };
  }, [zoomLevel, mseVideoRef]);

  const handleImageMouseMove = (e: React.MouseEvent) => {
    if (isPanning && zoomLevel > 1) {
      const newX = e.clientX - panStart.x;
      const newY = e.clientY - panStart.y;
      const maxPan = getMaxPan();
      setPanOffset({
        x: Math.max(-maxPan.x, Math.min(maxPan.x, newX)),
        y: Math.max(-maxPan.y, Math.min(maxPan.y, newY)),
      });
    }
  };

  const handleImageMouseUp = () => {
    setIsPanning(false);
  };

  // Touch event handlers for mobile
  const getTouchDistance = (touches: React.TouchList) => {
    if (touches.length < 2) return 0;
    const dx = touches[0].clientX - touches[1].clientX;
    const dy = touches[0].clientY - touches[1].clientY;
    return Math.sqrt(dx * dx + dy * dy);
  };

  const getTouchCenter = (touches: React.TouchList) => {
    if (touches.length < 2) {
      return { x: touches[0].clientX, y: touches[0].clientY };
    }
    return {
      x: (touches[0].clientX + touches[1].clientX) / 2,
      y: (touches[0].clientY + touches[1].clientY) / 2,
    };
  };

  const handleTouchStart = (e: React.TouchEvent) => {
    if (e.touches.length === 2) {
      // Pinch gesture start
      e.preventDefault();
      setLastTouchDistance(getTouchDistance(e.touches));
      setLastTouchCenter(getTouchCenter(e.touches));
    } else if (e.touches.length === 1 && zoomLevel > 1) {
      // Single touch pan start
      e.preventDefault();
      setIsPanning(true);
      setPanStart({
        x: e.touches[0].clientX - panOffset.x,
        y: e.touches[0].clientY - panOffset.y,
      });
    }
  };

  const handleTouchMove = (e: React.TouchEvent) => {
    if (e.touches.length === 2 && lastTouchDistance !== null) {
      // Pinch gesture
      e.preventDefault();
      const newDistance = getTouchDistance(e.touches);
      const scale = newDistance / lastTouchDistance;

      setZoomLevel(prev => {
        const newZoom = Math.max(1, Math.min(4, prev * scale));
        if (newZoom === 1) {
          setPanOffset({ x: 0, y: 0 });
        }
        return newZoom;
      });

      setLastTouchDistance(newDistance);

      // Also handle pan during pinch
      const newCenter = getTouchCenter(e.touches);
      if (lastTouchCenter) {
        const maxPan = getMaxPan();
        setPanOffset(prev => ({
          x: Math.max(-maxPan.x, Math.min(maxPan.x, prev.x + (newCenter.x - lastTouchCenter.x))),
          y: Math.max(-maxPan.y, Math.min(maxPan.y, prev.y + (newCenter.y - lastTouchCenter.y))),
        }));
      }
      setLastTouchCenter(newCenter);
    } else if (e.touches.length === 1 && isPanning && zoomLevel > 1) {
      // Single touch pan
      e.preventDefault();
      const newX = e.touches[0].clientX - panStart.x;
      const newY = e.touches[0].clientY - panStart.y;
      const maxPan = getMaxPan();
      setPanOffset({
        x: Math.max(-maxPan.x, Math.min(maxPan.x, newX)),
        y: Math.max(-maxPan.y, Math.min(maxPan.y, newY)),
      });
    }
  };

  const handleTouchEnd = (e: React.TouchEvent) => {
    if (e.touches.length < 2) {
      setLastTouchDistance(null);
      setLastTouchCenter(null);
    }
    if (e.touches.length === 0) {
      setIsPanning(false);
    }
  };

  const resetZoom = () => {
    setZoomLevel(1);
    setPanOffset({ x: 0, y: 0 });
  };

  const handleStreamError = () => {
    setStreamLoading(false);
    if (streamMode === 'stream' && reconnectAttempts < MAX_RECONNECT_ATTEMPTS) {
      attemptReconnect();
    } else {
      setStreamError(true);
    }
  };

  const handleStreamLoad = () => {
    setStreamLoading(false);
    setStreamError(false);
    setReconnectAttempts(0);
    setIsReconnecting(false);
    if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
    if (countdownIntervalRef.current) clearInterval(countdownIntervalRef.current);
  };

  const refresh = () => {
    setStreamLoading(true);
    setStreamError(false);
    setReconnectAttempts(0);
    setIsReconnecting(false);
    if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
    if (countdownIntervalRef.current) clearInterval(countdownIntervalRef.current);

    if (streamMode === 'stream') {
      const stopHeaders: Record<string, string> = {};
      const stopToken = getAuthToken();
      if (stopToken) stopHeaders['Authorization'] = `Bearer ${stopToken}`;
      fetch(`/api/v1/printers/${printerId}/camera/stop`, { method: 'POST', headers: stopHeaders }).catch(() => {});
    }

    imgRef.current?.removeAttribute('src');
    reconnectTimerRef.current = setTimeout(() => setImageKey(Date.now()), 100);
    if (streamMode === 'stream' && !useMjpeg) mseReconnect();
  };

  const toggleMinimized = () => {
    if (isFullscreen && document.fullscreenElement) document.exitFullscreen();
    if (reconnectTimerRef.current) clearTimeout(reconnectTimerRef.current);
    if (countdownIntervalRef.current) clearInterval(countdownIntervalRef.current);
    setIsReconnecting(false);
    setReconnectAttempts(0);
    setStreamError(false);
    setStreamLoading(isMinimized);
    setIsMinimized(!isMinimized);
  };

  // Drag handlers
  const handleMouseDown = (e: React.MouseEvent) => {
    if ((e.target as HTMLElement).closest('.no-drag')) return;
    setIsDragging(true);
    setDragOffset({
      x: e.clientX - state.x,
      y: e.clientY - state.y,
    });
  };

  const handleDragTouchStart = (e: React.TouchEvent) => {
    if ((e.target as HTMLElement).closest('.no-drag')) return;
    const touch = e.touches[0];
    setIsDragging(true);
    setDragOffset({
      x: touch.clientX - state.x,
      y: touch.clientY - state.y,
    });
  };

  // Resize handlers
  const handleResizeMouseDown = (e: React.MouseEvent) => {
    e.stopPropagation();
    setIsResizing(true);
  };

  const handleResizeTouchStart = (e: React.TouchEvent) => {
    e.stopPropagation();
    setIsResizing(true);
  };

  useEffect(() => {
    const handleMouseMove = (e: MouseEvent) => {
      if (isDragging) {
        setState((prev) => ({
          ...prev,
          ...clampPosition(e.clientX - dragOffset.x, e.clientY - dragOffset.y, prev.width, prev.height),
        }));
      } else if (isResizing && containerRef.current) {
        const rect = containerRef.current.getBoundingClientRect();
        const bounds = safeBounds();
        setState((prev) => ({
          ...prev,
          width: Math.max(200, Math.min(e.clientX - rect.left, bounds.right - prev.x - 10)),
          height: Math.max(150, Math.min(e.clientY - rect.top, bounds.bottom - prev.y - 10)),
        }));
      }
    };

    const handleTouchMove = (e: TouchEvent) => {
      if (!isDragging && !isResizing) return;
      e.preventDefault();
      const touch = e.touches[0];
      if (isDragging) {
        setState((prev) => ({
          ...prev,
          ...clampPosition(touch.clientX - dragOffset.x, touch.clientY - dragOffset.y, prev.width, prev.height),
        }));
      } else if (isResizing && containerRef.current) {
        const rect = containerRef.current.getBoundingClientRect();
        const bounds = safeBounds();
        setState((prev) => ({
          ...prev,
          width: Math.max(200, Math.min(touch.clientX - rect.left, bounds.right - prev.x - 10)),
          height: Math.max(150, Math.min(touch.clientY - rect.top, bounds.bottom - prev.y - 10)),
        }));
      }
    };

    const handleMouseUp = () => {
      setIsDragging(false);
      setIsResizing(false);
    };

    if (isDragging || isResizing) {
      document.addEventListener('mousemove', handleMouseMove);
      document.addEventListener('mouseup', handleMouseUp);
      document.addEventListener('touchmove', handleTouchMove, { passive: false });
      document.addEventListener('touchend', handleMouseUp);
      document.addEventListener('touchcancel', handleMouseUp);
      return () => {
        document.removeEventListener('mousemove', handleMouseMove);
        document.removeEventListener('mouseup', handleMouseUp);
        document.removeEventListener('touchmove', handleTouchMove);
        document.removeEventListener('touchend', handleMouseUp);
        document.removeEventListener('touchcancel', handleMouseUp);
      };
    }
  }, [isDragging, isResizing, dragOffset]);

  const streamUrl = !preferenceReady || !pageVisible ? '' : withStreamToken(streamMode === 'stream'
    ? `/api/v1/printers/${printerId}/camera/stream?fps=15&t=${imageKey}`
    : `/api/v1/printers/${printerId}/camera/snapshot?t=${imageKey}`);
  const attachImage = useStreamImgRef(streamUrl, imgRef);

  return (
    <div
      ref={containerRef}
      className={`${isFullscreen ? 'fixed inset-0 z-[100] pt-[var(--safe-top)] pr-[var(--safe-right)] pb-[var(--safe-bottom)] pl-[var(--safe-left)]' : 'fixed z-40 rounded-lg shadow-lg border border-bambu-dark-tertiary'} flex flex-col bg-bambu-dark-secondary overflow-hidden`}
      style={isFullscreen ? undefined : {
        left: state.x,
        top: state.y,
        width: isMinimized ? 200 : state.width,
        height: isMinimized ? 40 : state.height,
        cursor: isDragging ? 'grabbing' : 'default',
      }}
    >
      {/* Header */}
      <div
        className="flex items-center justify-between px-3 py-2 bg-bambu-dark border-b border-bambu-dark-tertiary cursor-grab active:cursor-grabbing"
        onMouseDown={handleMouseDown}
        onTouchStart={handleDragTouchStart}
      >
        <div className="flex items-center gap-2 text-sm text-white truncate">
          <GripVertical className="w-4 h-4 text-bambu-gray flex-shrink-0" />
          <span className="truncate">{printer?.name || printerName}</span>
        </div>
        {/* Minimized (200×40) the header only offers expand + close: with
            overflow-hidden, the full 9-button strip would cut off the close
            button and make the viewer impossible to close or restore. */}
        <div className="flex items-center gap-1 no-drag">
          {!isMinimized && (
            <>
          <button
            onClick={() => chamberLightMutation.mutate(!status?.chamber_light)}
            disabled={!status?.connected || chamberLightMutation.isPending || !hasPermission('printers:control')}
            className={`p-1 rounded disabled:opacity-50 ${status?.chamber_light ? 'bg-yellow-500/20 hover:bg-yellow-500/30' : 'hover:bg-bambu-dark-tertiary'}`}
            title={!hasPermission('printers:control') ? t('printers.permission.noControl') : t('camera.chamberLight')}
          >
            <ChamberLight on={status?.chamber_light ?? false} className="w-3.5 h-3.5" />
          </button>
          <button
            onClick={() => setShowSkipObjectsModal(true)}
            disabled={!isPrintingWithObjects || !hasPermission('printers:control')}
            className={`p-1 rounded disabled:opacity-50 ${isPrintingWithObjects && hasPermission('printers:control') ? 'hover:bg-bambu-dark-tertiary' : ''}`}
            title={
              !hasPermission('printers:control')
                ? t('printers.permission.noControl')
                : !isPrintingWithObjects
                  ? t('printers.skipObjects.onlyWhilePrinting')
                  : t('printers.skipObjects.tooltip')
            }
          >
            <SkipObjectsIcon className="w-3.5 h-3.5 text-bambu-gray" />
          </button>
          <button
            onClick={refresh}
            disabled={streamLoading || isReconnecting}
            className="p-1 hover:bg-bambu-dark-tertiary rounded disabled:opacity-50"
            title={streamMode === 'stream' ? t('camera.restartStream') : t('camera.refreshSnapshot')}
          >
            <RefreshCw className={`w-3.5 h-3.5 text-bambu-gray ${streamLoading ? 'animate-spin' : ''}`} />
          </button>
          <button
            onClick={() => setShowDiagnoseModal(true)}
            className="p-1 hover:bg-bambu-dark-tertiary rounded"
            title={t('camera.diagnose.button')}
          >
            <Stethoscope className="w-3.5 h-3.5 text-bambu-gray" />
          </button>
          <button
            onClick={toggleFullscreen}
            className="p-1 hover:bg-bambu-dark-tertiary rounded"
            title={isFullscreen ? t('camera.exitFullscreen') : t('camera.fullscreen')}
          >
            {isFullscreen ? (
              <Minimize className="w-3.5 h-3.5 text-bambu-gray" />
            ) : (
              <Fullscreen className="w-3.5 h-3.5 text-bambu-gray" />
            )}
          </button>
          {!isIosHomeScreenApp() && (
            <button type="button" title={t('printers.openCameraWindow')} aria-label={t('printers.openCameraWindow')}
              className="rounded p-1 hover:bg-bambu-dark-tertiary"
              onClick={() => { if (openCameraWindow(printerId, streamMode)) onClose(); }}>
              <ExternalLink className="h-3.5 w-3.5 text-bambu-gray" />
            </button>
          )}
            </>
          )}
          <button
            onClick={toggleMinimized}
            className="p-1 hover:bg-bambu-dark-tertiary rounded"
            title={isMinimized ? t('common.expand') : t('orders.runtimeDomain.cameraControls.minimize')}
          >
            {isMinimized ? (
              <Maximize2 className="w-3.5 h-3.5 text-bambu-gray" />
            ) : (
              <Minimize2 className="w-3.5 h-3.5 text-bambu-gray" />
            )}
          </button>
          <button
            onClick={onClose}
            className="p-1 hover:bg-red-500/20 rounded"
            title={t('common.close')}
          >
            <X className="w-3.5 h-3.5 text-bambu-gray hover:text-red-600 dark:hover:text-red-400" />
          </button>
        </div>
      </div>

      {/* Video area */}
      {!isMinimized && (
        <div
          ref={viewportRef}
          className="relative w-full flex-1 min-h-0 bg-black flex items-center justify-center overflow-hidden"
          onWheel={handleWheel}
          onMouseMove={handleImageMouseMove}
          onMouseUp={handleImageMouseUp}
          onMouseLeave={handleImageMouseUp}
          onTouchStart={handleTouchStart}
          onTouchMove={handleTouchMove}
          onTouchEnd={handleTouchEnd}
          style={{ touchAction: 'none' }}
        >
          <CameraViewPreferenceSelect
            preference={preference}
            disabled={printerPending || !preferenceReady || !hasPermission('camera:view')}
            onPreferenceChange={setPreference}
            className="absolute top-2 right-2 z-20 w-36 max-w-full min-w-0 no-drag"
            controlClassName="h-8 px-2 text-xs"
          />
          {streamLoading && !isReconnecting && (
            <div className="absolute inset-0 flex items-center justify-center bg-black/50 z-10">
              <RefreshCw className="w-6 h-6 text-bambu-gray animate-spin" />
            </div>
          )}
          {isReconnecting && (
            <div className="absolute inset-0 flex items-center justify-center bg-black/80 z-10">
              <div className="text-center p-2">
                <WifiOff className="w-6 h-6 text-orange-400 mx-auto mb-2" />
                <p className="text-xs text-bambu-gray">
                  {t('orders.runtimeDomain.cameraControls.reconnecting', { count: reconnectCountdown })}
                </p>
              </div>
            </div>
          )}
          {streamError && !isReconnecting && (
            <div className="absolute inset-0 flex items-center justify-center bg-black z-10">
              <div className="text-center p-2">
                <AlertTriangle className="w-6 h-6 text-orange-400 mx-auto mb-2" />
                <p className="text-xs text-bambu-gray mb-2">{t('camera.unavailable')}</p>
                <div className="flex gap-2 justify-center">
                  <button
                    onClick={refresh}
                    className="px-2 py-1 text-xs bg-bambu-green text-white rounded hover:bg-bambu-green/80"
                  >
                    {t('camera.retry')}
                  </button>
                  <button
                    onClick={() => setShowDiagnoseModal(true)}
                    className="px-2 py-1 text-xs bg-bambu-dark border border-bambu-dark-tertiary text-bambu-gray hover:text-white rounded transition-colors"
                  >
                    {t('camera.diagnose.button')}
                  </button>
                </div>
              </div>
            </div>
          )}
          {streamMode === 'stream' && !useMjpeg && (
            <video
              ref={mseVideoRef}
              className="max-w-full max-h-full object-contain select-none"
              style={{
                transform: `scale(${zoomLevel}) translate(${panOffset.x / zoomLevel}px, ${panOffset.y / zoomLevel}px) rotate(${printer?.camera_rotation || 0}deg)`,
                ...frameLimits,
                cursor: zoomLevel > 1 ? (isPanning ? 'grabbing' : 'grab') : 'default',
                display: mseStatus === 'playing' ? undefined : 'none',
              }}
              muted
              playsInline
              autoPlay
              onMouseDown={handleImageMouseDown}
            />
          )}
          {(streamMode === 'snapshot' || useMjpeg) && (
          <img
            ref={attachImage}
            key={imageKey}
            alt={t('camera.cameraStream')}
            className="max-w-full max-h-full object-contain select-none"
            style={{
              transform: `scale(${zoomLevel}) translate(${panOffset.x / zoomLevel}px, ${panOffset.y / zoomLevel}px) rotate(${printer?.camera_rotation || 0}deg)`,
              ...frameLimits,
              cursor: zoomLevel > 1 ? (isPanning ? 'grabbing' : 'grab') : 'default',
            }}
            onError={(event) => {
              if (event.currentTarget.getAttribute('src')) handleStreamError();
            }}
            onLoad={handleStreamLoad}
            onMouseDown={handleImageMouseDown}
            draggable={false}
          />
          )}

          {/* Zoom controls */}
          <div className="absolute bottom-2 left-2 flex items-center gap-1 bg-black/60 rounded px-1.5 py-1 no-drag">
            <button
              onClick={handleZoomOut}
              disabled={zoomLevel <= 1}
              className="p-1 hover:bg-white/10 rounded disabled:opacity-30"
              title={t('camera.zoomOut')}
            >
              <ZoomOut className="w-3.5 h-3.5 text-white" />
            </button>
            <button
              onClick={resetZoom}
              className="px-1.5 py-0.5 text-xs text-white hover:bg-white/10 rounded min-w-[32px]"
              title={t('camera.resetZoom')}
            >
              {Math.round(zoomLevel * 100)}%
            </button>
            <button
              onClick={handleZoomIn}
              disabled={zoomLevel >= 4}
              className="p-1 hover:bg-white/10 rounded disabled:opacity-30"
              title={t('camera.zoomIn')}
            >
              <ZoomIn className="w-3.5 h-3.5 text-white" />
            </button>
          </div>

          {/* Resize handle - hide in fullscreen */}
          {!isFullscreen && (
            <div
              className="absolute bottom-0 right-0 w-6 h-6 cursor-se-resize no-drag hover:bg-white/10 rounded-tl transition-colors"
              onMouseDown={handleResizeMouseDown}
              onTouchStart={handleResizeTouchStart}
              title={t('orders.runtimeDomain.cameraControls.resize')}
            >
              <svg
                className="w-6 h-6 text-bambu-gray/70 hover:text-bambu-gray"
                viewBox="0 0 24 24"
                fill="currentColor"
              >
                <path d="M22 22H20V20H22V22ZM22 18H20V16H22V18ZM18 22H16V20H18V22ZM22 14H20V12H22V14ZM18 18H16V16H18V18ZM14 22H12V20H14V22ZM22 10H20V8H22V10ZM18 14H16V12H18V14ZM14 18H12V16H14V18ZM10 22H8V20H10V22Z" />
              </svg>
            </div>
          )}
        </div>
      )}
      {/* Skip Objects Modal */}
      <SkipObjectsModal
        printerId={printerId}
        isOpen={showSkipObjectsModal}
        onClose={() => setShowSkipObjectsModal(false)}
      />
      {/* Camera diagnostic modal — opens from the error-state Diagnose button (#1395 follow-up) */}
      {showDiagnoseModal && (
        <CameraDiagnoseModal
          printerId={printerId}
          printerName={printer?.name || null}
          activePlayer={useMjpeg ? 'mjpeg' : mseStatus === 'playing' ? 'mse' : 'connecting'}
          onClose={() => setShowDiagnoseModal(false)}
        />
      )}
    </div>
  );
}

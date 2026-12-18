import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

const RENEWAL_MS = 60_000;
const MAX_ATTEMPTS = 3;
const LAST_FRAME_LIMIT_MS = 5_000;

/** Renew MJPEG feeds that can stop delivering frames without an image event. */
export function useCameraFeedRecovery(enabled: boolean, identity: string) {
  const [imageKey, setImageKey] = useState(0);
  const [waiting, setWaiting] = useState(false);
  const [failed, setFailed] = useState(false);
  const attempts = useRef(0);
  const retrying = useRef(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const imageRef = useRef<HTMLImageElement>(null);
  const lastFrameRef = useRef<HTMLCanvasElement>(null);
  const frameTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const clearFrame = useCallback(() => {
    if (frameTimer.current !== null) clearTimeout(frameTimer.current);
    frameTimer.current = null;
    const canvas = lastFrameRef.current;
    if (canvas) {
      canvas.hidden = true;
      canvas.width = 0;
      canvas.height = 0;
    }
  }, []);

  const copyFrame = useCallback(() => {
    clearFrame();
    const image = imageRef.current;
    const canvas = lastFrameRef.current;
    if (!canvas || !image?.naturalWidth || !image.naturalHeight) return;
    try {
      const context = canvas.getContext('2d');
      if (!context) return;
      canvas.width = image.naturalWidth;
      canvas.height = image.naturalHeight;
      context.drawImage(image, 0, 0);
      canvas.hidden = false;
      frameTimer.current = setTimeout(clearFrame, LAST_FRAME_LIMIT_MS);
    } catch {
      clearFrame();
    }
  }, [clearFrame]);

  // A feed or permission change must discard the previous frame before paint.
  useLayoutEffect(() => clearFrame, [identity, enabled, clearFrame]);

  const clear = useCallback(() => {
    if (timer.current !== null) clearTimeout(timer.current);
    timer.current = null;
    retrying.current = false;
  }, []);
  const scheduleRenewal = useCallback(() => {
    clear();
    if (!enabled) return;
    const renew = () => {
      if (document.hidden) {
        timer.current = setTimeout(renew, RENEWAL_MS);
        return;
      }
      timer.current = null;
      if (attempts.current < MAX_ATTEMPTS) {
        copyFrame();
        attempts.current += 1;
        setImageKey(key => key + 1);
        timer.current = setTimeout(renew, RENEWAL_MS);
      } else {
        setFailed(true);
      }
    };
    timer.current = setTimeout(renew, RENEWAL_MS);
  }, [clear, copyFrame, enabled]);
  useEffect(() => {
    attempts.current = 0;
    setWaiting(false);
    setFailed(false);
    scheduleRenewal();
    return clear;
  }, [identity, scheduleRenewal, clear]);
  return {
    imageRef,
    lastFrameRef,
    imageKey,
    waiting,
    failed,
    onError: () => {
      clearFrame();
      if (!enabled || retrying.current || failed) return;
      clear();
      if (attempts.current >= MAX_ATTEMPTS) {
        setFailed(true);
        return;
      }
      retrying.current = true;
      setWaiting(true);
      const delay = 3000 * 2 ** attempts.current;
      const reopen = () => {
        if (document.hidden) {
          timer.current = setTimeout(reopen, delay);
          return;
        }
        attempts.current += 1;
        setImageKey(key => key + 1);
        setWaiting(false);
        scheduleRenewal();
      };
      timer.current = setTimeout(reopen, delay);
    },
    onLoad: () => {
      clearFrame();
      attempts.current = 0;
      scheduleRenewal();
    },
  };
}

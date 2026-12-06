import { useCallback, useEffect, useRef, useState } from 'react';

const DISPLAY_DURATION = 3500;
const ANNOUNCEMENT_SETTLE_DELAY = 800;

export function useActionFeedback() {
  const [message, setMessage] = useState('');
  const [announcement, setAnnouncement] = useState('');
  const hideTimer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const announceTimer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const pending = useRef<string[]>([]);
  const mounted = useRef(false);

  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      clearTimeout(hideTimer.current);
      clearTimeout(announceTimer.current);
      announceTimer.current = undefined;
      pending.current = [];
    };
  }, []);

  const report = useCallback((text: string) => {
    if (!mounted.current) return;
    clearTimeout(hideTimer.current);
    setMessage(text);
    hideTimer.current = setTimeout(() => setMessage(''), DISPLAY_DURATION);

    pending.current.push(text);
    clearTimeout(announceTimer.current);
    setAnnouncement('');
    // Let dialog closure and focus restoration settle, then publish the whole
    // batch in one live-region update so repeated messages are read in order.
    announceTimer.current = setTimeout(() => {
      setAnnouncement(pending.current.join('. '));
      pending.current = [];
      announceTimer.current = undefined;
    }, ANNOUNCEMENT_SETTLE_DELAY);
  }, []);

  return { message, announcement, report };
}

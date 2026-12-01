import { useCallback, useEffect, useRef, useState } from 'react';

const DISPLAY_DURATION = 3500;
const ANNOUNCEMENT_INTERVAL = 2000;

export function useActionFeedback() {
  const [message, setMessage] = useState('');
  const [announcement, setAnnouncement] = useState<{ id: number; text: string }>();
  const hideTimer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const announceTimer = useRef<ReturnType<typeof setTimeout>>(undefined);
  const pending = useRef<string[]>([]);
  const nextId = useRef(0);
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
    if (announceTimer.current !== undefined) return;

    const announceNext = () => {
      const queued = pending.current.shift();
      if (queued === undefined) {
        announceTimer.current = undefined;
        return;
      }
      setAnnouncement({ id: nextId.current++, text: queued });
      // Browser accessibility APIs do not report the end of screen reader speech.
      announceTimer.current = setTimeout(announceNext, ANNOUNCEMENT_INTERVAL);
    };
    announceNext();
  }, []);

  return { message, announcement, report };
}

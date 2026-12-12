import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Thermometer } from 'lucide-react';
import type { QueuePreheatStatus } from '../api/client';
import { formatDuration } from '../utils/date';

export function QueuePreheatBadge({ phase, className = '' }: {
  phase: QueuePreheatStatus;
  className?: string;
}) {
  const { t } = useTranslation();
  const [now, setNow] = useState(Date.now);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);

  const deadline = Date.parse(phase.ends_at);
  const remaining = Math.max(0, Math.ceil((deadline - now) / 1000));
  return (
    <span className={`inline-flex flex-wrap items-center gap-x-1.5 gap-y-0.5 rounded px-2 py-1 text-[11px] font-medium text-status-warning bg-bambu-dark-secondary ${className}`}>
      <Thermometer className="h-3 w-3 shrink-0" aria-hidden="true" />
      {t(phase.stage === 'soak' ? 'queue.preheatProgress.heatSoak' : 'queue.preheatProgress.preheating')}
      <span>{t('printers.temperatures.bed')} {phase.bed_target} °C</span>
      {phase.chamber_target > 0 && <span>{t('printers.temperatures.chamber')} {phase.chamber_target} °C</span>}
      {Number.isFinite(remaining) && <span>{t('printers.timeRemaining', { time: formatDuration(remaining) })}</span>}
      {phase.timed_out && <span>{t('queue.preheatProgress.timedOut')}</span>}
    </span>
  );
}

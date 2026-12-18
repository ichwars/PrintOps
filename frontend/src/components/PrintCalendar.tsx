import { useTranslation } from 'react-i18next';
import { useMemo, useRef, useState, useEffect } from 'react';

import { localDateKey } from '../utils/date';

interface PrintCalendarProps {
  printDates: string[]; // Array of ISO date strings
  dateFrom?: string; // Local YYYY-MM-DD
  dateTo?: string;
  months?: number; // Rolling window when no start date is selected
}

export function PrintCalendar({ printDates, dateFrom, dateTo, months = 3 }: PrintCalendarProps) {
  const { t: translateInterface } = useTranslation();
  const containerRef = useRef<HTMLDivElement>(null);
  const [containerWidth, setContainerWidth] = useState(0);

  // Measure container width
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const observer = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width || 0;
      setContainerWidth(width);
    });

    observer.observe(container);
    return () => observer.disconnect();
  }, []);

  const { weeks, monthLabels, printCounts, maxCount } = useMemo(() => {
    // Use local noon so stepping by days also works where DST skips midnight.
    const endDate = dateTo ? new Date(dateTo + 'T12:00:00') : new Date();
    endDate.setHours(12, 0, 0, 0);
    const startDate = dateFrom ? new Date(dateFrom + 'T12:00:00') : new Date(endDate);
    if (!dateFrom) startDate.setMonth(startDate.getMonth() - months);
    const firstDay = localDateKey(startDate);
    const lastDay = localDateKey(endDate);
    // Count prints per day. Bucket by local-tz YYYY-MM-DD so an evening
    // print in a negative-UTC-offset region (e.g. CDT) doesn't get
    // attributed to "tomorrow's" UTC cell while its label renders as
    // today (#1446).
    const counts: Record<string, number> = {};
    let maxCount = 1;
    for (const date of printDates) {
      const day = localDateKey(date);
      if (day >= firstDay && day <= lastDay) {
        counts[day] = (counts[day] || 0) + 1;
        maxCount = Math.max(maxCount, counts[day]);
      }
    }

    const weeks: Date[][] = [];
    const monthLabels: { month: string; weekIndex: number }[] = [];
    let currentWeek: Date[] = [];
    let lastMonth = -1;

    const current = new Date(startDate);
    let weekIndex = 0;

    while (current <= endDate) {
      if (current.getDay() === 0 && currentWeek.length > 0) {
        weeks.push(currentWeek);
        currentWeek = [];
        weekIndex++;
      }

      // Track month labels
      if (current.getMonth() !== lastMonth) {
        monthLabels.push({
          month: current.toLocaleDateString('en-US', { month: 'short' }),
          weekIndex,
        });
        lastMonth = current.getMonth();
      }

      currentWeek.push(new Date(current));
      current.setDate(current.getDate() + 1);
    }

    if (currentWeek.length > 0) {
      weeks.push(currentWeek);
    }

    return { weeks, monthLabels, printCounts: counts, maxCount };
  }, [printDates, dateFrom, dateTo, months]);

  const getColor = (count: number) => {
    if (count === 0) return 'bg-bambu-dark';
    const intensity = count / maxCount;
    if (intensity <= 0.25) return 'bg-bambu-green/30';
    if (intensity <= 0.5) return 'bg-bambu-green/50';
    if (intensity <= 0.75) return 'bg-bambu-green/75';
    return 'bg-bambu-green';
  };

  const dayLabels = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

  // Calculate cell size based on container width
  const numWeeks = weeks.length;
  const dayLabelWidth = 32; // Space for day labels (Mon, Wed, Fri)
  const gap = 2; // Gap between cells
  const availableWidth = containerWidth - dayLabelWidth - 16; // 16px padding
  const calculatedCellSize = numWeeks > 0 ? Math.floor((availableWidth - (numWeeks - 1) * gap) / numWeeks) : 12;

  // Clamp cell size between 8 and 20 pixels
  const cellSize = Math.max(8, Math.min(20, calculatedCellSize));
  const fontSize = cellSize <= 10 ? 10 : 12;
  const scrollable = containerWidth > 0 && dayLabelWidth + 4 + numWeeks * (cellSize + gap) > containerWidth;
  const visibleMonthLabels = monthLabels.filter(({ weekIndex }, index) => {
    const next = monthLabels[index + 1];
    return !next || (next.weekIndex - weekIndex) * (cellSize + gap) >= 24;
  });

  return (
    <div
      ref={containerRef}
      className="w-full min-w-0 overflow-x-auto"
      tabIndex={scrollable ? 0 : undefined}
      role={scrollable ? 'region' : undefined}
      aria-label={scrollable ? translateInterface('stats.printActivity') : undefined}
    >
      {containerWidth > 0 && (
        <div className="w-max mx-auto">
          <div className="grid mb-1" style={{ marginLeft: dayLabelWidth + 6, gridAutoColumns: cellSize, columnGap: gap }}>
            {visibleMonthLabels.map(({ month, weekIndex }) => (
              <div key={weekIndex} className="text-bambu-gray" style={{ fontSize, gridColumn: weekIndex + 1 }}>
                {month}
              </div>
            ))}
          </div>

          <div className="flex" style={{ gap }}>
            {/* Day labels */}
            <div className="flex flex-col" style={{ gap, marginRight: 4, width: dayLabelWidth }}>
              {dayLabels.map((day, i) => (
                <div
                  key={day}
                  className="text-bambu-gray flex items-center"
                  style={{
                    width: dayLabelWidth,
                    height: cellSize,
                    fontSize,
                    visibility: i % 2 === 1 ? 'visible' : 'hidden',
                  }}
                >
                  {day}
                </div>
              ))}
            </div>

            {/* Calendar grid */}
            {weeks.map((week, weekIdx) => (
              <div key={weekIdx} className="flex flex-col" style={{ gap }}>
                {[0, 1, 2, 3, 4, 5, 6].map((dayOfWeek) => {
                  const day = week.find((d) => d.getDay() === dayOfWeek);
                  if (!day) {
                    return (
                      <div
                        key={dayOfWeek}
                        style={{ width: cellSize, height: cellSize }}
                      />
                    );
                  }

                  // Keep lookup + "today" comparison on the same local-tz
                  // axis as the buckets — toISOString() would shift these
                  // cells to UTC and break the join (#1446).
                  const dateStr = localDateKey(day);
                  const count = printCounts[dateStr] || 0;
                  const isToday = dateStr === localDateKey(new Date());

                  return (
                    <div
                      key={dayOfWeek}
                      className={`rounded-sm ${getColor(count)} ${isToday ? 'ring-1 ring-white' : ''}`}
                      style={{ width: cellSize, height: cellSize }}
                      title={`${day.toLocaleDateString()}: ${count} print${count !== 1 ? 's' : ''}`}
                    />
                  );
                })}
              </div>
            ))}
          </div>

          {/* Legend */}
          <div className="flex items-center gap-2 mt-3 text-bambu-gray" style={{ fontSize }}>
            <span>{translateInterface("orders.runtimeInterface.less")}</span>
            <div className="flex" style={{ gap }}>
              <div className="rounded-sm bg-bambu-dark" style={{ width: cellSize, height: cellSize }} />
              <div className="rounded-sm bg-bambu-green/30" style={{ width: cellSize, height: cellSize }} />
              <div className="rounded-sm bg-bambu-green/50" style={{ width: cellSize, height: cellSize }} />
              <div className="rounded-sm bg-bambu-green/75" style={{ width: cellSize, height: cellSize }} />
              <div className="rounded-sm bg-bambu-green" style={{ width: cellSize, height: cellSize }} />
            </div>
            <span>{translateInterface("orders.runtimeInterface.more2")}</span>
          </div>
        </div>
      )}
    </div>
  );
}

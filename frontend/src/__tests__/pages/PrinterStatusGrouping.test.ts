import { describe, expect, it } from 'vitest';
import type { PreviewPrinter } from '../../api/client/printer-previews';
import { previewStatusGroup } from '../../pages/printers/printer-status';

type Activity = NonNullable<PreviewPrinter['status']['observation']>['activity'];

function previewPrinter(
  freshness: PreviewPrinter['status']['freshness'],
  activity?: Activity,
): PreviewPrinter {
  return {
    id: 51,
    name: 'Werkstatt Klipper',
    provider: 'moonraker',
    status: {
      freshness,
      observed_at: freshness === 'connecting' ? null : '2026-12-13T06:00:00Z',
      error: null,
      observation: activity ? {
        activity,
        api_version: '1.5.0',
        provider_version: 'v0.9.3',
        filename: 'test.gcode',
        progress: 60,
        nozzle_temperature: 201,
        bed_temperature: null,
        history_available: true,
      } : null,
    },
  };
}

describe('previewStatusGroup', () => {
  it('groups a stale printer by the job its card still shows', () => {
    // Regression: a stale observation used to be grouped as idle, so the
    // summary bar and the status sort claimed "available" while the card
    // displayed the running job next to "Status is stale".
    expect(previewStatusGroup(previewPrinter('stale', 'printing'))).toBe('printing');
    expect(previewStatusGroup(previewPrinter('stale', 'paused'))).toBe('paused');
    expect(previewStatusGroup(previewPrinter('stale', 'error'))).toBe('error');
    expect(previewStatusGroup(previewPrinter('stale', 'complete'))).toBe('finished');
    expect(previewStatusGroup(previewPrinter('stale', 'cancelled'))).toBe('finished');
  });

  it('falls back to idle for a stale printer without an observation', () => {
    expect(previewStatusGroup(previewPrinter('stale'))).toBe('idle');
    expect(previewStatusGroup(previewPrinter('stale', 'idle'))).toBe('idle');
  });

  it('keeps printers without a usable observation offline', () => {
    expect(previewStatusGroup(previewPrinter('connecting'))).toBe('offline');
    expect(previewStatusGroup(previewPrinter('offline'))).toBe('offline');
    // An offline printer keeps its last observation in the payload; the
    // freshness still wins because the job is no longer observable.
    expect(previewStatusGroup(previewPrinter('offline', 'printing'))).toBe('offline');
  });

  it('groups a fresh observation by its activity', () => {
    expect(previewStatusGroup(previewPrinter('fresh', 'printing'))).toBe('printing');
    expect(previewStatusGroup(previewPrinter('fresh', 'not_ready'))).toBe('idle');
  });
});

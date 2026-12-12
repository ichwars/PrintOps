/**
 * Frontend tests for the AddNotificationModal — focused on the per-event
 * ntfy Priority section (#990).
 *
 * Coverage:
 * - Priority section renders only for ntfy provider type.
 * - Section lists ONLY events the user has enabled, not the whole catalogue.
 * - Save round-trips event_priorities into config.
 * - Editing an existing ntfy provider pre-fills priorities from config.
 * - Switching off a toggle drops the matching row from the priority section.
 * - For non-ntfy providers, event_priorities never appears in the saved config.
 */

import { describe, it, expect, afterEach, vi } from 'vitest';
import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { render } from '../utils';
import { server } from '../mocks/server';
import { AddNotificationModal } from '../../components/AddNotificationModal';
import type { NotificationProvider } from '../../api/client';
import * as authContext from '../../contexts/AuthContext';
import { SECRET_PLACEHOLDER } from '../../utils/secrets';

afterEach(() => {
  server.resetHandlers();
  vi.restoreAllMocks();
});

function buildProvider(overrides: Partial<NotificationProvider> = {}): NotificationProvider {
  return {
    id: 1,
    name: 'My ntfy',
    provider_type: 'ntfy',
    enabled: true,
    config: { server: 'https://ntfy.sh', topic: 'printops' },
    on_print_start: false,
    on_print_complete: true,
    on_print_failed: true,
    on_print_stopped: true,
    on_print_progress: false,
    on_print_missing_spool_assignment: false,
    on_printer_offline: false,
    on_printer_error: false,
    on_ai_failure_detection: false,
    on_filament_low: false,
    on_maintenance_due: false,
    on_ams_humidity_high: false,
    on_ams_temperature_high: false,
    on_ams_ht_humidity_high: false,
    on_ams_ht_temperature_high: false,
    on_plate_not_empty: true,
    on_bed_cooled: false,
    on_first_layer_complete: false,
    on_queue_job_added: false,
    on_queue_job_assigned: false,
    on_queue_job_started: false,
    on_queue_job_waiting: true,
    on_queue_job_skipped: true,
    on_queue_job_failed: true,
    on_queue_completed: false,
    on_stock_reorder_alert: false,
    on_stock_break_alert: false,
    quiet_hours_enabled: false,
    quiet_hours_start: null,
    quiet_hours_end: null,
    daily_digest_enabled: false,
    daily_digest_time: null,
    printer_id: null,
    last_success: null,
    last_error: null,
    last_error_at: null,
    created_at: '2026-04-25T00:00:00Z',
    updated_at: '2026-04-25T00:00:00Z',
    ...overrides,
  };
}

it('opts in to scheduled pause warnings per provider', async () => {
  let captured: unknown;
  server.use(
    http.patch('*/api/v1/notifications/1', async ({ request }) => {
      captured = await request.json();
      return HttpResponse.json({ id: 1 });
    }),
  );
  const user = userEvent.setup();
  render(<AddNotificationModal provider={buildProvider()} onClose={() => undefined} />);
  const option = await screen.findByRole('switch', { name: 'Upcoming slicer pause' });
  expect(option).not.toBeChecked();
  await user.click(option);
  await user.click(screen.getByRole('button', { name: /^save$/i }));
  await waitFor(() => expect(captured).toMatchObject({ on_print_pause_upcoming: true }));
});

it('opts in to AMS drying completion per provider', async () => {
  let captured: unknown;
  server.use(
    http.patch('*/api/v1/notifications/1', async ({ request }) => {
      captured = await request.json();
      return HttpResponse.json({ id: 1 });
    }),
  );
  const user = userEvent.setup();
  render(<AddNotificationModal provider={buildProvider()} onClose={() => undefined} />);
  const option = await screen.findByRole('switch', { name: 'AMS drying complete' });
  expect(option).not.toBeChecked();
  await user.click(option);
  await user.click(screen.getByRole('button', { name: /^save$/i }));
  await waitFor(() => expect(captured).toMatchObject({ on_ams_drying_complete: true }));
});

it('saves a custom Pushover sound with built-in choices available', async () => {
  let captured: unknown;
  server.use(
    http.patch('*/api/v1/notifications/1', async ({ request }) => {
      captured = await request.json();
      return HttpResponse.json({ id: 1 });
    }),
  );
  const user = userEvent.setup();
  render(
    <AddNotificationModal
      provider={buildProvider({ provider_type: 'pushover', config: { user_key: 'fixture', app_token: 'fixture' } })}
      onClose={() => undefined}
    />,
  );
  const sound = await screen.findByRole('combobox', { name: /notification sound/i });
  const suggestions = document.getElementById(sound.getAttribute('list') ?? '');
  expect(suggestions?.querySelector('option[value="siren"]')).toBeInTheDocument();
  await user.type(sound, 'workshop bell');
  await user.click(screen.getByRole('button', { name: /^save$/i }));
  await waitFor(() => expect(captured).toMatchObject({ config: { sound: 'workshop bell' } }));
});

it('preserves photo attachments for other events when progress images are deselected', async () => {
  let captured: unknown;
  server.use(
    http.patch('*/api/v1/notifications/1', async ({ request }) => {
      captured = await request.json();
      return HttpResponse.json({ id: 1 });
    }),
  );
  const user = userEvent.setup();
  render(<AddNotificationModal provider={buildProvider()} onClose={() => undefined} />);
  const photos = await screen.findByRole('group', { name: 'Attach the photo to' });
  const progress = within(photos).getByRole('checkbox', { name: 'Progress' });
  const complete = within(photos).getByRole('checkbox', { name: 'Print Complete' });
  expect(progress).toBeChecked();
  await user.click(progress);
  expect(progress).not.toBeChecked();
  expect(complete).toBeChecked();
  await user.click(screen.getByRole('button', { name: /^save$/i }));
  await waitFor(() => expect(captured).toMatchObject({
    attach_photo: true,
    photo_skip_events: ['print_progress'],
  }));
});

describe('AddNotificationModal — ntfy Priority (#990)', () => {
  it('renders the ntfy Priority section listing only enabled events', async () => {
    render(<AddNotificationModal provider={buildProvider()} onClose={() => undefined} />);

    // Section header present, then scope every label query to it — the same
    // labels also appear in the toggle grid above.
    const sectionHeader = await screen.findByText(/ntfy priority/i);
    const sectionRoot = sectionHeader.closest('div')!;

    // Defaults from buildProvider(): complete + failed + stopped enabled;
    // start + progress + offline disabled. The priority list mirrors that.
    expect(within(sectionRoot).getByText('Complete')).toBeInTheDocument();
    expect(within(sectionRoot).getByText('Failed')).toBeInTheDocument();
    expect(within(sectionRoot).getByText('Stopped')).toBeInTheDocument();

    // Disabled events must not appear in the priority block.
    expect(within(sectionRoot).queryByText('Start')).not.toBeInTheDocument();
    expect(within(sectionRoot).queryByText('Progress')).not.toBeInTheDocument();
    expect(within(sectionRoot).queryByText('Offline')).not.toBeInTheDocument();
  });

  it('does not render the Priority section for non-ntfy providers', async () => {
    render(
      <AddNotificationModal
        provider={buildProvider({ provider_type: 'telegram', config: { bot_token: 'x', chat_id: 'y' } })}
        onClose={() => undefined}
      />,
    );

    // Wait for the modal to settle.
    await screen.findByDisplayValue('My ntfy');

    expect(screen.queryByText(/ntfy priority/i)).not.toBeInTheDocument();
  });

  it('persists event_priorities into config on save', async () => {
    let captured: unknown = null;
    server.use(
      http.patch('*/api/v1/notifications/1', async ({ request }) => {
        captured = await request.json();
        return HttpResponse.json({ id: 1 });
      }),
    );

    const onClose = vi.fn();
    const user = userEvent.setup();
    render(<AddNotificationModal provider={buildProvider()} onClose={onClose} />);

    // Pick "Urgent" (5) for the on_print_failed row.
    const sectionHeader = await screen.findByText(/ntfy priority/i);
    const sectionRoot = sectionHeader.closest('div')!;
    const failedRow = within(sectionRoot).getByText('Failed').closest('div')!;
    const select = within(failedRow).getByRole('combobox');
    await user.click(select);
    await user.click(screen.getByRole('option', { name: /urgent/i }));

    await user.click(screen.getByRole('button', { name: /^save$/i }));

    await waitFor(() => expect(onClose).toHaveBeenCalled());
    expect(captured).not.toBeNull();
    const payload = captured as { config: Record<string, unknown> };
    expect(payload.config).toMatchObject({
      server: 'https://ntfy.sh',
      topic: 'printops',
      event_priorities: { on_print_failed: 5 },
    });
  });

  it('pre-fills priorities from existing provider.config.event_priorities', async () => {
    const provider = buildProvider({
      config: {
        server: 'https://ntfy.sh',
        topic: 'printops',
        event_priorities: { on_print_failed: 5, on_print_complete: 2 },
      },
    });

    render(<AddNotificationModal provider={provider} onClose={() => undefined} />);

    const sectionHeader = await screen.findByText(/ntfy priority/i);
    const sectionRoot = sectionHeader.closest('div')!;

    const failedRow = within(sectionRoot).getByText('Failed').closest('div')!;
    expect(within(failedRow).getByRole('combobox')).toHaveTextContent('Urgent');

    const completeRow = within(sectionRoot).getByText('Complete').closest('div')!;
    expect(within(completeRow).getByRole('combobox')).toHaveTextContent('Low');

    // Stopped is enabled but has no override → defaults to 3.
    const stoppedRow = within(sectionRoot).getByText('Stopped').closest('div')!;
    expect(within(stoppedRow).getByRole('combobox')).toHaveTextContent('Default');
  });

  it('drops events from the priority section when their toggle is disabled', async () => {
    const user = userEvent.setup();
    render(<AddNotificationModal provider={buildProvider()} onClose={() => undefined} />);

    const sectionHeader = await screen.findByText(/ntfy priority/i);
    const sectionRoot = sectionHeader.closest('div')!;

    // Stopped is initially enabled → row visible.
    expect(within(sectionRoot).getByText('Stopped')).toBeInTheDocument();

    // Find the Stopped toggle in the events grid (a separate area). Its label
    // appears in the priority section AND the toggle grid; we need the toggle
    // one. The toggle is a sibling of the label inside an event-row div.
    const allStoppedNodes = screen.getAllByText('Stopped');
    // The first occurrence is in the Print Events grid; the second is in the
    // Priority section. Click the toggle next to the first one.
    const togglesGridStopped = allStoppedNodes[0];
    const toggleRow = togglesGridStopped.closest('div')!;
    const toggle = within(toggleRow).getByRole('switch');
    await user.click(toggle);

    // Row drops out of the priority section.
    await waitFor(() => {
      const stillSection = screen.getByText(/ntfy priority/i).closest('div')!;
      expect(within(stillSection).queryByText('Stopped')).not.toBeInTheDocument();
    });
  });

  it('omits event_priorities for non-ntfy providers on save', async () => {
    let captured: unknown = null;
    server.use(
      http.post('*/api/v1/notifications/', async ({ request }) => {
        captured = await request.json();
        return HttpResponse.json({ id: 99 });
      }),
    );

    const onClose = vi.fn();
    const user = userEvent.setup();
    render(<AddNotificationModal onClose={onClose} />);

    // Default new-provider type is email. Fill required fields and save.
    await user.type(screen.getByPlaceholderText(/My Notifications/i), 'Test');
    await user.type(screen.getByPlaceholderText('smtp.gmail.com'), 'smtp.example.com');
    const fromInputs = screen.getAllByPlaceholderText('your@email.com');
    await user.type(fromInputs[fromInputs.length - 1], 'me@example.com');
    await user.type(screen.getByPlaceholderText('recipient@email.com'), 'them@example.com');

    await user.click(screen.getByRole('button', { name: /^add$/i }));

    await waitFor(() => expect(onClose).toHaveBeenCalled());
    const payload = captured as { provider_type: string; config: Record<string, unknown> };
    expect(payload.provider_type).toBe('email');
    expect(payload.config).not.toHaveProperty('event_priorities');
  });
});

describe('AddNotificationModal — stock alert toggles', () => {
  it('renders Inventory Alerts section with both stock alert toggles', async () => {
    render(<AddNotificationModal provider={buildProvider()} onClose={() => undefined} />);

    const section = await screen.findByText(/inventory alerts/i);
    const sectionRoot = section.closest('div')!;

    expect(section).toBeInTheDocument();
    expect(sectionRoot.textContent).toMatch(/reorder alert/i);
    expect(sectionRoot.textContent).toMatch(/stock break alert/i);
  });

  it('pre-fills toggles from existing provider values', async () => {
    render(
      <AddNotificationModal
        provider={buildProvider({ on_stock_reorder_alert: true, on_stock_break_alert: false })}
        onClose={() => undefined}
      />,
    );

    await screen.findByText(/inventory alerts/i);

    // Reorder alert switch should be ON, break alert switch OFF
    const reorderSwitch = screen.getByRole('switch', { name: /reorder alert/i });
    const breakSwitch = screen.getByRole('switch', { name: /stock break alert/i });

    expect(reorderSwitch).toHaveAttribute('aria-checked', 'true');
    expect(breakSwitch).toHaveAttribute('aria-checked', 'false');
  });

  it('persists on_stock_reorder_alert on save', async () => {
    let captured: unknown = null;
    server.use(
      http.patch('*/api/v1/notifications/1', async ({ request }) => {
        captured = await request.json();
        return HttpResponse.json({ id: 1 });
      }),
    );

    const onClose = vi.fn();
    const user = userEvent.setup();
    render(<AddNotificationModal provider={buildProvider()} onClose={onClose} />);

    await screen.findByText(/inventory alerts/i);

    // Enable the reorder alert toggle
    const reorderSwitch = screen.getByRole('switch', { name: /reorder alert/i });
    await user.click(reorderSwitch);

    await user.click(screen.getByRole('button', { name: /^save$/i }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());

    const payload = captured as Record<string, unknown>;
    expect(payload.on_stock_reorder_alert).toBe(true);
  });

  it('persists on_stock_break_alert on save', async () => {
    let captured: unknown = null;
    server.use(
      http.patch('*/api/v1/notifications/1', async ({ request }) => {
        captured = await request.json();
        return HttpResponse.json({ id: 1 });
      }),
    );

    const onClose = vi.fn();
    const user = userEvent.setup();
    render(<AddNotificationModal provider={buildProvider()} onClose={onClose} />);

    await screen.findByText(/inventory alerts/i);

    const breakSwitch = screen.getByRole('switch', { name: /stock break alert/i });
    await user.click(breakSwitch);

    await user.click(screen.getByRole('button', { name: /^save$/i }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());

    const payload = captured as Record<string, unknown>;
    expect(payload.on_stock_break_alert).toBe(true);
  });

  it('stock alert events appear in ntfy priority section when enabled', async () => {
    const user = userEvent.setup();
    render(
      <AddNotificationModal
        provider={buildProvider({ on_stock_reorder_alert: true, on_stock_break_alert: true })}
        onClose={() => undefined}
      />,
    );

    const priorityHeader = await screen.findByText(/ntfy priority/i);
    const priorityRoot = priorityHeader.closest('div')!;

    // Both stock alert events should appear in the priority list since they are enabled
    expect(within(priorityRoot).getByText('Reorder Alert')).toBeInTheDocument();
    expect(within(priorityRoot).getByText('Stock Break Alert')).toBeInTheDocument();
    void user; // referenced to avoid unused-var lint warning
  });
});

describe('AddNotificationModal — AI Failure Detection toggle (#1794)', () => {
  it('renders the toggle in the Printer Status section', async () => {
    render(<AddNotificationModal provider={buildProvider()} onClose={() => undefined} />);

    expect(await screen.findByRole('switch', { name: 'AI Failure Detection' })).toBeInTheDocument();
  });

  it('persists on_ai_failure_detection on save (and does NOT touch on_printer_error)', async () => {
    let captured: Record<string, unknown> | null = null;
    server.use(
      http.patch('*/api/v1/notifications/1', async ({ request }) => {
        captured = (await request.json()) as Record<string, unknown>;
        return HttpResponse.json({ id: 1 });
      }),
    );

    const onClose = vi.fn();
    const user = userEvent.setup();
    render(<AddNotificationModal provider={buildProvider()} onClose={onClose} />);

    const toggle = await screen.findByRole('switch', { name: 'AI Failure Detection' });
    await user.click(toggle);

    await user.click(screen.getByRole('button', { name: /^save$/i }));
    await waitFor(() => expect(onClose).toHaveBeenCalled());

    expect(captured).not.toBeNull();
    expect(captured!.on_ai_failure_detection).toBe(true);
    // Critical regression guard: don't accidentally flip the legacy multiplexed field.
    expect(captured!.on_printer_error).toBe(false);
  });

  it('AI Failure Detection appears in ntfy priority section when enabled', async () => {
    render(
      <AddNotificationModal
        provider={buildProvider({ on_ai_failure_detection: true })}
        onClose={() => undefined}
      />,
    );

    const priorityHeader = await screen.findByText(/ntfy priority/i);
    const priorityRoot = priorityHeader.closest('div')!;

    expect(within(priorityRoot).getByText('AI Failure Detection')).toBeInTheDocument();
  });
});


it('includes the saved provider ID when testing a retained credential', async () => {
  const config = { server: 'https://ntfy.sh', topic: 'printops', auth_token: SECRET_PLACEHOLDER };
  const sent = vi.fn();
  server.use(
    http.post('*/api/v1/notifications/test-config', async ({ request }) => {
      sent(await request.json());
      return HttpResponse.json({ success: true, message: 'Connection verified' });
    }),
  );
  const user = userEvent.setup();
  render(<AddNotificationModal provider={buildProvider({ config })} onClose={() => undefined} />);
  expect(screen.getByDisplayValue(SECRET_PLACEHOLDER)).toHaveAttribute('type', 'password');
  await user.click(screen.getByRole('button', { name: /test/i }));
  expect(await screen.findByText('Connection verified')).toBeInTheDocument();
  expect(sent).toHaveBeenCalledWith({ provider_type: 'ntfy', provider_id: 1, config });
});

describe('submitter email for JSON webhooks', () => {
  const optionName = 'Send the print submitter’s email';

  function asNotificationEditor(isAdmin: boolean) {
    const useAuth = authContext.useAuth;
    vi.spyOn(authContext, 'useAuth').mockImplementation(() => ({ ...useAuth(), authEnabled: true, isAdmin }));
  }

  it('lets an authenticated administrator explicitly opt in and save', async () => {
    asNotificationEditor(true);
    let saved: unknown;
    server.use(http.patch('*/api/v1/notifications/1', async ({ request }) => {
      saved = await request.json();
      return HttpResponse.json({ id: 1 });
    }));
    const user = userEvent.setup();
    render(<AddNotificationModal provider={buildProvider({
      provider_type: 'webhook', config: { webhook_url: 'https://example.test/fixture' },
    })} onClose={() => undefined} />);
    const option = screen.getByRole('checkbox', { name: optionName });
    expect(option).not.toBeChecked();
    await user.click(option);
    await user.click(screen.getByRole('button', { name: /^save$/i }));
    await waitFor(() => expect(saved).toMatchObject({ webhook_include_submitter_email: true }));
  });

  it('keeps approval read-only for a delegated notification editor', () => {
    asNotificationEditor(false);
    render(<AddNotificationModal provider={buildProvider({
      provider_type: 'webhook', config: { webhook_url: 'https://example.test/fixture' },
      webhook_include_submitter_email: true,
    })} onClose={() => undefined} />);
    const option = screen.getByRole('checkbox', { name: optionName });
    expect(option).toBeChecked();
    expect(option).toBeDisabled();
  });

  it('omits the option for Slack-format payloads', () => {
    asNotificationEditor(true);
    render(<AddNotificationModal provider={buildProvider({
      provider_type: 'webhook', config: { webhook_url: 'https://example.test/fixture', payload_format: 'slack' },
    })} onClose={() => undefined} />);
    expect(screen.queryByRole('checkbox', { name: optionName })).not.toBeInTheDocument();
  });
});


describe('Home Assistant print actions', () => {
  const optionName = 'Run a Home Assistant script';
  const fixture = {
    provider_type: 'homeassistant' as const,
    config: { service: 'notify.fixture', mode: 'action', homeassistant_action_enabled: true },
  };

  function asSignedIn(isAdmin: boolean) {
    const useAuth = authContext.useAuth;
    vi.spyOn(authContext, 'useAuth').mockImplementation(() => ({
      ...useAuth(), authEnabled: true, authStatusVerified: true, isAdmin,
    }));
  }

  it('requires an explicit administrator opt-in and hides test and digest controls while editing the script', async () => {
    asSignedIn(true);
    let saved: unknown;
    server.use(http.patch('*/api/v1/notifications/1', async ({ request }) => {
      saved = await request.json();
      return HttpResponse.json({ id: 1 });
    }));
    const user = userEvent.setup();
    render(<AddNotificationModal provider={buildProvider(fixture)} onClose={() => undefined} />);
    const option = screen.getByRole('checkbox', { name: optionName });
    expect(option).not.toBeChecked();
    await user.click(option);
    const entity = screen.getByRole('textbox', { name: 'Script entity' });
    await user.type(entity, 'script.fixture_print_signal');
    expect(screen.getByRole('button', { name: 'Test Configuration' })).toBeDisabled();
    expect(screen.queryByRole('switch', { name: 'Upcoming slicer pause' })).not.toBeInTheDocument();
    expect(screen.queryByText('Persistent notifications in Home Assistant dashboard')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: /^save$/i }));
    await waitFor(() => expect(saved).toMatchObject({
      homeassistant_action_enabled: true,
      config: { service: 'notify.fixture', action_entity: 'script.fixture_print_signal' },
    }));
  });

  it('hides action creation from an unauthenticated editor', () => {
    render(<AddNotificationModal provider={buildProvider(fixture)} onClose={() => undefined} />);
    expect(screen.queryByRole('checkbox', { name: optionName })).not.toBeInTheDocument();
  });

  it('shows an approved action read-only to a delegated notification editor', () => {
    asSignedIn(false);
    render(<AddNotificationModal provider={buildProvider({
      ...fixture,
      homeassistant_action_enabled: true,
      config: { action_entity: 'script.fixture' },
    })} onClose={() => undefined} />);
    expect(screen.getByRole('checkbox', { name: optionName })).toBeDisabled();
    expect(screen.getByRole('textbox', { name: 'Script entity' })).toHaveValue('script.fixture');
    expect(screen.getByRole('button', { name: /^save$/i })).toBeDisabled();
  });
});

import { describe, expect, it } from 'vitest';
import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { IncomingMailSettings } from '../../components/settings/IncomingMailSettings';
import { render } from '../utils';
import { server } from '../mocks/server';

const status = {
  enabled: true,
  host: 'imap.example.test',
  port: 993,
  security: 'ssl',
  username: 'belege@example.test',
  folder: 'INBOX',
  interval_minutes: 15,
  password_set: true,
  last_run_at: '2026-01-05T10:00:00Z',
  last_status: 'ok',
  last_error: null,
  last_result: {
    status: 'ok',
    error: null,
    trigger: 'schedule',
    messages_read: 2,
    messages_filed: 1,
    messages_skipped: 1,
    documents_imported: 1,
    documents_existing: 0,
    attachments_refused: 0,
    messages: [],
  },
};

const settings = {
  auto_archive: true,
  currency: 'EUR',
  incoming_mail_enabled: true,
  incoming_mail_host: 'imap.example.test',
  incoming_mail_port: 993,
  incoming_mail_security: 'ssl',
  incoming_mail_username: 'belege@example.test',
  incoming_mail_password: '********',
  incoming_mail_folder: 'INBOX',
  incoming_mail_interval_minutes: 15,
};

function mockBackend(onSave?: (body: Record<string, unknown>) => void) {
  server.use(
    http.get('/api/v1/settings/', () => HttpResponse.json(settings)),
    http.put('/api/v1/settings/', async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      onSave?.(body);
      return HttpResponse.json({ ...settings, ...body });
    }),
    http.get('/api/v1/incoming-documents/mail/status', () => HttpResponse.json(status)),
  );
}

describe('IncomingMailSettings', () => {
  it('shows the mailbox and what the last run did', async () => {
    mockBackend();

    render(<IncomingMailSettings />);

    expect(await screen.findByDisplayValue('imap.example.test')).toBeInTheDocument();
    expect(screen.getByDisplayValue('belege@example.test')).toBeInTheDocument();
    expect(screen.getByText(/Mails read: 2/)).toBeInTheDocument();
    expect(screen.getByText(/Documents filed: 1/)).toBeInTheDocument();
  });

  it('keeps a stored password when the field stays empty', async () => {
    const saved: Array<Record<string, unknown>> = [];
    mockBackend((body) => saved.push(body));

    render(<IncomingMailSettings />);
    await screen.findByDisplayValue('INBOX');
    await userEvent.click(screen.getByRole('button', { name: /save mailbox/i }));

    await waitFor(() => expect(saved).toHaveLength(1));
    // The secret is stored once and never sent back: an untouched field must not
    // overwrite it with an empty value.
    expect(saved[0]).not.toHaveProperty('incoming_mail_password');
    expect(saved[0].incoming_mail_host).toBe('imap.example.test');
    expect(saved[0].incoming_mail_folder).toBe('INBOX');
    expect(saved[0].incoming_mail_enabled).toBe(true);
  });

  it('sends a retyped password', async () => {
    const saved: Array<Record<string, unknown>> = [];
    mockBackend((body) => saved.push(body));

    render(<IncomingMailSettings />);
    const password = await screen.findByLabelText(/password/i);
    await userEvent.type(password, 'neues-geheim');
    await userEvent.click(screen.getByRole('button', { name: /save mailbox/i }));

    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0].incoming_mail_password).toBe('neues-geheim');
  });

  it('reports the result of the connection test', async () => {
    mockBackend();
    server.use(
      http.post('/api/v1/incoming-documents/mail/test', () =>
        HttpResponse.json({ ok: false, code: 'INCOMING_MAIL_AUTH_FAILED', message: 'authentication failed' }),
      ),
    );

    render(<IncomingMailSettings />);
    await screen.findByDisplayValue('imap.example.test');
    await userEvent.click(screen.getByRole('button', { name: /test connection/i }));

    expect(await screen.findByText(/INCOMING_MAIL_AUTH_FAILED/)).toBeInTheDocument();
  });
});

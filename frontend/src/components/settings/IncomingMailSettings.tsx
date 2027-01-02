import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { AlertTriangle, CheckCircle, Inbox, Loader2, Save, Send } from 'lucide-react';
import { api } from '../../api/client';
import { incomingMailApi, type IncomingMailRun } from '../../api/incomingDocuments';
import { Card, CardContent, CardHeader } from '../Card';
import { Button, LegacySelect, NumberField, Switch, TextField } from '../ui';
import { useToast } from '../../contexts/ToastContext';
import { NO_AUTOFILL, NO_AUTOFILL_SECRET } from '../../utils/noAutofill';

const INPUT =
  'w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm focus:outline-none focus:border-bambu-green';

const SECURITY_DEFAULT_PORT: Record<Security, number> = { ssl: 993, starttls: 143, none: 143 };

type Security = 'ssl' | 'starttls' | 'none';

interface MailForm {
  enabled: boolean;
  host: string;
  port: number;
  security: Security;
  username: string;
  folder: string;
  intervalMinutes: number;
}

const EMPTY_FORM: MailForm = {
  enabled: false,
  host: '',
  port: 993,
  security: 'ssl',
  username: '',
  folder: 'INBOX',
  intervalMinutes: 15,
};

/** Turn one run into the line the card shows underneath the form. */
function runSummary(run: IncomingMailRun | null, label: (key: string, fallback: string) => string): string | null {
  if (!run) return null;
  const parts = [
    `${label('messagesRead', 'Mails gelesen')}: ${run.messages_read}`,
    `${label('documentsImported', 'Belege abgelegt')}: ${run.documents_imported}`,
    `${label('documentsExisting', 'Bereits vorhanden')}: ${run.documents_existing}`,
    `${label('attachmentsRefused', 'Abgelehnt')}: ${run.attachments_refused}`,
  ];
  return parts.join(' · ');
}

/**
 * Configuration of the mailbox that feeds the incoming documents (#641).
 *
 * The files never live here: a run files each attachment through the same
 * import the upload page uses, and this card only says where the mailbox is and
 * how the last run went.
 */
export function IncomingMailSettings() {
  const { t } = useTranslation();
  const label = (key: string, fallback: string): string => t(`settings.incomingMail.${key}`, fallback);
  const { showToast } = useToast();
  const queryClient = useQueryClient();

  const [form, setForm] = useState<MailForm>(EMPTY_FORM);
  // `null` means "leave the stored password alone": an untouched field must
  // never overwrite a secret the user did not retype.
  const [password, setPassword] = useState<string | null>(null);
  const [tested, setTested] = useState<string | null>(null);
  const initialized = useRef(false);

  const settingsQuery = useQuery({ queryKey: ['settings'], queryFn: () => api.getSettings() });
  const statusQuery = useQuery({ queryKey: ['incoming-mail', 'status'], queryFn: incomingMailApi.status });

  useEffect(() => {
    const loaded = settingsQuery.data;
    // Seed the form once: a later refetch must not overwrite what the user typed.
    if (!loaded || initialized.current) return;
    initialized.current = true;
    setForm({
      enabled: loaded.incoming_mail_enabled ?? false,
      host: loaded.incoming_mail_host ?? '',
      port: loaded.incoming_mail_port ?? 993,
      security: (loaded.incoming_mail_security as Security) ?? 'ssl',
      username: loaded.incoming_mail_username ?? '',
      folder: loaded.incoming_mail_folder || 'INBOX',
      intervalMinutes: loaded.incoming_mail_interval_minutes ?? 15,
    });
  }, [settingsQuery.data]);

  const passwordSet = statusQuery.data?.password_set ?? false;

  const saveMutation = useMutation({
    mutationFn: () =>
      api.updateSettings({
        incoming_mail_enabled: form.enabled,
        incoming_mail_host: form.host.trim(),
        incoming_mail_port: form.port,
        incoming_mail_security: form.security,
        incoming_mail_username: form.username.trim(),
        incoming_mail_folder: form.folder.trim() || 'INBOX',
        incoming_mail_interval_minutes: form.intervalMinutes,
        ...(password === null ? {} : { incoming_mail_password: password }),
      }),
    onSuccess: () => {
      setPassword(null);
      void queryClient.invalidateQueries({ queryKey: ['settings'] });
      void queryClient.invalidateQueries({ queryKey: ['incoming-mail'] });
      showToast(label('saved', 'Mailbox settings saved'), 'success');
    },
    onError: (error: Error) => showToast(error.message, 'error'),
  });

  const testMutation = useMutation({
    mutationFn: incomingMailApi.test,
    onSuccess: (result) => {
      setTested(result.ok ? label('testOk', 'Connection works') : `${result.code}: ${result.message ?? ''}`);
      showToast(result.ok ? label('testOk', 'Connection works') : (result.message ?? result.code ?? ''), result.ok ? 'success' : 'error');
      void queryClient.invalidateQueries({ queryKey: ['incoming-mail'] });
    },
    onError: (error: Error) => {
      setTested(error.message);
      showToast(error.message, 'error');
    },
  });

  const handleSave = () => {
    const missing = !form.host.trim() || !form.username.trim();
    const missingPassword = form.enabled && password === null && !passwordSet;
    if (missing || missingPassword) {
      showToast(label('incomplete', 'A server host, a user name and a password are needed before the mailbox can run'), 'error');
      return;
    }
    saveMutation.mutate();
  };

  const changeSecurity = (security: Security) => {
    setForm((current) => ({
      ...current,
      security,
      // The standard port follows the transport until the user types one.
      port: current.port === SECURITY_DEFAULT_PORT[current.security] ? SECURITY_DEFAULT_PORT[security] : current.port,
    }));
  };

  const status = statusQuery.data;
  const lastRun = status?.last_result ?? null;

  return (
    <div className="w-full space-y-3">
      <Card id="card-incoming-mail">
        <CardHeader>
          <h3 className="text-base font-semibold text-white flex items-center gap-2">
            <Inbox className="w-4 h-4 text-bambu-green" aria-hidden="true" />
            {label('title', 'Incoming documents by e-mail')}
          </h3>
        </CardHeader>
        <CardContent className="space-y-3">
          <p className="text-xs text-table-secondary">
            {label(
              'description',
              'PrintOps reads unseen messages from this mailbox and files every XML e-invoice and ZUGFeRD PDF it carries in the incoming documents. The files land in the same intake as an upload, so duplicates, assignment and history behave identically.',
            )}
          </p>

          <div className="flex items-center justify-between">
            <div className="flex-1 mr-4">
              <p className="text-sm text-white">{label('enabled', 'Read this mailbox')}</p>
              <p className="text-xs text-table-secondary mt-0.5">
                {label('enabledHint', 'When off, no connection is opened and nothing is fetched.')}
              </p>
            </div>
            <Switch checked={form.enabled} onChange={(event) => setForm({ ...form, enabled: event.target.checked })} />
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div>
              <label htmlFor="incoming-mail-host" className="block text-sm font-medium text-white mb-1">
                {label('host', 'IMAP server')}
              </label>
              <TextField
                id="incoming-mail-host"
                {...NO_AUTOFILL}
                value={form.host}
                onChange={(event) => setForm({ ...form, host: event.target.value })}
                placeholder="imap.example.com"
                className={INPUT}
              />
            </div>
            <div>
              <label htmlFor="incoming-mail-port" className="block text-sm font-medium text-white mb-1">
                {label('port', 'Port')}
              </label>
              <NumberField
                id="incoming-mail-port"
                min={1}
                max={65535}
                value={form.port}
                onChange={(event) =>
                  setForm({ ...form, port: Math.max(1, Math.min(65535, parseInt(event.target.value, 10) || 993)) })
                }
                className={INPUT}
              />
            </div>
            <div>
              <label htmlFor="incoming-mail-security" className="block text-sm font-medium text-white mb-1">
                {label('security', 'Security')}
              </label>
              <LegacySelect
                id="incoming-mail-security"
                value={form.security}
                onChange={(event) => changeSecurity(event.target.value as Security)}
                className={INPUT}
              >
                <option value="ssl">{label('securitySsl', 'SSL/TLS (implicit)')}</option>
                <option value="starttls">{label('securityStarttls', 'STARTTLS')}</option>
                <option value="none">{label('securityNone', 'No encryption')}</option>
              </LegacySelect>
            </div>
            <div>
              <label htmlFor="incoming-mail-folder" className="block text-sm font-medium text-white mb-1">
                {label('folder', 'Folder')}
              </label>
              <TextField
                id="incoming-mail-folder"
                value={form.folder}
                onChange={(event) => setForm({ ...form, folder: event.target.value })}
                placeholder="INBOX"
                className={INPUT}
              />
            </div>
            <div>
              <label htmlFor="incoming-mail-username" className="block text-sm font-medium text-white mb-1">
                {label('username', 'User name')}
              </label>
              <TextField
                id="incoming-mail-username"
                {...NO_AUTOFILL}
                value={form.username}
                onChange={(event) => setForm({ ...form, username: event.target.value })}
                placeholder="belege@example.com"
                className={INPUT}
              />
            </div>
            <div>
              <label htmlFor="incoming-mail-password" className="block text-sm font-medium text-white mb-1">
                {label('password', 'Password')}
              </label>
              <TextField
                id="incoming-mail-password"
                type="password"
                {...NO_AUTOFILL_SECRET}
                value={password ?? ''}
                onChange={(event) => setPassword(event.target.value)}
                placeholder={passwordSet ? '••••••••' : ''}
                className={INPUT}
              />
              <p className="text-xs text-table-secondary mt-1">
                {passwordSet
                  ? label('passwordStored', 'A password is stored. Leave the field empty to keep it.')
                  : label('passwordMissing', 'No password is stored yet.')}
              </p>
            </div>
            <div>
              <label htmlFor="incoming-mail-interval" className="block text-sm font-medium text-white mb-1">
                {label('interval', 'Fetch every (minutes)')}
              </label>
              <NumberField
                id="incoming-mail-interval"
                min={1}
                max={1440}
                value={form.intervalMinutes}
                onChange={(event) =>
                  setForm({
                    ...form,
                    intervalMinutes: Math.max(1, Math.min(1440, parseInt(event.target.value, 10) || 15)),
                  })
                }
                className={INPUT}
              />
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2 pt-1">
            <Button onClick={handleSave} loading={saveMutation.isPending}>
              <Save aria-hidden="true" size={16} />
              {label('save', 'Save mailbox')}
            </Button>
            <Button
              variant="secondary"
              onClick={() => testMutation.mutate()}
              loading={testMutation.isPending}
              disabled={!form.host.trim() || !form.username.trim()}
            >
              <Send aria-hidden="true" size={16} />
              {label('test', 'Test connection')}
            </Button>
            {testMutation.isPending && <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />}
          </div>

          {tested && <p className="text-xs text-table-secondary">{tested}</p>}
        </CardContent>
      </Card>

      <Card id="card-incoming-mail-status">
        <CardHeader>
          <h3 className="text-base font-semibold text-white">{label('lastRun', 'Last run')}</h3>
        </CardHeader>
        <CardContent className="space-y-2">
          {!status && <p className="text-xs text-table-secondary">{t('common.loading', 'Loading…')}</p>}
          {status && status.last_status === 'never' && (
            <p className="text-xs text-table-secondary">{label('never', 'This mailbox has not been read yet.')}</p>
          )}
          {status && status.last_status !== 'never' && (
            <>
              <p className="text-xs text-table-secondary">
                {status.last_run_at ? new Date(status.last_run_at).toLocaleString() : ''} · {status.last_status}
              </p>
              <p className="text-xs text-white">{runSummary(lastRun, label) ?? ''}</p>
              {status.last_error && (
                <p className="text-xs text-amber-600 dark:text-amber-400 flex items-center gap-1">
                  <AlertTriangle aria-hidden="true" size={14} />
                  {status.last_error}
                </p>
              )}
              {status.last_status === 'ok' && !status.last_error && (
                <p className="text-xs text-bambu-green flex items-center gap-1">
                  <CheckCircle aria-hidden="true" size={14} />
                  {label('ok', 'The last run finished without an error.')}
                </p>
              )}
            </>
          )}
          <p className="text-xs text-table-secondary">
            {label('folderHint', 'Only unseen messages are read. A file that does not belong here is noted with its reason on the document list; it is never silently dropped.')}
          </p>
        </CardContent>
      </Card>
    </div>
  );
}


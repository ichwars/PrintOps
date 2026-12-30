import { useId, useState } from 'react';
import { useMutation, useQueryClient, useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Save, Loader2, Send, CheckCircle, XCircle } from 'lucide-react';
import { api } from '../api/client';
import { useAuth } from '../contexts/AuthContext';
import type { NotificationPhotoEvent, NotificationProvider, NotificationProviderCreate, NotificationProviderUpdate, ProviderType } from '../api/client';
import { Button } from './Button';
import { Checkbox, LegacySelect, Modal, NumberField, TextField, TimeField } from './ui';
import { Toggle } from './Toggle';
import { SECRET_PLACEHOLDER, selectPlaceholderOnFocus } from '../utils/secrets';
import { NO_AUTOFILL_SECRET } from '../utils/noAutofill';

interface AddNotificationModalProps {
  provider?: NotificationProvider | null;
  onClose: () => void;
}

const HA_SCRIPT_ENTITY = /^script\.[a-z0-9_]{1,120}$/;

const PROVIDER_VALUES: ProviderType[] = ['email', 'telegram', 'bark', 'discord', 'ntfy', 'pushover', 'callmebot', 'webhook', 'homeassistant'];

// https://pushover.net/api#sounds
const PUSHOVER_SOUNDS = [
  'pushover', 'bike', 'bugle', 'cashregister', 'classical', 'cosmic', 'falling', 'gamelan',
  'incoming', 'intermission', 'magic', 'mechanical', 'pianobar', 'siren', 'spacealarm',
  'tugboat', 'alien', 'climb', 'persistent', 'echo', 'updown', 'vibrate', 'none',
];

const PHOTO_EVENT_LABELS = {
  print_start: 'notifications.eventTypes.print_start',
  print_progress: 'notifications.eventTypes.print_progress',
  first_layer_complete: 'notifications.firstLayerCompleteLabel',
  print_complete: 'notifications.eventTypes.print_complete',
  print_failed: 'notifications.eventTypes.print_failed',
  print_stopped: 'notifications.eventTypes.print_stopped',
  // Legacy event retained for existing photo preferences; new pauses use print_paused.
  print_pause_scripted: 'notifications.eventTypes.print_pause_scripted',
  print_paused: 'notifications.eventTypes.print_paused',
  printer_error: 'notifications.eventTypes.printer_error',
  ai_failure_detection: 'notifications.aiFailureDetection',
  plate_not_empty: 'notifications.plateNotEmpty',
  app_message: 'appNotifications.label',
} satisfies Record<NotificationPhotoEvent, string>;

export function AddNotificationModal({ provider, onClose }: AddNotificationModalProps) {
  const { t } = useTranslation();
  const { authEnabled, authStatusVerified, isAdmin } = useAuth();
  const queryClient = useQueryClient();
  const isEditing = !!provider;
  const formId = useId();

  const [name, setName] = useState(provider?.name || '');
  const [providerType, setProviderType] = useState<ProviderType>(provider?.provider_type || 'email');
  const [printerId, setPrinterId] = useState<number | null>(provider?.printer_id || null);
  const [quietHoursEnabled, setQuietHoursEnabled] = useState(provider?.quiet_hours_enabled || false);
  const [quietHoursStart, setQuietHoursStart] = useState(provider?.quiet_hours_start || '22:00');
  const [quietHoursEnd, setQuietHoursEnd] = useState(provider?.quiet_hours_end || '07:00');

  // Daily digest
  const [dailyDigestEnabled, setDailyDigestEnabled] = useState(provider?.daily_digest_enabled || false);
  const [dailyDigestTime, setDailyDigestTime] = useState(provider?.daily_digest_time || '08:00');

  const [attachPhoto, setAttachPhoto] = useState(provider?.attach_photo ?? true);
  const [photoSkipEvents, setPhotoSkipEvents] = useState(provider?.photo_skip_events ?? []);
  const [includeSubmitterEmail, setIncludeSubmitterEmail] = useState(provider?.webhook_include_submitter_email ?? false);
  const [runHaScript, setRunHaScript] = useState(provider?.homeassistant_action_enabled ?? false);
  const [haActionChanged, setHaActionChanged] = useState(false);

  // Event toggles
  const [onPrintStart, setOnPrintStart] = useState(provider?.on_print_start ?? false);
  const [onPrintConfirmRequest, setOnPrintConfirmRequest] = useState(provider?.on_print_confirm_request ?? true);
  const [onPrintComplete, setOnPrintComplete] = useState(provider?.on_print_complete ?? true);
  const [onPrintFailed, setOnPrintFailed] = useState(provider?.on_print_failed ?? true);
  const [onPrintStopped, setOnPrintStopped] = useState(provider?.on_print_stopped ?? true);
  const [onPrintPauseUpcoming, setOnPrintPauseUpcoming] = useState(provider?.on_print_pause_upcoming ?? false);
  const [onPrintPaused, setOnPrintPaused] = useState(provider?.on_print_paused ?? false);
  const [onPrintProgress, setOnPrintProgress] = useState(provider?.on_print_progress ?? false);
  const [onPrinterOffline, setOnPrinterOffline] = useState(provider?.on_printer_offline ?? false);
  const [onPrinterError, setOnPrinterError] = useState(provider?.on_printer_error ?? false);
  const [onAiFailureDetection, setOnAiFailureDetection] = useState(provider?.on_ai_failure_detection ?? false);
  const [onFilamentLow, setOnFilamentLow] = useState(provider?.on_filament_low ?? false);
  const [onMaintenanceDue, setOnMaintenanceDue] = useState(provider?.on_maintenance_due ?? false);
  const [onStockReorderAlert, setOnStockReorderAlert] = useState(provider?.on_stock_reorder_alert ?? false);
  const [onStockBreakAlert, setOnStockBreakAlert] = useState(provider?.on_stock_break_alert ?? false);
  const [onBedCooled, setOnBedCooled] = useState(provider?.on_bed_cooled ?? false);
  const [onStorageSensorAlert, setOnStorageSensorAlert] = useState(provider?.on_storage_sensor_alert ?? false);
  const [onAppMessage, setOnAppMessage] = useState(provider?.on_app_message ?? false);
  const [onHaSensorAlert, setOnHaSensorAlert] = useState(provider?.on_ha_sensor_alert ?? false);
  const [onAmsDryingComplete, setOnAmsDryingComplete] = useState(provider?.on_ams_drying_complete ?? false);
  const [onFirstLayerComplete, setOnFirstLayerComplete] = useState(provider?.on_first_layer_complete ?? false);

  // Provider-specific config (scalar fields only — event_priorities is split out
  // into its own state because it's an object, not a string).
  const [config, setConfig] = useState<Record<string, string>>(
    provider?.config
      ? Object.fromEntries(
          Object.entries(provider.config)
            .filter(([k]) => k !== 'event_priorities')
            .map(([k, v]) => [k, v == null ? '' : String(v)]),
        )
      : {},
  );

  const isGenericWebhook = providerType === 'webhook' && (config.payload_format ?? 'generic') === 'generic';
  const mayApproveSubmitterEmail = authEnabled && isAdmin;
  const mayApproveHaScript = authEnabled && authStatusVerified && isAdmin;
  const approvedHaScript = provider?.homeassistant_action_enabled === true;
  const usesHaScript = providerType === 'homeassistant' && runHaScript;
  const readOnlyHaScript = approvedHaScript && !mayApproveHaScript;

  // Per-event ntfy priority (#990). Map of event key → 1-5. Persisted into
  // config.event_priorities on save; only sent when the provider is ntfy.
  const initialEventPriorities = (() => {
    const raw = provider?.config?.event_priorities;
    if (!raw || typeof raw !== 'object') return {} as Record<string, number>;
    const out: Record<string, number> = {};
    for (const [k, v] of Object.entries(raw as Record<string, unknown>)) {
      const n = Number(v);
      if (Number.isInteger(n) && n >= 1 && n <= 5) out[k] = n;
    }
    return out;
  })();
  const [eventPriorities, setEventPriorities] = useState<Record<string, number>>(initialEventPriorities);

  const [testResult, setTestResult] = useState<{ success: boolean; message: string } | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Fetch printers for linking
  const { data: printers } = useQuery({
    queryKey: ['printers'],
    queryFn: api.getPrinters,
  });

  // Test configuration mutation
  const testMutation = useMutation({
    mutationFn: () => api.testNotificationConfig({
      provider_type: providerType, config, provider_id: provider?.id,
      ...(usesHaScript ? { homeassistant_action_enabled: true } : {}),
    }),
    onSuccess: (result) => {
      setTestResult(result);
      setError(null);
    },
    onError: (err: Error) => {
      setTestResult({ success: false, message: err.message });
    },
  });

  // Create mutation
  const createMutation = useMutation({
    mutationFn: (data: NotificationProviderCreate) => api.createNotificationProvider(data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['notification-providers'] });
      onClose();
    },
    onError: (err: Error) => {
      setError(err.message);
    },
  });

  // Update mutation
  const updateMutation = useMutation({
    mutationFn: (data: NotificationProviderUpdate) => api.updateNotificationProvider(provider!.id, data),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['notification-providers'] });
      onClose();
    },
    onError: (err: Error) => {
      setError(err.message);
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (readOnlyHaScript) return;
    setError(null);

    if (!name.trim()) {
      setError(t('notifications.nameRequired'));
      return;
    }

    if (usesHaScript && (!HA_SCRIPT_ENTITY.test(config.action_entity ?? '') ||
      (!haActionChanged && config.action_entity !== provider?.config.action_entity))) {
      setError(t('notifications.homeassistantActionEntityInvalid'));
      return;
    }

    // Validate provider-specific config
    const requiredFields = getRequiredFields(providerType);
    for (const field of requiredFields) {
      if (!config[field.key]?.trim()) {
        setError(t('notifications.fieldRequired', { field: field.label }));
        return;
      }
    }
    if (providerType === 'telegram') {
      const threadId = config.message_thread_id?.trim();
      if (threadId && !/^\d+$/.test(threadId)) {
        setError(t('notifications.telegramThreadIdInvalid'));
        return;
      }
    }

    const finalConfig: Record<string, unknown> =
      providerType === 'ntfy' && Object.keys(eventPriorities).length > 0
        ? { ...config, event_priorities: eventPriorities }
        : config;

    const data = {
      name: name.trim(),
      provider_type: providerType,
      config: finalConfig,
      printer_id: printerId,
      attach_photo: attachPhoto,
      photo_skip_events: photoSkipEvents,
      ...(mayApproveHaScript && haActionChanged ? { homeassistant_action_enabled: usesHaScript } : {}),
      ...(mayApproveSubmitterEmail && (isGenericWebhook || provider?.webhook_include_submitter_email)
        ? { webhook_include_submitter_email: isGenericWebhook && includeSubmitterEmail }
        : {}),
      quiet_hours_enabled: quietHoursEnabled,
      quiet_hours_start: quietHoursEnabled ? quietHoursStart : null,
      quiet_hours_end: quietHoursEnabled ? quietHoursEnd : null,
      // Daily digest
      daily_digest_enabled: dailyDigestEnabled,
      daily_digest_time: dailyDigestEnabled ? dailyDigestTime : null,
      // Event toggles
      on_print_start: onPrintStart,
      on_print_complete: onPrintComplete,
      on_print_confirm_request: onPrintConfirmRequest,
      on_print_failed: onPrintFailed,
      on_print_stopped: onPrintStopped,
      on_print_progress: onPrintProgress,
      on_print_pause_upcoming: onPrintPauseUpcoming,
      on_print_paused: onPrintPaused,
      on_printer_offline: onPrinterOffline,
      on_printer_error: onPrinterError,
      on_ai_failure_detection: onAiFailureDetection,
      on_filament_low: onFilamentLow,
      on_maintenance_due: onMaintenanceDue,
      on_stock_reorder_alert: onStockReorderAlert,
      on_stock_break_alert: onStockBreakAlert,
      on_bed_cooled: onBedCooled,
      on_ha_sensor_alert: onHaSensorAlert,
      on_app_message: onAppMessage,
      on_storage_sensor_alert: onStorageSensorAlert,
      on_ams_drying_complete: onAmsDryingComplete,
      on_first_layer_complete: onFirstLayerComplete,
    };

    if (isEditing) {
      updateMutation.mutate(data);
    } else {
      createMutation.mutate(data);
    }
  };

  const isPending = createMutation.isPending || updateMutation.isPending;

  // Get config fields for each provider type
  const getConfigFields = (type: ProviderType) => {
    switch (type) {
      case 'callmebot':
        return [
          { key: 'phone', label: 'Phone Number', placeholder: '+1234567890', type: 'text', required: true },
          { key: 'apikey', label: 'API Key', placeholder: 'Your CallMeBot API key', type: 'password', required: true },
        ];
      case 'ntfy':
        return [
          { key: 'server', label: 'Server URL', placeholder: 'https://ntfy.sh', type: 'text', required: false },
          { key: 'topic', label: 'Topic', placeholder: 'my-printops', type: 'text', required: true },
          { key: 'auth_token', label: 'Auth Token', placeholder: 'Optional authentication', type: 'password', required: false },
        ];
      case 'pushover':
        return [
          { key: 'user_key', label: 'User Key', placeholder: 'Your Pushover user key', type: 'password', required: true },
          { key: 'app_token', label: 'App Token', placeholder: 'Your Pushover app token', type: 'password', required: true },
          { key: 'priority', label: 'Priority', placeholder: '0 (normal)', type: 'number', required: false },
          {
            key: 'retry',
            label: t('notifications.pushoverRetry'),
            placeholder: '60',
            type: 'number',
            required: false,
            showIf: (cfg: Record<string, string>) => cfg.priority === '2',
          },
          {
            key: 'expire',
            label: t('notifications.pushoverExpire'),
            placeholder: '3600',
            type: 'number',
            required: false,
            showIf: (cfg: Record<string, string>) => cfg.priority === '2',
          },
        ];
      case 'telegram':
        return [
          { key: 'bot_token', label: 'Bot Token', placeholder: 'Bot token from @BotFather', type: 'password', required: true },
          { key: 'chat_id', label: 'Chat ID', placeholder: 'Your chat or group ID', type: 'text', required: true },
          {
            key: 'message_thread_id',
            label: t('notifications.telegramThreadId'),
            placeholder: '25',
            type: 'number',
            required: false,
          },
        ];
      case 'bark':
        return [
          { key: 'device_key', label: t('notifications.barkDeviceKey'), placeholder: 'Bark device key', type: 'password', required: true },
          { key: 'server', label: t('notifications.serverUrl'), placeholder: 'https://api.day.app', type: 'text', required: false },
          { key: 'group', label: t('notifications.barkGroup'), placeholder: 'PrintOps', type: 'text', required: false },
          { key: 'sound', label: t('notifications.barkSound'), placeholder: 'minuet', type: 'text', required: false },
          { key: 'level', label: t('notifications.barkLevel'), type: 'select', required: false, options: [
            { value: '', label: t('notifications.barkLevelDefault') },
            { value: 'passive', label: t('notifications.barkLevelPassive') },
            { value: 'active', label: t('notifications.barkLevelActive') },
            { value: 'timeSensitive', label: t('notifications.barkLevelTimeSensitive') },
            { value: 'critical', label: t('notifications.barkLevelCritical') },
          ]},
        ];
      case 'email':
        return [
          { key: 'smtp_server', label: 'SMTP Server', placeholder: 'smtp.gmail.com', type: 'text', required: true },
          { key: 'smtp_port', label: 'SMTP Port', placeholder: '587', type: 'number', required: false },
          { key: 'security', label: 'Security', type: 'select', required: false, options: [
            { value: 'starttls', label: 'STARTTLS (Port 587)' },
            { value: 'ssl', label: 'SSL/TLS (Port 465)' },
            { value: 'none', label: 'None (Port 25)' },
          ]},
          { key: 'auth_enabled', label: 'Authentication', type: 'select', required: false, options: [
            { value: 'true', label: 'Enabled' },
            { value: 'false', label: 'Disabled' },
          ]},
          { key: 'username', label: 'Username', placeholder: 'your@email.com', type: 'text', required: false },
          { key: 'password', label: 'Password', placeholder: 'App password', type: 'password', required: false },
          { key: 'from_email', label: 'From Email', placeholder: 'your@email.com', type: 'text', required: true },
          { key: 'to_email', label: 'To Email', placeholder: 'recipient@email.com', type: 'text', required: true },
        ];
      case 'discord':
        return [
          { key: 'webhook_url', label: 'Webhook URL', placeholder: 'https://discord.com/api/webhooks/...', type: 'password', required: true },
        ];
      case 'webhook':
        return [
          { key: 'webhook_url', label: 'Webhook URL', placeholder: 'https://example.com/webhook', type: 'password', required: true },
          { key: 'payload_format', label: 'Payload Format', type: 'select', required: false, options: [
            { value: 'generic', label: 'Generic JSON' },
            { value: 'slack', label: 'Slack / Mattermost' },
          ]},
          { key: 'auth_header', label: 'Authorization', placeholder: 'Bearer token (optional)', type: 'password', required: false },
          { key: 'field_title', label: 'Title Field Name', placeholder: 'title', type: 'text', required: false, showIf: (cfg: Record<string, string>) => cfg.payload_format !== 'slack' },
          { key: 'field_message', label: 'Message Field Name', placeholder: 'message', type: 'text', required: false, showIf: (cfg: Record<string, string>) => cfg.payload_format !== 'slack' },
        ];
      case 'homeassistant':
        if (usesHaScript) return [];
        return [
          { key: 'service', label: 'Home Assistant Service', placeholder: 'notify.mobile_app_myphone', type: 'text', required: false },
        ];
      default:
        return [];
    }
  };

  const getRequiredFields = (type: ProviderType) => {
    return getConfigFields(type).filter(f => f.required);
  };

  const configFields = getConfigFields(providerType);

  return (
    <Modal
      open
      onClose={onClose}
      title={isEditing ? t('notifications.editTitle') : t('notifications.addTitle')}
      closeLabel={t('common.close')}
      footer={
        <>
          <Button type="button" variant="secondary" onClick={onClose}>
            {t('notifications.cancel')}
          </Button>
          <Button type="submit" form={formId} className="text-black!" disabled={isPending || readOnlyHaScript}>
            {isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
            {isEditing ? t('notifications.save') : t('notifications.add')}
          </Button>
        </>
      }
    >
      <form id={formId} onSubmit={handleSubmit} className="min-w-0 space-y-4 text-sm text-table-secondary">
          {error && (
            <div className="p-3 bg-red-100 dark:bg-red-500/20 border border-red-300 dark:border-red-500/50 rounded-lg text-sm text-red-700 dark:text-red-300">
              {error}
            </div>
          )}

          {/* Name */}
          <div>
            <label className="block text-sm text-table-secondary mb-1">{t('notifications.nameLabel')}</label>
            <TextField
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder={t('notifications.namePlaceholder')}
              className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white focus:border-bambu-green focus:outline-none"
            />
          </div>

          {/* Provider Type */}
          <div>
            <label className="block text-sm text-table-secondary mb-1">{t('notifications.providerTypeLabel')}</label>
            <LegacySelect
              value={providerType}
              onChange={(e) => {
                setProviderType(e.target.value as ProviderType);
                setConfig({}); // Reset config when changing type
                setRunHaScript(false);
                setHaActionChanged(false);
                setTestResult(null);
              }}
              disabled={isEditing}
              className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white focus:border-bambu-green focus:outline-none disabled:opacity-50"
            >
              {PROVIDER_VALUES.map((value) => (
                <option key={value} value={value}>
                  {t(`notifications.providerTypes.${value}`, value)}
                </option>
              ))}
            </LegacySelect>
            {!usesHaScript && <p className="text-xs text-table-secondary mt-1">
              {t(`notifications.providerDescriptions.${providerType}`, '')}
            </p>}
          </div>

          {/* Provider-specific configuration */}
          <div className="space-y-3">
            <p className="text-sm text-table-secondary">{t('notifications.configuration')}</p>
            {providerType === 'homeassistant' && (mayApproveHaScript || approvedHaScript) && (
              <Checkbox
                label={t('notifications.homeassistantAction')}
                helperText={t('notifications.homeassistantActionHelp')}
                checked={usesHaScript}
                disabled={!mayApproveHaScript}
                onCheckedChange={(checked) => {
                  setRunHaScript(checked);
                  setHaActionChanged(true);
                  setTestResult(null);
                }}
              />
            )}
            {usesHaScript && (
              <TextField
                label={t('notifications.homeassistantActionEntity')}
                placeholder="script.print_signal"
                value={config.action_entity ?? ''}
                maxLength={127}
                required
                disabled={readOnlyHaScript}
                onValueChange={(action_entity) => setConfig({ ...config, action_entity })}
              />
            )}
            {configFields
              .filter((field) => !('showIf' in field) || (field as { showIf?: (cfg: Record<string, string>) => boolean }).showIf?.(config) !== false)
              .map((field) => (
              <div key={field.key}>
                <label className="block text-sm text-table-secondary mb-1">
                  {field.label} {field.required && '*'}
                </label>
                {field.type === 'select' && 'options' in field && field.options ? (
                  <LegacySelect
                    value={config[field.key] || field.options[0]?.value || ''}
                    onChange={(e) => {
                      setConfig({ ...config, [field.key]: e.target.value });
                      setTestResult(null);
                    }}
                    className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white focus:border-bambu-green focus:outline-none"
                  >
                    {field.options.map((opt) => (
                      <option key={opt.value} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </LegacySelect>
                ) : field.type === 'number' ? (
                  <NumberField
                    value={config[field.key] || ''}
                    onValueChange={(value) => {
                      setConfig({ ...config, [field.key]: value });
                      setTestResult(null);
                    }}
                    placeholder={field.placeholder}
                    className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white focus:border-bambu-green focus:outline-none"
                  />
                ) : (
                  <TextField
                    type={config[field.key] === SECRET_PLACEHOLDER ? 'password' : field.type}
                    {...NO_AUTOFILL_SECRET}
                    value={config[field.key] || ''}
                    onFocus={selectPlaceholderOnFocus}
                    onChange={(e) => {
                      setConfig({ ...config, [field.key]: e.target.value });
                      setTestResult(null);
                    }}
                    placeholder={field.placeholder}
                    className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white focus:border-bambu-green focus:outline-none"
                  />
                )}
                {config[field.key] === SECRET_PLACEHOLDER && (
                  <p className="text-xs text-table-secondary mt-1">{t('common.secretKept')}</p>
                )}
              </div>
            ))}
            {isGenericWebhook && (mayApproveSubmitterEmail || provider?.webhook_include_submitter_email) && (
              <Checkbox
                label={t('notifications.webhookSubmitterEmail')}
                helperText={t('notifications.webhookSubmitterEmailHelp')}
                checked={includeSubmitterEmail}
                disabled={!mayApproveSubmitterEmail}
                onCheckedChange={setIncludeSubmitterEmail}
              />
            )}
            {providerType === 'pushover' && (
              <>
                <TextField
                  label={t('notifications.pushoverSound')}
                  helperText={t('notifications.pushoverSoundHelp')}
                  placeholder={t('notifications.pushoverSoundPlaceholder')}
                  list={`${formId}-pushover-sounds`}
                  value={config.sound ?? ''}
                  onValueChange={(sound) => {
                    setConfig({ ...config, sound });
                    setTestResult(null);
                  }}
                />
                <datalist id={`${formId}-pushover-sounds`}>
                  {PUSHOVER_SOUNDS.map((sound) => <option key={sound} value={sound} />)}
                </datalist>
              </>
            )}
          </div>

          {/* Test Button */}
          <div className="flex gap-2">
            <Button
              type="button"
              variant="secondary"
              onClick={() => {
                setTestResult(null);
                testMutation.mutate();
              }}
              disabled={testMutation.isPending || usesHaScript || approvedHaScript || (getRequiredFields(providerType).length > 0 && !config[getRequiredFields(providerType)[0]?.key])}
              className="flex-1"
            >
              {testMutation.isPending ? (
                <Loader2 className="w-4 h-4 animate-spin" />
              ) : (
                <Send className="w-4 h-4" />
              )}
              {t('notifications.testConfiguration')}
            </Button>
          </div>

          {/* Test Result */}
          {testResult && (
            <div className={`p-3 rounded-lg flex items-center gap-2 ${
              testResult.success
                ? 'bg-bambu-green/20 border border-bambu-green/50 text-accent-foreground'
                : 'bg-red-100 dark:bg-red-500/20 border border-red-300 dark:border-red-500/50 text-red-700 dark:text-red-300'
            }`}>
              {testResult.success ? (
                <>
                  <CheckCircle className="w-5 h-5" />
                  <span>{testResult.message}</span>
                </>
              ) : (
                <>
                  <XCircle className="w-5 h-5" />
                  <span>{testResult.message}</span>
                </>
              )}
            </div>
          )}

          {/* Link to Printer */}
          <div>
            <label className="block text-sm text-table-secondary mb-1">{t('notifications.printerFilter')}</label>
            <LegacySelect
              value={printerId ?? ''}
              onChange={(e) => setPrinterId(e.target.value ? Number(e.target.value) : null)}
              className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white focus:border-bambu-green focus:outline-none"
            >
              <option value="">{t('notifications.allPrinters')}</option>
              {printers?.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </LegacySelect>
            <p className="text-xs text-table-secondary mt-1">
              {t('notifications.onlyFromPrinter')}
            </p>
          </div>

          {/* Quiet Hours */}
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <label className="text-sm text-white">{t('notifications.quietHoursDnd')}</label>
              <Toggle
                checked={quietHoursEnabled}
                onChange={setQuietHoursEnabled}
              />
            </div>
            {quietHoursEnabled && (
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs text-table-secondary mb-1">{t('notifications.quietStart')}</label>
                  <TimeField
                    value={quietHoursStart}
                    onChange={(e) => setQuietHoursStart(e.target.value)}
                    className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white focus:border-bambu-green focus:outline-none"
                  />
                </div>
                <div>
                  <label className="block text-xs text-table-secondary mb-1">{t('notifications.quietEnd')}</label>
                  <TimeField
                    value={quietHoursEnd}
                    onChange={(e) => setQuietHoursEnd(e.target.value)}
                    className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white focus:border-bambu-green focus:outline-none"
                  />
                </div>
              </div>
            )}
          </div>

          {!usesHaScript && <Checkbox label={t('productionQuality.title')} checked={onPrintConfirmRequest} onCheckedChange={setOnPrintConfirmRequest} />}

          {!usesHaScript && providerType !== 'callmebot' && (
            <div className="flex items-center justify-between gap-3">
              <div>
                <p className="text-sm text-white">{t('notifications.attachPhoto')}</p>
                <p className="text-xs text-table-secondary">{t('notifications.attachPhotoHint')}</p>
              </div>
              <Toggle ariaLabel={t('notifications.attachPhoto')} checked={attachPhoto} onChange={setAttachPhoto} />
            </div>
          )}

          {!usesHaScript && providerType !== 'callmebot' && attachPhoto && (
            <fieldset className="space-y-2 border-t border-bambu-dark-tertiary pt-2">
              <legend className="text-sm text-white">{t('notifications.attachPhotoEvents')}</legend>
              <div className="grid gap-2 sm:grid-cols-2">
                {(Object.keys(PHOTO_EVENT_LABELS) as NotificationPhotoEvent[]).map((event) => (
                  <Checkbox
                    key={event}
                    label={t(PHOTO_EVENT_LABELS[event])}
                    checked={!photoSkipEvents.includes(event)}
                    onCheckedChange={(checked) => setPhotoSkipEvents((events) =>
                      checked ? events.filter((value) => value !== event) : [...events, event]
                    )}
                  />
                ))}
              </div>
            </fieldset>
          )}

          {/* Daily Digest */}
          {!usesHaScript && <div className="space-y-2">
            <div className="flex items-center justify-between">
              <div>
                <label className="text-sm text-white">{t('notifications.dailyDigestLabel')}</label>
                <p className="text-xs text-table-secondary">{t('notifications.batchNotifications')}</p>
              </div>
              <Toggle
                checked={dailyDigestEnabled}
                onChange={setDailyDigestEnabled}
              />
            </div>
            {dailyDigestEnabled && (
              <div>
                <label className="block text-xs text-table-secondary mb-1">{t('notifications.sendDigestAt')}</label>
                <TimeField
                  value={dailyDigestTime}
                  onChange={(e) => setDailyDigestTime(e.target.value)}
                  className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white focus:border-bambu-green focus:outline-none"
                />
                <p className="text-xs text-table-secondary mt-1">
                  {t('notifications.digestCollected')}
                </p>
              </div>
            )}
          </div>}

          {/* Event Toggles */}
          <div className="space-y-3">
            <p className="text-sm text-table-secondary">{t('notifications.notificationEvents')}</p>

            {/* Print Events */}
            <div className="space-y-2 p-3 bg-bambu-dark rounded-lg">
              <p className="text-xs text-table-secondary uppercase tracking-wide mb-2">{t('notifications.printEvents')}</p>
              <div className="grid grid-cols-2 gap-2">
                <div className="flex items-center justify-between">
                  <span className="text-sm text-white">{t('notifications.start')}</span>
                  <Toggle ariaLabel={t('notifications.start')} checked={onPrintStart} onChange={setOnPrintStart} />
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-sm text-white">{t('notifications.complete')}</span>
                  <Toggle ariaLabel={t('notifications.complete')} checked={onPrintComplete} onChange={setOnPrintComplete} />
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-sm text-white">{t('notifications.failed')}</span>
                  <Toggle ariaLabel={t('notifications.failed')} checked={onPrintFailed} onChange={setOnPrintFailed} />
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-sm text-white">{t('notifications.stopped')}</span>
                  <Toggle ariaLabel={t('notifications.stopped')} checked={onPrintStopped} onChange={setOnPrintStopped} />
                </div>
                {!usesHaScript && <>
                <div className="flex items-center justify-between col-span-2">
                  <div>
                    <span className="text-sm text-white">{t('notifications.progress')}</span>
                    <span className="text-xs text-table-secondary ml-1">{t('notifications.progressPercent')}</span>
                  </div>
                  <Toggle checked={onPrintProgress} onChange={setOnPrintProgress} />
                </div>
                <div className="flex items-center justify-between col-span-2">
                  <span className="text-sm text-white">{t('notifications.pauseUpcoming')}</span>
                  <Toggle ariaLabel={t('notifications.pauseUpcoming')} checked={onPrintPauseUpcoming} onChange={setOnPrintPauseUpcoming} />
                </div>
                <div className="flex items-center justify-between col-span-2">
                  <div>
                    <span className="text-sm text-white">{t('notifications.printPausedLabel')}</span>
                    <span className="text-xs text-table-secondary ml-1">{t('notifications.printPausedDescription')}</span>
                  </div>
                  <Toggle ariaLabel={t('notifications.printPausedLabel')} checked={onPrintPaused} onChange={setOnPrintPaused} />
                </div>
                <div className="flex items-center justify-between col-span-2">
                  <div>
                    <span className="text-sm text-white">{t('notifications.bedCooled')}</span>
                    <span className="text-xs text-table-secondary ml-1">{t('notifications.bedCooledAfterPrint')}</span>
                  </div>
                  <Toggle checked={onBedCooled} onChange={setOnBedCooled} />
                </div>
                <div className="flex items-center justify-between col-span-2">
                  <div>
                    <span className="text-sm text-white">{t('notifications.firstLayerCompleteLabel')}</span>
                    <span className="text-xs text-table-secondary ml-1">{t('notifications.firstLayerCompleteDescription')}</span>
                  </div>
                  <Toggle checked={onFirstLayerComplete} onChange={setOnFirstLayerComplete} />
                </div>
                </>}
              </div>
            </div>

            {!usesHaScript && <>
            {/* Printer Status Events */}
            <div className="space-y-2 p-3 bg-bambu-dark rounded-lg">
              <p className="text-xs text-table-secondary uppercase tracking-wide mb-2">{t('notifications.printerStatus')}</p>
              <div className="grid grid-cols-2 gap-2">
                <div className="flex items-center justify-between">
                  <span className="text-sm text-white">{t('notifications.offline')}</span>
                  <Toggle checked={onPrinterOffline} onChange={setOnPrinterOffline} />
                </div>
                <div className="flex items-center justify-between col-span-2">
                  <div>
                    <span className="text-sm text-white">{t('notifications.haSensorAlert')}</span>
                    <span className="text-xs text-table-secondary ml-1">{t('notifications.haSensorAlertDescription')}</span>
                  </div>
                  <Toggle checked={onHaSensorAlert} onChange={setOnHaSensorAlert} />
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-sm text-white">{t('notifications.error')}</span>
                  <Toggle checked={onPrinterError} onChange={setOnPrinterError} />
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-sm text-white">{t('notifications.aiFailureDetection')}</span>
                  <Toggle ariaLabel={t('notifications.aiFailureDetection')} checked={onAiFailureDetection} onChange={setOnAiFailureDetection} />
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-sm text-white">{t('notifications.lowFilament')}</span>
                  <Toggle checked={onFilamentLow} onChange={setOnFilamentLow} />
                </div>
                <div className="flex items-center justify-between">
                  <span className="text-sm text-white">{t('notifications.maintenance')}</span>
                  <Toggle checked={onMaintenanceDue} onChange={setOnMaintenanceDue} />
                </div>
                <div className="flex items-center justify-between col-span-2 gap-3">
                  <div>
                    <span className="text-sm text-white">{t('notifications.amsDryingComplete')}</span>
                    <p className="text-xs text-table-secondary">{t('notifications.amsDryingCompleteDescription')}</p>
                  </div>
                  <Toggle
                    ariaLabel={t('notifications.amsDryingComplete')}
                    checked={onAmsDryingComplete}
                    onChange={setOnAmsDryingComplete}
                  />
                </div>
              </div>
            </div>

            {/* Inventory Stock Alerts */}
            <div className="space-y-2 p-3 bg-bambu-dark rounded-lg">
              <p className="text-xs text-table-secondary uppercase tracking-wide mb-2">{t('notifications.inventoryAlerts')}</p>
              <div className="grid grid-cols-1 gap-2">
                <div className="flex items-center justify-between">
                  <span className="text-sm text-white">{t('storageSensors.notifications')}</span>
                  <Toggle ariaLabel={t('storageSensors.notifications')} checked={onStorageSensorAlert} onChange={setOnStorageSensorAlert} />
                </div>
                <div className="flex items-center justify-between">
                  <div>
                    <span className="text-sm text-white">{t('notifications.stockReorderAlert')}</span>
                    <span className="text-xs text-table-secondary ml-1">{t('notifications.stockReorderAlertDescription')}</span>
                  </div>
                  <Toggle ariaLabel={t('notifications.stockReorderAlert')} checked={onStockReorderAlert} onChange={setOnStockReorderAlert} />
                </div>
                <div className="flex items-center justify-between">
                  <div>
                    <span className="text-sm text-white">{t('notifications.stockBreakAlert')}</span>
                    <span className="text-xs text-table-secondary ml-1">{t('notifications.stockBreakAlertDescription')}</span>
                  </div>
                  <Toggle ariaLabel={t('notifications.stockBreakAlert')} checked={onStockBreakAlert} onChange={setOnStockBreakAlert} />
                </div>
              </div>
            </div>

            <div className="flex items-center justify-between gap-3">
              <div><span className="text-sm text-white">{t('appNotifications.label')}</span><p className="text-xs text-table-secondary">{t('appNotifications.channelDescription')}</p></div>
              <Toggle ariaLabel={t('appNotifications.label')} checked={onAppMessage} onChange={setOnAppMessage} />
            </div>

            </>}

            {/* Per-event ntfy priority (#990) */}
            {providerType === 'ntfy' && (() => {
              const enabledEvents: Array<{ key: string; label: string }> = [];
              if (onPrintStart) enabledEvents.push({ key: 'on_print_start', label: t('notifications.start') });
              if (onPrintConfirmRequest) enabledEvents.push({ key: 'on_print_confirm_request', label: t('productionQuality.title') });
              if (onPrintComplete) enabledEvents.push({ key: 'on_print_complete', label: t('notifications.complete') });
              if (onPrintFailed) enabledEvents.push({ key: 'on_print_failed', label: t('notifications.failed') });
              if (onPrintStopped) enabledEvents.push({ key: 'on_print_stopped', label: t('notifications.stopped') });
              if (onPrintPauseUpcoming) enabledEvents.push({ key: 'on_print_pause_upcoming', label: t('notifications.pauseUpcoming') });
              if (onPrintPaused) enabledEvents.push({ key: 'on_print_paused', label: t('notifications.printPausedLabel') });
              if (onPrintProgress) enabledEvents.push({ key: 'on_print_progress', label: t('notifications.progress') });
              if (onBedCooled) enabledEvents.push({ key: 'on_bed_cooled', label: t('notifications.bedCooled') });
              if (onFirstLayerComplete) enabledEvents.push({ key: 'on_first_layer_complete', label: t('notifications.firstLayerCompleteLabel') });
              if (onPrinterOffline) enabledEvents.push({ key: 'on_printer_offline', label: t('notifications.offline') });
              if (onPrinterError) enabledEvents.push({ key: 'on_printer_error', label: t('notifications.error') });
              if (onStorageSensorAlert) enabledEvents.push({ key: 'on_storage_sensor_alert', label: t('storageSensors.notifications') });
              if (onAppMessage) enabledEvents.push({ key: 'on_app_message', label: t('appNotifications.label') });
              if (onAmsDryingComplete) enabledEvents.push({ key: 'on_ams_drying_complete', label: t('notifications.amsDryingComplete') });
              if (onHaSensorAlert) enabledEvents.push({ key: 'on_ha_sensor_alert', label: t('notifications.haSensorAlert') });
              if (onAiFailureDetection) enabledEvents.push({ key: 'on_ai_failure_detection', label: t('notifications.aiFailureDetection') });
              if (onFilamentLow) enabledEvents.push({ key: 'on_filament_low', label: t('notifications.lowFilament') });
              if (onMaintenanceDue) enabledEvents.push({ key: 'on_maintenance_due', label: t('notifications.maintenance') });
              if (onStockReorderAlert) enabledEvents.push({ key: 'on_stock_reorder_alert', label: t('notifications.stockReorderAlert') });
              if (onStockBreakAlert) enabledEvents.push({ key: 'on_stock_break_alert', label: t('notifications.stockBreakAlert') });

              if (enabledEvents.length === 0) return null;

              return (
                <div className="space-y-2 p-3 bg-bambu-dark rounded-lg">
                  <p className="text-xs text-table-secondary uppercase tracking-wide mb-1">
                    {t('notifications.eventPriority.sectionTitle')}
                  </p>
                  <p className="text-xs text-table-secondary mb-2">{t('notifications.eventPriority.helpNtfy')}</p>
                  <div className="space-y-2">
                    {enabledEvents.map((ev) => (
                      <div key={ev.key} className="flex items-center justify-between gap-3">
                        <span className="text-sm text-white">{ev.label}</span>
                        <LegacySelect
                          value={eventPriorities[ev.key] ?? 3}
                          onChange={(e) => {
                            const next = Number(e.target.value);
                            setEventPriorities((prev) => ({ ...prev, [ev.key]: next }));
                          }}
                          className="px-2 py-1 bg-bambu-dark-secondary border border-bambu-dark-tertiary rounded text-sm text-white focus:border-bambu-green focus:outline-none"
                        >
                          <option value={1}>{t('notifications.eventPriority.min')}</option>
                          <option value={2}>{t('notifications.eventPriority.low')}</option>
                          <option value={3}>{t('notifications.eventPriority.default')}</option>
                          <option value={4}>{t('notifications.eventPriority.high')}</option>
                          <option value={5}>{t('notifications.eventPriority.urgent')}</option>
                        </LegacySelect>
                      </div>
                    ))}
                  </div>
                </div>
              );
            })()}
          </div>

          {/* Actions */}
      </form>
    </Modal>
  );
}

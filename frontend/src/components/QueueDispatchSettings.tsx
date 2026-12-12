import { Layers, UploadCloud } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import type { AppSettings } from '../api/client';
import { Card, CardContent, CardHeader } from './Card';
import { NumberField, Switch } from './ui';

interface Props {
  settings: AppSettings;
  onChange: <K extends keyof AppSettings>(key: K, value: AppSettings[K]) => void;
}

const MAX_QUEUE_WAIT_HOURS = 8760;

export function QueueDispatchSettings({ settings, onChange }: Props) {
  const { t } = useTranslation();
  const preferLoaded = settings.queue_loaded_filament_first ?? false;

  return (
    <>
      <Card id="card-loaded-filament">
        <CardHeader>
          <h3 className="text-base font-semibold text-white flex items-center gap-2">
            <Layers className="w-4 h-4 text-bambu-green" />
            {t('settings.filamentPriority')}
          </h3>
        </CardHeader>
        <CardContent className="space-y-3">
          <Switch
            checked={preferLoaded}
            onCheckedChange={(checked) => onChange('queue_loaded_filament_first', checked)}
            label={t('settings.queueLoadedFilamentFirst')}
            helperText={t('settings.queueLoadedFilamentFirstDescription')}
          />
          <div className="w-full sm:w-1/2">
            <NumberField
              label={t('settings.queueMaxWaitHours')}
              min={1}
              max={MAX_QUEUE_WAIT_HOURS}
              value={settings.queue_max_wait_hours ?? 48}
              disabled={!preferLoaded}
              onChange={(e) => onChange('queue_max_wait_hours', Math.max(1, Math.min(MAX_QUEUE_WAIT_HOURS, parseInt(e.target.value) || 1)))}
              className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm"
            />
          </div>
        </CardContent>
      </Card>
      <Card id="card-concurrent-uploads">
        <CardHeader>
          <h3 className="text-base font-semibold text-white flex items-center gap-2">
            <UploadCloud className="w-4 h-4 text-bambu-green" />
            {t('settings.concurrentUploadsTitle', 'Concurrent Uploads')}
          </h3>
        </CardHeader>
        <CardContent className="space-y-3">
          <p className="text-xs text-table-secondary">
            {t('settings.concurrentUploadsDescription', 'How many printers the queue may send files to at the same time. Higher values help larger farms avoid waiting for one slow FTP transfer at a time; lower values reduce load on weaker hosts or networks.')}
          </p>
          <div className="w-full sm:w-1/2">
            <label className="block text-xs text-table-secondary mb-1">
              {t('settings.concurrentUploadsLabel', 'Printers uploaded to at once')}
            </label>
            <NumberField
              min={1}
              max={16}
              value={settings.queue_max_concurrent_uploads ?? 4}
              onChange={(e) => onChange('queue_max_concurrent_uploads', Math.max(1, Math.min(16, parseInt(e.target.value) || 1)))}
              className="w-full px-3 py-2 bg-bambu-dark border border-bambu-dark-tertiary rounded-lg text-white text-sm focus:outline-none focus:border-bambu-green"
            />
            <p className="text-xs text-table-secondary mt-1">
              {t('settings.concurrentUploadsHelp', 'Default is 4. Set to 1 to send files serially.')}
            </p>
          </div>
        </CardContent>
      </Card>
    </>
  );
}

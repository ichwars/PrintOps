import { useTranslation } from 'react-i18next';
import { TextField } from './ui';
import { Toggle } from './Toggle';
import type { AppSettings } from '../api/client/types/settings-slicer';

interface HaDiscoverySettingsProps {
  localSettings: Partial<AppSettings>;
  updateSetting: <K extends keyof AppSettings>(key: K, value: AppSettings[K]) => void;
}

/**
 * Home Assistant MQTT discovery toggle + discovery prefix field.
 * Rendered inside the MQTT Publishing card on the settings page.
 */
export function HaDiscoverySettings({ localSettings, updateSetting }: HaDiscoverySettingsProps) {
  const { t } = useTranslation();
  return (
    <div className="pt-3 mt-1 border-t border-bambu-dark-tertiary">
      <div className="flex items-center gap-3">
        <Toggle
          ariaLabel={t('settings.haDiscovery')}
          checked={localSettings.ha_discovery_enabled ?? false}
          onChange={(v) => updateSetting('ha_discovery_enabled', v)}
        />
        <div>
          <p className="text-table-primary text-sm">{t('settings.haDiscovery')}</p>
          <p className="text-xs text-table-secondary">{t('settings.haDiscoveryDescription')}</p>
        </div>
      </div>
      {localSettings.ha_discovery_enabled && (
        <div className="mt-3">
          <TextField
            label={t('settings.discoveryPrefix')}
            helperText={t('settings.discoveryPrefixHint')}
            value={localSettings.ha_discovery_prefix ?? 'homeassistant'}
            onChange={(e) => updateSetting('ha_discovery_prefix', e.target.value)}
            placeholder="homeassistant"
          />
        </div>
      )}
    </div>
  );
}

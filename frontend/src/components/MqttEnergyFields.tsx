import { useTranslation } from 'react-i18next';
import { TextField } from './ui';

interface MqttEnergyFieldsProps {
  mqttEnergyTopic: string;
  setMqttEnergyTopic: (value: string) => void;
  mqttEnergyPath: string;
  setMqttEnergyPath: (value: string) => void;
  mqttEnergyMultiplier: string;
  setMqttEnergyMultiplier: (value: string) => void;
  mqttEnergyTotalPath: string;
  setMqttEnergyTotalPath: (value: string) => void;
  mqttEnergyTotalMultiplier: string;
  setMqttEnergyTotalMultiplier: (value: string) => void;
}

export function MqttEnergyFields({
  mqttEnergyTopic, setMqttEnergyTopic,
  mqttEnergyPath, setMqttEnergyPath,
  mqttEnergyMultiplier, setMqttEnergyMultiplier,
  mqttEnergyTotalPath, setMqttEnergyTotalPath,
  mqttEnergyTotalMultiplier, setMqttEnergyTotalMultiplier,
}: MqttEnergyFieldsProps) {
  const { t } = useTranslation();
  return (
    <div className="space-y-3 p-3 bg-bambu-dark rounded-lg border border-bambu-dark-tertiary">
      <p className="text-white font-medium text-sm">{t('smartPlugs.energyMonitoring')} <span className="text-table-secondary font-normal">({t('smartPlugs.optional')})</span></p>
      <div>
        <label className="block text-sm text-table-secondary mb-1">{t('smartPlugs.topic')}</label>
        <TextField
          type="text"
          value={mqttEnergyTopic}
          onChange={(e) => setMqttEnergyTopic(e.target.value)}
          placeholder={t("smartPlugs.addSmartPlug.placeholders.mqttSameAsPower")}
          className="w-full px-3 py-2 bg-bambu-dark-secondary border border-bambu-dark-tertiary rounded-lg text-white placeholder-bambu-gray focus:border-bambu-green focus:outline-none"
        />
      </div>
      <div className="grid grid-cols-2 gap-3">
        <div>
          <label className="block text-sm text-table-secondary mb-1">{t('smartPlugs.jsonPath')}</label>
          <TextField
            type="text"
            value={mqttEnergyPath}
            onChange={(e) => setMqttEnergyPath(e.target.value)}
            placeholder="energy_l1"
            className="w-full px-3 py-2 bg-bambu-dark-secondary border border-bambu-dark-tertiary rounded-lg text-white placeholder-bambu-gray focus:border-bambu-green focus:outline-none"
          />
        </div>
        <div>
          <label className="block text-sm text-table-secondary mb-1">{t('smartPlugs.multiplier')}</label>
          <TextField
            type="text"
            value={mqttEnergyMultiplier}
            onChange={(e) => setMqttEnergyMultiplier(e.target.value)}
            placeholder="1"
            className="w-full px-3 py-2 bg-bambu-dark-secondary border border-bambu-dark-tertiary rounded-lg text-white placeholder-bambu-gray focus:border-bambu-green focus:outline-none"
          />
        </div>
      </div>
      <p className="text-xs text-table-secondary" style={{ whiteSpace: 'pre-line' }}>
        {t('smartPlugs.mqttEnergyHint')}
      </p>
      <div className="grid grid-cols-2 gap-3">
        <label className="text-sm text-table-secondary">
          {t('smartPlugs.restEnergyTotalPath')}
          <TextField
            type="text"
            maxLength={100}
            value={mqttEnergyTotalPath}
            onChange={(e) => setMqttEnergyTotalPath(e.target.value)}
            placeholder="ENERGY.Total"
            className="w-full mt-1"
          />
        </label>
        <label className="text-sm text-table-secondary">
          {t('smartPlugs.restEnergyTotalMultiplier')}
          <TextField
            type="number"
            min={0.0001}
            max={10000}
            step="any"
            value={mqttEnergyTotalMultiplier}
            onChange={(e) => setMqttEnergyTotalMultiplier(e.target.value)}
            className="w-full mt-1"
          />
        </label>
      </div>
      <p className="text-xs text-table-secondary">{t('smartPlugs.mqttEnergyTotalHint')}</p>
    </div>
  );
}

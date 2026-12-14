import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { printerCostsKey } from '../../api/client/printers-files';
import { getAuthSessionId } from '../../api/client/core';
import { previewConfigurationAllKey, previewConfigurationKey, printerOverviewKey, printerPreviews, rawGcodeConfigurationKey, rawGcodeTargetsKey, type PreviewProvider } from '../../api/client/printer-previews';
import { Card, CardContent, CardHeader } from '../Card';
import { Switch } from '../ui';

export function PrinterProviderBetaSettings({ provider = 'moonraker' }: { provider?: PreviewProvider }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const prefix = `${provider}Preview`;
  const configKey = previewConfigurationKey(provider, getAuthSessionId());
  const configuration = useQuery({
    queryKey: configKey, queryFn: () => printerPreviews.providerConfiguration(provider), retry: false,
  });
  const update = useMutation({
    mutationFn: (enabled: boolean) => printerPreviews.setEnabled(enabled, provider),
    onSuccess: (value) => {
      client.setQueryData(configKey, value);
      void client.invalidateQueries({ queryKey: previewConfigurationAllKey });
      void client.invalidateQueries({ queryKey: printerOverviewKey });
      void client.invalidateQueries({ queryKey: printerCostsKey });
      void client.invalidateQueries({ queryKey: rawGcodeConfigurationKey });
      void client.invalidateQueries({ queryKey: rawGcodeTargetsKey });
    },
    onSettled: () => { void client.invalidateQueries({ queryKey: configKey }); },
  });

  return (
    <Card>
      <CardHeader><h3 className="text-base font-semibold text-white">{t(`${prefix}.title`)}</h3></CardHeader>
      <CardContent className="space-y-2">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-sm text-table-secondary">{t(`${prefix}.settingsDescription`)}</p>
          <Switch
            checked={configuration.data?.enabled ?? false}
            disabled={!configuration.isSuccess || update.isPending}
            label={t(`${prefix}.enable`)}
            onCheckedChange={(enabled) => update.mutate(enabled)}
          />
        </div>
        {(configuration.isError || update.isError) && (
          <p role="alert" className="text-sm text-red-500">{t('moonrakerPreview.errors.generic')}</p>
        )}
      </CardContent>
    </Card>
  );
}

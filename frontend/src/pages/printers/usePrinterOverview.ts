import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../api/client';
import { ApiError, getAuthSessionId } from '../../api/client/core';
import { previewConfigurationAllKey, previewProviders, printerOverviewKey, printerPreviews } from '../../api/client/printer-previews';

export function usePrinterOverview(printerIds: number[], canRead: boolean) {
  const client = useQueryClient();
  const sessionId = getAuthSessionId();
  const configurationKey = [...previewConfigurationAllKey, sessionId] as const;
  const configuration = useQuery({
    queryKey: configurationKey,
    queryFn: printerPreviews.rawGcodeConfiguration,
    enabled: canRead,
    refetchInterval: (query) => query.state.data?.enabled ? false : 5000,
    retry: false,
  });
  const providers = configuration.data?.providers;
  const enabled = canRead && configuration.data?.enabled === true;
  const ids = printerIds.slice(0, 500);
  const options = {
    queryKey: [...printerOverviewKey, sessionId, ids] as const,
    queryFn: async ({ signal }: { signal: AbortSignal }) => {
      const requestedAt = Date.now();
      const response = await printerPreviews.overview(ids, signal);
      if (getAuthSessionId() !== sessionId || signal.aborted) {
        throw new DOMException('Status request is no longer current', 'AbortError');
      }
      if ((client.getQueryState(configurationKey)?.dataUpdatedAt ?? 0) <= requestedAt) {
        const providers = {
          moonraker: response.moonraker_enabled === true,
          prusalink: response.prusalink_enabled === true,
          octoprint: response.octoprint_enabled === true,
        };
        client.setQueryData(configurationKey, { enabled: previewProviders.some((provider) => providers[provider]), providers });
      }
      for (const status of response.bambu) {
        const key = ['printerStatus', status.id];
        // A WebSocket update received during the HTTP read is more recent.
        if ((client.getQueryState(key)?.dataUpdatedAt ?? 0) <= requestedAt) {
          client.setQueryData(key, status);
        }
      }
      return response;
    },
    staleTime: 1000,
    retry: false as const,
  };
  const overview = useQuery({ ...options, enabled, refetchInterval: 5000 });

  const readBambuStatus = async (id: number) => {
    if (enabled && ids.includes(id)) {
      try {
        const response = await client.fetchQuery(options);
        const status = response.bambu.find((item) => item.id === id);
        if (getAuthSessionId() === sessionId && status) {
          return client.getQueryData<typeof status>(['printerStatus', id]) ?? status;
        }
      } catch (error) {
        if (error instanceof ApiError && [401, 403, 429].includes(error.status)) throw error;
      }
      if (getAuthSessionId() !== sessionId) {
        throw new DOMException('Credentials changed while loading data', 'AbortError');
      }
    }
    return api.getPrinterStatus(id);
  };

  return {
    enabled: enabled && providers?.moonraker === true,
    previews: overview.data?.moonraker,
    prusalinkEnabled: enabled && providers?.prusalink === true,
    prusalinkPreviews: overview.data?.prusalink,
    octoprintEnabled: enabled && providers?.octoprint === true,
    octoprintPreviews: overview.data?.octoprint,
    failed: overview.isError,
    readBambuStatus: enabled ? readBambuStatus : undefined,
  };
}

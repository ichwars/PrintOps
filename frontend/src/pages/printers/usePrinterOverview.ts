import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../api/client';
import type { PrinterStatus } from '../../api/client';
import { ApiError, getAuthSessionId } from '../../api/client/core';
import { previewConfigurationAllKey, previewProviders, printerOverviewKey, printerPreviews } from '../../api/client/printer-previews';

// A mirrored status may only be reused while the overview keeps refreshing it.
// Three missed polls (3 x 5 s) mean the mirror no longer reflects the printer.
const MIRRORED_STATUS_MAX_AGE_MS = 15_000;

export function usePrinterOverview(printerIds: number[], canRead: boolean) {
  const client = useQueryClient();
  const sessionId = getAuthSessionId();
  const configurationKey = [...previewConfigurationAllKey, sessionId] as const;
  const configuration = useQuery({
    queryKey: configurationKey,
    queryFn: printerPreviews.rawGcodeConfiguration,
    enabled: canRead,
    // Once the beta preview is enabled the flag cannot change without the
    // settings toggle, which invalidates this key itself. Until then a slow
    // poll only needs to pick up a change made in another session.
    refetchInterval: (query) => (query.state.data?.enabled ? false : 60_000),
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
      // The overview mirrors every Bambu status into this cache while it polls,
      // so reusing it saves a bulk read — but only as long as the mirror is
      // actually kept up to date. Three missed polls mean the mirror is stale,
      // an invalidated entry (control actions in HMSErrorModal, AssignSpoolModal,
      // CameraTileControls, the WebSocket handler) asks for a fresh read, and a
      // failing overview never refreshes anything. In those cases fall through
      // to the bulk query and finally to /printers/{id}/status, which still
      // answers when the bulk endpoint is down.
      const mirrored = client.getQueryState<PrinterStatus>(['printerStatus', id]);
      if (
        mirrored?.data !== undefined
        && !mirrored.isInvalidated
        && !overview.isError
        && Date.now() - mirrored.dataUpdatedAt <= MIRRORED_STATUS_MAX_AGE_MS
        && getAuthSessionId() === sessionId
      ) {
        return mirrored.data;
      }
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

  const configurationFailed = configuration.isError;
  const statusFailed = overview.isError;

  return {
    enabled: enabled && providers?.moonraker === true,
    previews: overview.data?.moonraker,
    prusalinkEnabled: enabled && providers?.prusalink === true,
    prusalinkPreviews: overview.data?.prusalink,
    octoprintEnabled: enabled && providers?.octoprint === true,
    octoprintPreviews: overview.data?.octoprint,
    // A failing configuration read disables the overview query entirely, so the
    // error has to be reported here — otherwise preview printers vanish without
    // any message.
    failed: configurationFailed || statusFailed,
    configurationFailed,
    statusFailed,
    readBambuStatus: enabled ? readBambuStatus : undefined,
  };
}

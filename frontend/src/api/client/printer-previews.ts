import { API_BASE, authToken, getAuthSessionId, request } from './core';
import type { PrinterStatus } from './types';

export interface PreviewObservation {
  activity: 'idle' | 'printing' | 'paused' | 'complete' | 'cancelled' | 'error' | 'unknown' | 'not_ready';
  api_version: string | null;
  provider_version: string | null;
  filename: string | null;
  progress: number | null;
  nozzle_temperature: number | null;
  bed_temperature: number | null;
  history_available: boolean;
}

export const previewProviders = ['moonraker', 'prusalink', 'octoprint'] as const;
export type PreviewProvider = typeof previewProviders[number];

export const previewProviderNames = { moonraker: 'Moonraker', prusalink: 'PrusaLink', octoprint: 'OctoPrint' };
export type PreviewConfiguration = { enabled: boolean; providers?: Partial<Record<PreviewProvider, boolean>> };
export const previewConfigurationAllKey = ['preview-configuration'] as const;

export type PreviewCamera = { url: string; kind: 'snapshot' | 'mjpeg' };

export type RawGcodeProfile = { name: string; printer_model: string; nozzle_mm: number };
export type RawGcodeFileType = 'gcode' | 'bgcode';
export type RawGcodeApproval = { profile_sha256: string; approved: boolean };
export const rawGcodeTargetsKey = ['raw-gcode-targets'] as const;
export const rawGcodeConfigurationKey = ['raw-gcode-preview-configuration'] as const;

export interface PreviewPrinter {
  can_dispatch_raw_gcode?: boolean;
  bgcode_staging_available?: boolean;
  bgcode_approval_available?: boolean;
  bgcode_profile_approved?: boolean;
  raw_gcode_profile?: RawGcodeProfile & { sha256: string };
  id: number;
  name: string;
  model?: string | null;
  location?: string | null;
  provider: PreviewProvider;
  url?: string;
  has_api_key?: boolean;
  has_camera?: boolean;
  camera?: PreviewCamera | null;
  status: {
    freshness: 'connecting' | 'fresh' | 'stale' | 'offline';
    observation: PreviewObservation | null;
    observed_at: string | null;
    error: string | null;
  };
}

export const printerOverviewKey = ['printer-overview'] as const;

export interface PrinterOverview {
  bambu: PrinterStatus[];
  moonraker_enabled: boolean;
  moonraker: PreviewPrinter[];
  prusalink_enabled: boolean;
  prusalink: PreviewPrinter[];
  octoprint_enabled: boolean;
  octoprint: PreviewPrinter[];
}

type Connection = { url: string; api_key?: string | null };
type PrinterDetails = { name: string; model?: string | null; location?: string | null; camera?: PreviewCamera | null };

export const previewConfigurationKey = (provider: PreviewProvider, session: number) => [
  `${provider}-preview-configuration`, session,
] as const;

export const printerPreviews = {
  configuration: () => request<{ enabled: boolean }>('/printer-previews/configuration'),
  providerConfiguration: (provider: PreviewProvider) => request<{ enabled: boolean }>(
    provider === 'moonraker' ? '/printer-previews/configuration' : `/printer-previews/configuration?provider=${provider}`,
  ),
  setEnabled: (enabled: boolean, provider: PreviewProvider) => request<{ enabled: boolean }>(`/settings/${provider}-beta`, {
    method: 'PUT',
    body: JSON.stringify({ enabled }),
  }),
  rawGcodeConfiguration: () => request<PreviewConfiguration>('/printer-previews/configuration?provider=all'),
  rawGcodeTargets: () => request<PreviewPrinter[]>('/printer-previews/?provider=all'),
  overview: (printerIds: number[], signal?: AbortSignal) => {
    const params = new URLSearchParams({ ids: printerIds.join(',') });
    return request<PrinterOverview>(`/bulk/printer-overview?${params}`, { signal });
  },
  snapshot: async (id: number, signal: AbortSignal) => {
    const sessionId = getAuthSessionId();
    const response = await fetch(`${API_BASE}/printer-previews/${id}/camera/snapshot`, {
      headers: authToken ? { Authorization: `Bearer ${authToken}` } : {},
      cache: 'no-store',
      credentials: 'include',
      redirect: 'error',
      signal,
    });
    if (!response.ok || response.headers.get('Content-Type') !== 'image/jpeg') {
      throw new Error('Camera snapshot unavailable');
    }
    const image = await response.blob();
    if (getAuthSessionId() !== sessionId || signal.aborted) throw new DOMException('Session changed', 'AbortError');
    return image;
  },
  test: (data: Connection & { provider?: PreviewProvider }) =>
    request<PreviewObservation>('/printer-previews/test', { method: 'POST', body: JSON.stringify(data) }),
  testSaved: (id: number) =>
    request<PreviewObservation>(`/printer-previews/${id}/test`, { method: 'POST' }),
  refreshStatus: (id: number) =>
    request<PreviewPrinter['status']>(`/printer-previews/${id}/refresh-status`, { method: 'POST' }),
  create: (data: Connection & PrinterDetails & { provider?: PreviewProvider }) =>
    request<PreviewPrinter>('/printer-previews/', { method: 'POST', body: JSON.stringify(data) }),
  update: (id: number, data: Partial<Connection> & PrinterDetails) =>
    request<PreviewPrinter>(`/printer-previews/${id}`, { method: 'PATCH', body: JSON.stringify(data) }),
  setRawGcodeProfile: (id: number, profile: RawGcodeProfile) =>
    request<PreviewPrinter>(`/printer-previews/${id}/gcode-profile`, { method: 'PUT', body: JSON.stringify(profile) }),
  setRawGcodeApproval: (id: number, approval: RawGcodeApproval, fileType: RawGcodeFileType = 'gcode') =>
    request<RawGcodeApproval>(
      `/printer-previews/${id}/gcode-profile/approval${fileType === 'bgcode' ? '?file_type=bgcode' : ''}`, {
        method: 'PUT', body: JSON.stringify(approval),
      },
    ),
  remove: (id: number) => request<void>(`/printer-previews/${id}`, { method: 'DELETE' }),
};

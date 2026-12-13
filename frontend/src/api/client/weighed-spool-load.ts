import { request } from './core';

export interface WeighedSpoolLoad {
  id: string;
  status: 'waiting' | 'armed' | 'settling' | 'assigning' | 'assigned' | 'failed' | 'cancelled' | 'expired';
  ams_id: number | null;
  tray_id: number | null;
  configured: boolean;
}

const endpoint = (device: string) => `/spoolbuddy/devices/${encodeURIComponent(device)}/pending-load`;

export const weighedSpoolLoadApi = {
  arm: (device: string, printerId: number, spoolId: number) => request<WeighedSpoolLoad>(endpoint(device), {
    method: 'POST',
    body: JSON.stringify({ printer_id: printerId, spool_id: spoolId }),
  }),
  get: (device: string, id: string) => request<WeighedSpoolLoad>(`${endpoint(device)}/${id}`),
  cancel: (device: string, id: string) => request<WeighedSpoolLoad>(`${endpoint(device)}/${id}`, { method: 'DELETE' }),
};

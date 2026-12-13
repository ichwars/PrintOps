import { request } from './core';
import type { LabelField } from './types';

export interface BrotherQLSettings {
  model: string;
  media: 'DK-11209' | 'DK-11201' | 'DK-22223';
  width_mm: number;
  length_mm: number;
  min_length_mm: number;
  max_length_mm: number;
  max_labels: number;
}

export interface BrotherQLResult {
  submitted: number;
  confirmed: number;
}

function print(endpoint: string, options: object): Promise<BrotherQLResult> {
  return request(endpoint, { method: 'POST', body: JSON.stringify(options) });
}

export const brotherQLApi = {
  printSpools: (spoolman: boolean, spoolIds: number[], fields: LabelField[], length?: number) =>
    print(`/${spoolman ? 'spoolman' : 'inventory'}/labels/brother-ql`, {
      spool_ids: spoolIds,
      fields,
      length_mm: length,
    }),
  printProject: (projectId: number, copies: number, length?: number) =>
    print(`/projects/${projectId}/label/brother-ql`, { copies, length_mm: length }),
  printTest: (length?: number) =>
    print('/settings/label-printer/test', { length_mm: length }),
};

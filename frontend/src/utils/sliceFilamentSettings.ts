export const MIN_NOZZLE_TEMPERATURE = 165;
export const MAX_NOZZLE_TEMPERATURE = 360;
export const MAX_FILAMENT_FLOW_RATIO = 2;

export interface SliceFilamentSettingsValues {
  nozzleTemperature: string;
  firstLayerNozzleTemperature: string;
  flowRatio: string;
}

export const EMPTY_SLICE_FILAMENT_SETTINGS: SliceFilamentSettingsValues = {
  nozzleTemperature: '',
  firstLayerNozzleTemperature: '',
  flowRatio: '',
};

export function isValidNozzleTemperature(value: string) {
  const number = Number(value);
  return value === '' || (
    Number.isInteger(number) && number >= MIN_NOZZLE_TEMPERATURE && number <= MAX_NOZZLE_TEMPERATURE
  );
}

export function isValidFilamentFlowRatio(value: string) {
  const number = Number(value);
  return value === '' || (Number.isFinite(number) && number > 0 && number <= MAX_FILAMENT_FLOW_RATIO);
}

export function isValidSliceFilamentSettings(values: SliceFilamentSettingsValues) {
  return isValidNozzleTemperature(values.nozzleTemperature)
    && isValidNozzleTemperature(values.firstLayerNozzleTemperature)
    && isValidFilamentFlowRatio(values.flowRatio);
}

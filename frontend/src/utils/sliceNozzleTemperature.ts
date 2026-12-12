export const MIN_NOZZLE_TEMPERATURE = 165;
export const MAX_NOZZLE_TEMPERATURE = 360;

export function isValidNozzleTemperature(value: string) {
  const number = Number(value);
  return value === '' || (
    Number.isInteger(number) && number >= MIN_NOZZLE_TEMPERATURE && number <= MAX_NOZZLE_TEMPERATURE
  );
}

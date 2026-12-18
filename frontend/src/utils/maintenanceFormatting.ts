import type { TFunction } from 'i18next';
import type { MaintenanceIntervalType, MaintenanceStatus, MaintenanceType } from '../api/client';

const systemTaskKeys = new Map([
  ['Clean Carbon Rods', 'cleanCarbonRods'],
  ['Lubricate Steel Rods', 'lubricateSteelRods'],
  ['Clean Steel Rods', 'cleanSteelRods'],
  ['Lubricate Linear Rails', 'lubricateRails'],
  ['Clean Linear Rails', 'cleanLinearRails'],
  ['Clean Nozzle/Hotend', 'cleanNozzle'],
  ['Check Belt Tension', 'checkBelts'],
  ['Clean Build Plate', 'cleanBuildPlate'],
  ['Check PTFE Tube', 'checkPtfeTube'],
  ['Lubricate X/Y Rails (H3C)', 'lubricateXyRailsH3c'],
  ['Grease Z Screws (H3C)', 'greaseZScrewsH3c'],
  ['Oil XY Idler Pulleys (H3C)', 'oilXyIdlerPulleysH3c'],
  ['Grease Toolhead (H3C)', 'greaseToolheadH3c'],
  ['Oil SwapTek Rack (H3C)', 'oilSwapTekRackH3c'],
  ['Clean Hotends (H3C)', 'cleanHotendsH3c'],
  ['Clean Extruder Wheel (H3C)', 'cleanExtruderWheelH3c'],
  ['Clean Cameras (H3C)', 'cleanCamerasH3c'],
  ['Clean Fans (H3C)', 'cleanFansH3c'],
  ['Replace Air Filter (H3C)', 'replaceAirFilterH3c'],
  ['Check Filament Tubes (H3C)', 'checkFilamentTubesH3c'],
  ['AMS 3H: Check Desiccant', 'ams3hCheckDesiccant'],
  ['AMS 3H: Inlets & Gears', 'ams3hInletsAndGears'],
  ['AMS 3H: Clean Dryer Fans', 'ams3hCleanDryerFans'],
]);

function taskLabel(name: string, isSystem: boolean | undefined, t: TFunction): string {
  const key = isSystem ? systemTaskKeys.get(name) : undefined;
  return key ? t(`maintenance.types.${key}`, { defaultValue: name }) : name;
}

export function maintenanceTypeLabel(type: MaintenanceType, t: TFunction): string {
  return taskLabel(type.name, type.is_system, t);
}

export function maintenanceStatusLabel(item: Pick<MaintenanceStatus, 'maintenance_type_name' | 'maintenance_type_is_system'>, t: TFunction): string {
  return taskLabel(item.maintenance_type_name, item.maintenance_type_is_system, t);
}

function formatTime(
  value: number,
  unit: 'minute' | 'hour' | 'day' | 'week' | 'month',
  maximumFractionDigits: number,
  locale: string | undefined,
): string {
  return new Intl.NumberFormat(locale, { style: 'unit', unit, unitDisplay: 'short', maximumFractionDigits }).format(value);
}

export function formatMaintenanceDuration(
  value: number,
  type: MaintenanceIntervalType,
  t: TFunction,
  locale: string | undefined,
): string {
  if (type === 'prints') {
    const count = Math.ceil(value);
    return t(count === 1 ? 'maintenance.onePrint' : 'maintenance.printCount', { count });
  }
  if (type === 'days') {
    if (value < 1) return t('common.today');
    if (value < 7) {
      const count = Math.round(value);
      return count === 1 ? t('maintenance.day') : t('maintenance.days', { count });
    }
    if (value < 180) {
      const count = Math.round(value / 7);
      return count === 1 ? t('maintenance.week') : t('maintenance.weeks', { count });
    }
    const count = Math.round(value / 30);
    return count === 1 ? t('maintenance.month') : t('maintenance.months', { count });
  }

  if (value < 1) return formatTime(value * 60, 'minute', 0, locale);
  if (value < 24) return formatTime(value, 'hour', value < 10 ? 1 : 0, locale);
  const days = value / 24;
  if (days < 7) return formatTime(days, 'day', days < 2 ? 1 : 0, locale);
  const weeks = days / 7;
  if (weeks < 12) return formatTime(weeks, 'week', weeks < 2 ? 1 : 0, locale);
  return formatTime(weeks / 4, 'month', 0, locale);
}

export function formatMaintenanceInterval(
  value: number,
  type: MaintenanceIntervalType,
  t: TFunction,
  locale: string | undefined,
): string {
  if (type === 'hours') return formatTime(value, 'hour', 20, locale);
  if (type === 'prints') return formatMaintenanceDuration(value, type, t, locale);
  if (value === 1) return t('maintenance.day');
  if (value === 7) return t('maintenance.week');
  if (value === 14) return t('maintenance.weeks', { count: 2 });
  if (value === 30) return t('maintenance.month');
  if (value === 60 || value === 90 || value === 180) return t('maintenance.months', { count: value / 30 });
  if (value === 365) return t('maintenance.year');
  return t('maintenance.days', { count: new Intl.NumberFormat(locale, { maximumFractionDigits: 20 }).format(value) });
}

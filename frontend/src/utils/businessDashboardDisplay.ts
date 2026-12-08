import type { PaymentMethod } from '../api/documentManagement';
import i18n, { resolveSupportedLanguage } from '../i18n';

// Read the current catalog when labels are constructed. The dashboard uses
// useTranslation to refresh these labels after the language changes.
export function dashboardText(key: string, values?: Record<string, string | number>) {
  return i18n.t(`orders.runtimeDashboard.${key}`, {
    ...values, lng: resolveSupportedLanguage(i18n.language || 'en'),
  });
}

export const dashboardPaymentMethod = (method: PaymentMethod) => dashboardText(`paymentMethods.${method}`);

export function dashboardEnergySource(source: string | null | undefined, fallback: string) {
  if (!source) return fallback;
  return ['smart_plug_live', 'smart_plug_snapshots', 'print_logs'].includes(source)
    ? dashboardText(`energySources.${source}`)
    : source;
}

export const businessLayoutKey = (tab: string) => `printops-business-dashboard-${tab}-v1`;

import { FileQuestion, FileText } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type { BusinessProfileOption } from '../../../api/client';
import type {
  DocumentCatalogItem,
  DocumentConfigurationDetail,
  DocumentType,
  ReadinessStatus,
} from '../../../api/documentManagement';
import { Select } from '../../ui';
import { dashboardStyles } from '../../dashboardStyles';
import { effectiveDocumentLanguage, supportedDocumentLanguage, type DocumentContext } from './documentSettingsState';

interface DocumentContextHeaderProps {
  context: DocumentContext;
  profiles: BusinessProfileOption[];
  catalog: DocumentCatalogItem[];
  configuration: DocumentConfigurationDetail | null;
  readiness: ReadinessStatus | null;
  disabled?: boolean;
  onChange: (context: DocumentContext) => void;
}

const documentTypeFallbacks: Record<DocumentType, string> = {
  quotation: 'Quotation',
  order_confirmation: 'Order confirmation',
  delivery_note: 'Delivery note',
  advance_invoice: 'Advance invoice',
  progress_invoice: 'Progress invoice',
  final_invoice: 'Final invoice',
  eu_invoice: 'EU invoice',
  invoice: 'Invoice',
  cancellation_invoice: 'Cancellation invoice',
  invoice_correction: 'Invoice correction',
  commercial_credit_note: 'Commercial credit note',
  payment_reminder: 'Payment reminder',
  dunning_notice: 'Dunning notice',
  self_billing: 'Self-billing invoice',
};

const PROFILE_LANGUAGE_VALUE = 'profile';

export function DocumentContextHeader({
  context,
  profiles,
  catalog,
  configuration,
  readiness,
  disabled = false,
  onChange,
}: DocumentContextHeaderProps) {
  const { t } = useTranslation();
  const languageName = (language: 'de' | 'en') => t(`orders.runtimeDomain.documentLanguageNames.${language}`);
  const documentLanguages = (['de', 'en'] as const).map((value) => ({ value, label: languageName(value) }));
  const status = configuration?.status ?? null;
  const selectedProfile = profiles.find((item) => item.id === context.profileId);
  const profileLanguage = supportedDocumentLanguage(selectedProfile?.default_locale);
  const effectiveLanguage = effectiveDocumentLanguage(context, profiles);
  const languageOptions = [
    {
      value: PROFILE_LANGUAGE_VALUE,
      label: t('settings.documents.languageProfileDefault', {
        language: languageName(profileLanguage),
        defaultValue: `Aus Unternehmensprofil (${languageName(profileLanguage)})`,
      }),
    },
    ...documentLanguages,
  ];
  const statusClass = readiness === 'blocked'
    ? 'border-red-500/40 bg-red-500/10 text-red-800 dark:text-red-200'
    : readiness === 'warnings'
      ? 'border-amber-500/40 bg-amber-500/10 text-amber-900 dark:text-amber-200'
      : 'border-bambu-green/40 bg-bambu-green/10 text-accent-foreground';

  return (
    <header className={`${dashboardStyles.card} min-w-0 md:sticky md:top-0 md:z-10`}>
      <div className={`${dashboardStyles.cardHeader} flex flex-wrap items-center justify-between gap-3 rounded-t-xl`}>
        <div className="flex items-center gap-2">
          <FileText className="h-4 w-4 text-bambu-green" aria-hidden="true" />
          <h3 className={dashboardStyles.cardTitle}>
            {t('settings.documents.title', 'Document settings')}
          </h3>
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs font-medium">
          {configuration ? (
            <span className="rounded-full border border-bambu-dark-tertiary bg-bambu-dark px-3 py-1.5 text-table-secondary">
              {t(`settings.documents.status.${status}`, status ?? '')} · {t('settings.documents.version', { version: configuration.version, defaultValue: `Version ${configuration.version}` })}
            </span>
          ) : (
            <span className="inline-flex items-center gap-1 rounded-full border border-bambu-dark-tertiary bg-bambu-dark px-3 py-1.5 text-table-secondary">
              <FileQuestion className="h-3.5 w-3.5 text-bambu-gray" aria-hidden="true" />
              {t('settings.documents.status.missingDraft', 'No draft')}
            </span>
          )}
          {readiness ? (
            <span className={`rounded-full border px-3 py-1.5 ${statusClass}`}>
              {t(`settings.documents.readiness.${readiness}`, readiness)}
            </span>
          ) : null}
        </div>
      </div>
      <div className={`${dashboardStyles.cardBody} grid min-w-0 gap-3 md:grid-cols-3`}>
        <Select
          value={context.profileId}
          label={t('settings.documents.profile', 'Business profile')}
          options={profiles.filter((profile) => profile.is_active).map((profile) => ({ value: profile.id, label: profile.name }))}
          disabled={disabled || profiles.length === 0}
          onValueChange={(profileId) => {
            onChange({ ...context, profileId });
          }}
        />
        <Select
          value={context.documentType}
          label={t('settings.documents.documentType', 'Document type')}
          options={catalog.map((item) => ({
            value: item.key,
            label: t(`settings.documents.documentTypes.${item.key}`, documentTypeFallbacks[item.key]),
          }))}
          disabled={disabled || catalog.length === 0}
          onValueChange={(documentType) => onChange({ ...context, documentType })}
        />
        <Select
          value={context.languageOverride ?? PROFILE_LANGUAGE_VALUE}
          label={t('settings.documents.language', 'Language')}
          helperText={<span className="text-table-secondary">{
            context.languageOverride
              ? t('settings.documents.languageOverrideHint', 'Overrides the business profile language for this document context.')
              : t('settings.documents.languageProfileDefaultHint', {
                language: languageName(effectiveLanguage),
                defaultValue: `Folgt aktuell dem Unternehmensprofil: ${languageName(effectiveLanguage)}.`,
              })
          }</span>}
          options={languageOptions}
          disabled={disabled}
          onValueChange={(language) => onChange({
            ...context,
            languageOverride: language === PROFILE_LANGUAGE_VALUE ? null : language as 'de' | 'en',
          })}
        />
      </div>
    </header>
  );
}

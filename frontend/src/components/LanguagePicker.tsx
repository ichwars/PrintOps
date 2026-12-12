import { Languages } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { NativeSelect } from './ui/NativeSelect';
import { availableLanguages, changeInterfaceLanguage, resolveSupportedLanguage } from '../i18n';

export function LanguagePicker({ compact = false }: { compact?: boolean }) {
  const { t, i18n } = useTranslation();
  const label = t('settings.language');
  return (
    <label
      title={label}
      className={compact
        ? 'relative grid size-9 place-items-center rounded-lg text-bambu-gray-light hover:bg-bambu-dark-tertiary focus-within:ring-2 focus-within:ring-bambu-green'
        : 'inline-flex items-center gap-2 text-bambu-gray-light'}
    >
      <Languages className="size-5 shrink-0" aria-hidden="true" />
      <NativeSelect
        aria-label={label}
        value={resolveSupportedLanguage(i18n.resolvedLanguage ?? i18n.language ?? 'en')}
        onChange={(event) => void changeInterfaceLanguage(event.currentTarget.value)}
        className={compact
          ? 'absolute inset-0 w-full cursor-pointer opacity-0'
          : 'max-w-full rounded-lg border border-bambu-dark-tertiary bg-bambu-dark-secondary px-2 py-1 text-base text-white focus-visible:outline-2 focus-visible:outline-bambu-green sm:text-sm'}
      >
        {availableLanguages.map(({ code, nativeName }) => (
          <option key={code} value={code} lang={code}>{nativeName}</option>
        ))}
      </NativeSelect>
    </label>
  );
}

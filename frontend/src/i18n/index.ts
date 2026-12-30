import i18n from 'i18next';
import type { BackendModule, ResourceKey, ResourceLanguage } from 'i18next';
import { initReactI18next } from 'react-i18next';
import LanguageDetector from 'i18next-browser-languagedetector';
import en from './locales/en';

const localeLoaders = {
  en: () => Promise.resolve({ default: en }),
  cs: () => import('./locales/cs'),
  de: () => import('./locales/de'),
  es: () => import('./locales/es'),
  fr: () => import('./locales/fr'),
  ja: () => import('./locales/ja'),
  it: () => import('./locales/it'),
  ko: () => import('./locales/ko'),
  nl: () => import('./locales/nl'),
  'pt-BR': () => import('./locales/pt-BR'),
  'zh-CN': () => import('./locales/zh-CN'),
  'zh-TW': () => import('./locales/zh-TW'),
  tr: () => import('./locales/tr'),
};

type SupportedLanguage = keyof typeof localeLoaders;

// Components also receive regional Intl locales such as de-DE and nl-NL.
// The backend loads only registered catalog codes, so normalize before using
// an explicit react-i18next language override.
export function resolveSupportedLanguage(locale: string): SupportedLanguage {
  const requested = locale.toLowerCase();
  const codes = Object.keys(localeLoaders) as SupportedLanguage[];
  return codes.find((code) => code.toLowerCase() === requested)
    ?? codes.find((code) => code.toLowerCase() === requested.split('-')[0])
    ?? 'en';
}

/** Fills the plural forms a language file does not carry from its `_other`
 *  value. The catalogs hold English's two forms, `_one` and `_other`, and the
 *  values are phrased to read right for any count. Czech, Polish, Russian and
 *  Ukrainian also have `few` (2-4) and `many`, and i18next asks for those: a
 *  missing form fell back to English, so "3 tisky" showed as "3 reprints". */
export function withPluralForms(resources: ResourceLanguage, language: string): ResourceLanguage {
  let categories: string[];
  try {
    categories = new Intl.PluralRules(language).resolvedOptions().pluralCategories;
  } catch {
    return resources;
  }
  const missing = categories.filter((category) => category !== 'one' && category !== 'other');
  if (missing.length === 0) return resources;
  const fill = (node: Record<string, unknown>): Record<string, unknown> => {
    const out: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(node)) {
      out[key] = value && typeof value === 'object' ? fill(value as Record<string, unknown>) : value;
    }
    for (const [key, value] of Object.entries(node)) {
      if (typeof value !== 'string' || !key.endsWith('_other')) continue;
      const base = key.slice(0, -'_other'.length);
      for (const category of missing) {
        if (!(`${base}_${category}` in out)) out[`${base}_${category}`] = value;
      }
    }
    return out;
  };
  return fill(resources as Record<string, unknown>) as ResourceLanguage;
}

export const localeBackend: BackendModule = {
  type: 'backend',
  init() {},
  read(language, _namespace, callback) {
    const loader = localeLoaders[language as SupportedLanguage];
    if (!loader) {
      callback(new Error(`Unsupported language: ${language}`), false);
      return;
    }

    loader()
      .then(({ default: translations }) => callback(
        null,
        withPluralForms(translations as ResourceLanguage, language) as ResourceKey,
      ))
      .catch((error: unknown) => callback(error instanceof Error ? error : String(error), false));
  },
};

const SUPPORTED_LNGS = ['en', 'cs', 'de', 'es', 'fr', 'ja', 'it', 'ko', 'nl', 'pt-BR', 'tr', 'zh-CN', 'zh-TW'];
const APPLIANCE_CONSUMED_KEY = 'printops_appliance_locale_consumed';

i18n.on('languageChanged', (language) => {
  if (typeof document !== 'undefined') document.documentElement.lang = resolveSupportedLanguage(language);
});

export function changeInterfaceLanguage(language: string) {
  try {
    window.localStorage.setItem(APPLIANCE_CONSUMED_KEY, '1');
  } catch {
    // The selection still applies immediately when browser storage is disabled.
  }
  return i18n.changeLanguage(resolveSupportedLanguage(language));
}

export const i18nReady = i18n
  .use(LanguageDetector)
  .use(initReactI18next)
  .use(localeBackend)
  .init({
    resources: { en: { translation: en } },
    partialBundledLanguages: true,
    initAsync: false,
    fallbackLng: 'en',
    supportedLngs: SUPPORTED_LNGS,
    load: 'currentOnly',

    detection: {
      // Order of detection methods
      order: ['localStorage', 'navigator', 'htmlTag'],
      // Key to use in localStorage
      lookupLocalStorage: 'bambutrack_language',
      // Cache user language
      caches: ['localStorage'],
    },

    interpolation: {
      escapeValue: false, // React already escapes
    },

    react: {
      useSuspense: false,
    },
  });

/**
 * PrintOps Appliance hook: on the first SPA load after the firstboot wizard
 * runs, /api/v1/system/appliance returns the locale the user picked. We
 * apply it once (gated by a localStorage flag) and stop. On non-appliance
 * installs the endpoint either 404s or returns nulls — silent no-op.
 *
 * This runs AFTER i18n.init so the LanguageDetector has already populated a
 * default; we override that default exactly once for fresh appliances. The
 * appliance is then "consumed" and the language picker is the only way to
 * change locale going forward (the wizard ran once; future intent comes from
 * the running UI).
 */
function applyApplianceLocale() {
  if (typeof window === 'undefined' || !window.localStorage) return;
  const storage = window.localStorage;
  if (typeof storage.getItem !== 'function' || typeof storage.setItem !== 'function') return;
  if (storage.getItem(APPLIANCE_CONSUMED_KEY)) return;

  fetch('/api/v1/system/appliance')
    .then((r) => (r.ok ? r.json() : null))
    .then((data) => {
      if (storage.getItem(APPLIANCE_CONSUMED_KEY) || !data || typeof data.locale !== 'string') return;
      if (!SUPPORTED_LNGS.includes(data.locale)) return;
      i18n.changeLanguage(data.locale);
      storage.setItem(APPLIANCE_CONSUMED_KEY, '1');
    })
    .catch(() => {
      // Endpoint absent or unreachable — non-appliance install or dev environment.
      // Leave the detector's choice in place.
    });
}

void i18nReady.then(applyApplianceLocale).catch(() => {});

export default i18n;

// Helper to get available languages
export const availableLanguages = [
  { code: 'en', name: 'English', nativeName: 'English' },
  { code: 'cs', name: 'Czech', nativeName: 'Čeština' },
  { code: 'de', name: 'German', nativeName: 'Deutsch' },
  { code: 'es', name: 'Spanish', nativeName: 'Español' },
  { code: 'fr', name: 'French', nativeName: 'Français' },
  { code: 'ja', name: 'Japanese', nativeName: '日本語' },
  { code: 'it', name: 'Italian', nativeName: 'Italiano' },
  { code: 'ko', name: 'Korean', nativeName: '한국어' },
  { code: 'nl', name: 'Dutch', nativeName: 'Nederlands' },
  { code: 'pt-BR', name: 'Portuguese (Brazil)', nativeName: 'Português (Brasil)' },
  { code: 'zh-CN', name: 'Chinese (Simplified)', nativeName: '简体中文' },
  { code: 'zh-TW', name: 'Chinese (Traditional)', nativeName: '繁體中文' },
  { code: 'tr', name: 'Turkish', nativeName: 'Türkçe' },
];

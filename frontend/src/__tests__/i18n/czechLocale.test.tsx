import { afterEach, describe, expect, it } from 'vitest';
import { render, screen } from '@testing-library/react';
import i18n, { availableLanguages, resolveSupportedLanguage, withPluralForms } from '../../i18n';
import { LanguagePicker } from '../../components/LanguagePicker';
import cs from '../../i18n/locales/cs';
import en from '../../i18n/locales/en';
// @ts-expect-error -- .mjs script has no TypeScript declaration
import { compareLocales } from '../../../scripts/check-i18n-parity.mjs';

function leaves(value: object, prefix = ''): Map<string, string> {
  const result = new Map<string, string>();
  for (const [key, item] of Object.entries(value)) {
    const path = prefix ? `${prefix}.${key}` : key;
    if (typeof item === 'string') result.set(path, item);
    else for (const [nestedKey, text] of leaves(item, path)) result.set(nestedKey, text);
  }
  return result;
}

describe('Czech locale', () => {
  afterEach(async () => {
    await i18n.changeLanguage('en');
  });

  it('has every English key, placeholder and plural form without untranslated fallback', () => {
    expect(compareLocales({ en: leaves(en), cs: leaves(cs) })).toEqual({
      failed: false,
      reports: [],
    });
  });

  it('loads Czech through the application backend and registers its native language name', async () => {
    expect(availableLanguages).toContainEqual({ code: 'cs', name: 'Czech', nativeName: 'Čeština' });
    expect(i18n.options.supportedLngs).toContain('cs');

    await i18n.changeLanguage('cs');

    expect(i18n.resolvedLanguage).toBe('cs');
    expect(i18n.getResource('cs', 'translation', 'orders.customers.title')).toBe('Zákazníci');
    expect(i18n.t('printops.nav.warehouse')).toBe('Sklad');
    expect(i18n.t('camera.defaultView')).toBe('Výchozí zobrazení kamery');
    expect(i18n.t('printers.localControlUnavailable')).toBe(
      'Místní ovládání není dostupné. Zapněte na tiskárně režim Developer LAN a zkontrolujte IP adresu a přístupový kód.',
    );
    expect(window.localStorage.setItem).toHaveBeenCalledWith('bambutrack_language', 'cs');
  });

  it('offers Czech in the language picker', () => {
    render(<LanguagePicker />);

    const select = screen.getByRole('combobox', { name: 'Language' });
    const labels = Array.from(select.querySelectorAll('option')).map((option) => option.textContent);

    expect(labels).toHaveLength(13);
    expect(labels).toEqual(expect.arrayContaining(['Čeština', 'Deutsch', '日本語', 'Português (Brasil)']));
  });

  it('resolves a Czech regional preference to the supported Czech catalog', async () => {
    expect(resolveSupportedLanguage('cs-CZ')).toBe('cs');
    expect(resolveSupportedLanguage('cs')).toBe('cs');

    await i18n.changeLanguage('cs-CZ');

    expect(i18n.resolvedLanguage).toBe('cs');
    expect(i18n.t('nav.printers')).toBe('Tiskárny');
  });

  it('phrases counts so Czech few and many read correctly', async () => {
    await i18n.changeLanguage('cs');

    expect(i18n.t('forecast.spoolCount', { count: 1 })).toBe('1 cívka');
    for (const count of [0, 2, 4, 5, 12]) {
      expect(i18n.t('forecast.spoolCount', { count })).toBe(`Cívky: ${count}`);
    }

    await i18n.changeLanguage('en');
  });

  it('fills Czech few and many from _other and leaves two-form languages alone', () => {
    const filled = withPluralForms({ n_one: 'jeden', n_other: 'položky: {{count}}' }, 'cs') as Record<string, string>;

    expect(filled.n_few).toBe('položky: {{count}}');
    expect(filled.n_many).toBe('položky: {{count}}');
    expect(withPluralForms(cs, 'cs')).not.toBe(cs);
    expect(withPluralForms(en, 'en')).toBe(en);
  });
});

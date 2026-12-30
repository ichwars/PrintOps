import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import i18n, { localeBackend, withPluralForms } from '../../i18n';
import de from '../../i18n/locales/de';
import en from '../../i18n/locales/en';

const source = fs.readFileSync(
  path.resolve(process.cwd(), 'src/i18n/index.ts'),
  'utf8',
);

function read(language: string) {
  return new Promise<{ error: unknown; data: unknown }>((resolve) => {
    localeBackend.read?.(language, 'translation', (error, data) => resolve({ error, data }));
  });
}

describe('lazy locale loading', () => {
  it('bundles English for startup while loading the other catalogs on demand', () => {
    expect(source.match(/^import .+ from ['"]\.\/locales\/.+$/gm)).toEqual(["import en from './locales/en';"]);
    expect(source).toMatch(/import\(['"]\.\/locales\/de['"]\)/);
    expect(source).toMatch(/import\(['"]\.\/locales\/cs['"]\)/);
    expect(i18n.getResourceBundle('en', 'translation')).toHaveProperty('nav');
  });

  it('fills the plural forms a Czech catalog does not carry from its _other value', async () => {
    const { error, data } = await read('cs');

    expect(error).toBeNull();
    const catalog = data as { pipelineRuns: Record<string, string> };
    expect(catalog.pipelineRuns.totalCount_one).toBe('{{n}} běh');
    expect(catalog.pipelineRuns.totalCount_other).toBe('Běhy: {{n}}');
    expect(catalog.pipelineRuns.totalCount_few).toBe(catalog.pipelineRuns.totalCount_other);
    expect(catalog.pipelineRuns.totalCount_many).toBe(catalog.pipelineRuns.totalCount_other);
  });

  it('counts in Czech read in Czech for 2-4 and 5+ instead of falling back to English', async () => {
    await i18n.changeLanguage('cs');

    for (const count of [2, 3, 4, 5, 11, 21, 1.5]) {
      expect(i18n.t('pipelineRuns.totalCount', { count, n: count })).toBe(`Běhy: ${count}`);
    }
    expect(i18n.t('pipelineRuns.totalCount', { count: 1, n: 1 })).toBe('1 běh');

    await i18n.changeLanguage('en');
  });

  it('fills only the plural forms a language lacks', () => {
    const filled = withPluralForms({ a: { n_one: 'one', n_other: 'other', n_few: 'few', plain: 'x' } }, 'cs');

    expect(filled).toEqual({ a: { n_one: 'one', n_other: 'other', n_few: 'few', n_many: 'other', plain: 'x' } });
    // English and German have no other forms: the catalog is handed over as it is.
    expect(withPluralForms(de, 'de')).toBe(de);
    expect(withPluralForms(en, 'en')).toBe(en);
  });
});

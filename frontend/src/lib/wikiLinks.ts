/** Base of the public PrintOps wiki; every in-app documentation link builds on it. */
export const WIKI_BASE = 'https://www.printops.eu/';

export function wikiUrl(language: string | undefined, article: string): string {
  const locale = language?.toLowerCase().split('-')[0] === 'de' ? 'de' : 'en';
  return WIKI_BASE + locale + '/wiki/' + article;
}

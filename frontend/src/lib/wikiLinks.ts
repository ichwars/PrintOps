export function wikiUrl(language: string | undefined, article: string): string {
  const locale = language?.toLowerCase().split('-')[0] === 'de' ? 'de' : 'en';
  return 'https://printops.mysyslab.de/' + locale + '/wiki/' + article;
}

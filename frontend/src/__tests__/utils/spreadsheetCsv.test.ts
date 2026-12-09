import { describe, expect, it } from 'vitest';
import { formatSpreadsheetCsvCell } from '../../utils/spreadsheetCsv';

describe('formatSpreadsheetCsvCell', () => {
  it.each(['=1+2', '+123', '-123', '@label', '\ttext', '\rtext'])(
    'preserves spreadsheet-sensitive strings as text',
    (value) => expect(formatSpreadsheetCsvCell(value)).toBe(`"'${value}"`),
  );

  it('quotes CSV punctuation and preserves numeric values', () => {
    expect(formatSpreadsheetCsvCell('comma, "quote"')).toBe('"comma, ""quote"""');
    expect(formatSpreadsheetCsvCell(-12)).toBe('"-12"');
  });
});

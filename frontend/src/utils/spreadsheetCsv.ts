/** Format a literal CSV cell without turning user-entered text into a spreadsheet formula. */
export function formatSpreadsheetCsvCell(value: string | number): string {
  const text = typeof value === 'string' && /^[=+@\t\r-]/.test(value) ? `'${value}` : String(value);
  return `"${text.replace(/"/g, '""')}"`;
}

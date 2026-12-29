/**
 * Password managers must not fill settings fields (#707).
 *
 * Bitwarden took the SMTP password box for a login and filled in the PrintOps
 * user name and password on page load; the settings save themselves, so the
 * stored secret was overwritten each time the page opened. Every password box
 * now says what it is: a login field (an `autoComplete` a password manager
 * should fill) or a secret that is not a login (`{...NO_AUTOFILL_SECRET}`).
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { NO_AUTOFILL, NO_AUTOFILL_SECRET } from '../../utils/noAutofill';

const SRC = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
// `loginAutoComplete` is LoginPage's PasswordField prop (#700), typed to the
// two login values, so TypeScript holds every caller to them.
const LOGIN_AUTOCOMPLETE =
  /autoComplete="(current-password|new-password|one-time-code)"|autoComplete=\{loginAutoComplete\}/;
const PASSWORD_TYPE = /type=("password"|\{[^}]*'password'\})/;

function sourceFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return name === '__tests__' ? [] : sourceFiles(path);
    return path.endsWith('.tsx') ? [path] : [];
  });
}

/** The `<TextField …/>` and `<input …/>` elements of a file that take a password. */
function passwordInputs(text: string): string[] {
  const found: string[] = [];
  for (let start = text.indexOf('<'); start !== -1; start = text.indexOf('<', start + 1)) {
    const tag = ['<TextField', '<input'].find((candidate) => text.startsWith(candidate, start));
    if (!tag || !/^[\s>/]?$/.test(text[start + tag.length] ?? '')) continue;
    // An element ends at its own `/>`, not at one inside a prop value such as
    // `label={<><code /></>}`, so braces are tracked while scanning.
    let depth = 0;
    let end = -1;
    for (let at = start + tag.length; at < text.length - 1; at += 1) {
      const char = text[at];
      if (char === '{') depth += 1;
      else if (char === '}') depth = Math.max(0, depth - 1);
      else if (char === '/' && text[at + 1] === '>' && depth === 0) {
        end = at + 2;
        break;
      }
    }
    if (end === -1) continue;
    const element = text.slice(start, end);
    if (PASSWORD_TYPE.test(element)) found.push(element);
    start = end - 1;
  }
  return found;
}

describe('password boxes and password managers', () => {
  it('every password box is either a login field or ignored by password managers', () => {
    const undeclared: string[] = [];
    let checked = 0;
    for (const file of sourceFiles(SRC)) {
      for (const element of passwordInputs(readFileSync(file, 'utf8'))) {
        checked += 1;
        if (element.includes('{...NO_AUTOFILL_SECRET}') || LOGIN_AUTOCOMPLETE.test(element)) continue;
        undeclared.push(`${relative(SRC, file)}: ${element.replace(/\s+/g, ' ').slice(0, 90)}`);
      }
    }
    expect(checked).toBeGreaterThan(20);
    expect(undeclared).toEqual([]);
  });

  it('a settings secret is not filled in on page load', () => {
    const marker = (name: string) => new RegExp(`\\{\\.\\.\\.${name}\\}`);
    const settings = readFileSync(join(SRC, 'components', 'EmailSettings.tsx'), 'utf8');
    // The SMTP user name and the SMTP password of the mail server.
    const fields = ['value={smtpSettings.smtp_username', 'value={smtpSettings.smtp_password'].map((value) => {
      const at = settings.indexOf(value);
      return settings.slice(settings.lastIndexOf('<TextField', at), at);
    });
    expect(marker('NO_AUTOFILL').test(fields[0])).toBe(true);
    expect(marker('NO_AUTOFILL_SECRET').test(fields[1])).toBe(true);
    expect(NO_AUTOFILL).toMatchObject({
      autoComplete: 'off',
      'data-1p-ignore': 'true',
      'data-bwignore': 'true',
      'data-lpignore': 'true',
      'data-form-type': 'other',
    });
    // Chrome fills a saved login into a password box unless it is a new one.
    expect(NO_AUTOFILL_SECRET).toEqual({ ...NO_AUTOFILL, autoComplete: 'new-password' });
  });
});

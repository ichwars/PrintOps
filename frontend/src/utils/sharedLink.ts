/**
 * Entry points for MakerWorld links besides the paste field (#738).
 *
 * Two paths lead into the normal resolve/import flow:
 *   - the deep link ``/makerworld?url=<encoded link>``
 *   - the PWA share target ``/makerworld/share?title=…&text=…&url=…``
 *
 * Everything here is a *gate*, not a resolver. A link that passes still goes
 * through ``POST /makerworld/resolve``, which validates host and path again.
 * The client-side check exists so a shared foreign URL is never opened, never
 * handed to the API and never shown as a model — it is reported as invalid.
 */

export const MAKERWORLD_LINK_PARAM = 'url';
export const MAKERWORLD_DEEP_LINK_PATH = '/makerworld';
export const MAKERWORLD_SHARE_PATH = '/makerworld/share';

const MAKERWORLD_HOST = 'makerworld.com';
// Same shape the backend accepts (backend/app/services/makerworld.py,
// ``_MODEL_ID_RE``): a /models/<id> segment, with the locale and slug
// segments MakerWorld puts around it.
const MODEL_PATH_RE = /\/models\/(\d+)/;

// MakerWorld links as they appear inside share-sheet text. The scheme is
// optional because the backend accepts bare ``makerworld.com/...`` too.
const LINK_IN_TEXT_RE = /(?:https?:\/\/)?(?:[\w-]+\.)*makerworld\.com\/[^\s<>"']+/i;

const SCHEME_RE = /^[a-z][a-z0-9+.-]*:/i;

/**
 * Return the normalized MakerWorld model URL for ``raw``, or ``null`` when it
 * is not one. Accepted forms mirror the backend parser:
 *
 *   - ``https://makerworld.com/en/models/1400373``
 *   - ``https://makerworld.com/en/models/1400373-slug#profileId-1452154``
 *   - ``makerworld.com/models/1400373`` (scheme optional)
 *
 * Foreign hosts, other schemes (``javascript:``, ``file:``, …) and URLs
 * without a ``/models/<id>`` segment are rejected.
 */
export function normalizeMakerworldLink(raw: string | null | undefined): string | null {
  if (typeof raw !== 'string') return null;
  const candidate = raw.trim();
  if (!candidate) return null;

  const withScheme = SCHEME_RE.test(candidate) ? candidate : `https://${candidate}`;
  let parsed: URL;
  try {
    parsed = new URL(withScheme);
  } catch {
    return null;
  }

  if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return null;

  const host = parsed.hostname.toLowerCase();
  if (host !== MAKERWORLD_HOST && !host.endsWith(`.${MAKERWORLD_HOST}`)) return null;

  if (!MODEL_PATH_RE.test(parsed.pathname)) return null;

  return parsed.href;
}

/** Build the deep link a share sheet or an external app can open. */
export function makerworldDeepLink(raw: string): string {
  return `${MAKERWORLD_DEEP_LINK_PATH}?${MAKERWORLD_LINK_PARAM}=${encodeURIComponent(raw)}`;
}

/**
 * Pick the link out of a share-target query. Browsers fill ``url`` when a link
 * is shared and put it into ``text`` for other targets, so both are read.
 * A foreign ``url`` parameter is returned as-is so the page can report it as
 * invalid instead of silently dropping the share.
 */
export function sharedMakerworldLinkCandidate(params: URLSearchParams): string | null {
  const direct = params.get(MAKERWORLD_LINK_PARAM);
  if (direct !== null && direct.trim()) return direct.trim();

  for (const key of ['text', 'title']) {
    const value = params.get(key);
    if (!value) continue;
    const match = LINK_IN_TEXT_RE.exec(value);
    if (match) return match[0];
  }

  return null;
}

/**
 * Target of the share-target route. Always points at the MakerWorld page and
 * carries the raw candidate (empty when the share held no link); the page
 * validates it, so invalid shares end in a visible error instead of a
 * redirect to an arbitrary host.
 */
export function makerworldDeepLinkFromShareParams(params: URLSearchParams): string {
  return makerworldDeepLink(sharedMakerworldLinkCandidate(params) ?? '');
}

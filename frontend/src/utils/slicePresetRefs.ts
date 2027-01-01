/**
 * Preset references as the flat strings an HTML `<select>` holds.
 *
 * The value space is `<source>:<id>` so the same preset name can live in
 * several tiers without colliding; anything unrecognised decodes to `null`
 * instead of a half-built reference.
 */

import type { PresetRef, PresetSource } from '../api/client';

const SOURCES: PresetSource[] = ['orca_cloud', 'cloud', 'local', 'standard'];

export function toRefValue(ref: PresetRef | null): string {
  return ref ? `${ref.source}:${ref.id}` : '';
}

export function fromRefValue(raw: string): PresetRef | null {
  if (!raw) return null;
  const idx = raw.indexOf(':');
  if (idx < 0) return null;
  const source = raw.slice(0, idx) as PresetSource;
  const id = raw.slice(idx + 1);
  if (!SOURCES.includes(source) || id === '') return null;
  return { source, id };
}

const SLICER_DEFAULT_COLOUR = '#00AE42';

export function hasFilamentColour(value?: string): boolean {
  return /^#[0-9A-Fa-f]{6}(?:[0-9A-Fa-f]{2})?$/.test(value ?? '');
}

export function colourInputValue(value?: string): string {
  return hasFilamentColour(value) ? (value as string).slice(0, 7).toUpperCase() : SLICER_DEFAULT_COLOUR;
}

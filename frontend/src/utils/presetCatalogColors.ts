import type { ColorCatalogEntry } from '../api/client';

export function catalogColorsForPreset(
  catalog: ColorCatalogEntry[],
  fullName: string,
  brand: string,
): ColorCatalogEntry[] {
  const material = fullName
    .replace(/^(Bambu\s*(Lab)?|eSUN|Polymaker|Overture|Sunlu|Hatchbox)\s*/i, '')
    .trim()
    .toLowerCase();
  const maker = brand.trim().toLowerCase();
  const fromBrand = catalog.filter((entry) => {
    const manufacturer = entry.manufacturer.trim().toLowerCase();
    return !maker || manufacturer.includes(maker) || maker.includes(manufacturer);
  });
  const entryMaterial = (entry: ColorCatalogEntry) => entry.material?.trim().toLowerCase() ?? '';
  const hasExact = fromBrand.some((entry) => entryMaterial(entry) === material && material !== '');
  const matching = new Map<string, ColorCatalogEntry>();
  for (const entry of fromBrand) {
    const variant = entryMaterial(entry);
    if (variant && (hasExact ? variant !== material : !variant.includes(material) && !material.includes(variant))) continue;
    const name = entry.color_name.trim().toLowerCase();
    const previous = matching.get(name);
    if (!previous || (previous.is_default && !entry.is_default)) {
      matching.set(name, entry);
    }
  }
  return [...matching.values()];
}

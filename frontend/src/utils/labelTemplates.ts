import type { SpoolLabelTemplate } from '../api/client';

export type ProjectLabelTemplate = Exclude<SpoolLabelTemplate, 'custom'>;

interface TemplateOption {
  value: ProjectLabelTemplate;
  i18nKey: string;
  fallbackLabel: string;
  fallbackHint: string;
}

export const LABEL_SHEET_CAPACITY: Partial<Record<SpoolLabelTemplate, number>> = { avery_l7160: 21, avery_5160: 30 };

export const LABEL_TEMPLATE_OPTIONS: TemplateOption[] = [
  {
    value: 'ams_holder_74x33',
    i18nKey: 'amsHolderSmall',
    fallbackLabel: 'AMS holder — small (74 × 33 mm)',
    fallbackHint: 'Single label per page; matches the printable label from MakerWorld model 752566 (AMS Filament Label Holder).',
  },
  {
    value: 'ams_holder_75x55',
    i18nKey: 'amsHolderLarge',
    fallbackLabel: 'AMS holder — large (75 × 55 mm)',
    fallbackHint: 'Single label per page; fits the cardstock-insert variant of the AMS Filament Label Holder. Roomy enough for swatch, brand, material, ID, and QR code.',
  },
  {
    value: 'box_40x30',
    i18nKey: 'box40x30',
    fallbackLabel: 'Box label (40 × 30 mm)',
    fallbackHint: 'Single label per page; common DK/Brother roll size, good for filament-bag and storage-bin labels.',
  },
  {
    value: 'box_62x29',
    i18nKey: 'box',
    fallbackLabel: 'Box label (62 × 29 mm)',
    fallbackHint: 'Single label per page; the size of Brother DK-11209 labels.',
  },
  {
    value: 'dymo_11352',
    i18nKey: 'dymo11352',
    fallbackLabel: 'DYMO 11352 return address label (54 × 25 mm)',
    fallbackHint: 'Single label per page; DYMO return address labels. Print the PDF through the DYMO driver with the 11352 label selected.',
  },
  {
    value: 'dymo_99012',
    i18nKey: 'dymo99012',
    fallbackLabel: 'DYMO 99012 / 99013 large address label (89 × 36 mm)',
    fallbackHint: 'Single label per page; DYMO large address labels, white or transparent. Print the PDF through the DYMO driver with the 99012 label selected.',
  },
  {
    value: 'avery_l7160',
    i18nKey: 'averyL7160',
    fallbackLabel: 'Avery L7160 — A4 sheet (38.1 × 63.5 mm × 21)',
    fallbackHint: 'EU sheet stock; 21 labels per A4 page.',
  },
  {
    value: 'avery_5160',
    i18nKey: 'avery5160',
    fallbackLabel: 'Avery 5160 — US Letter sheet (25.4 × 66.7 mm × 30)',
    fallbackHint: 'US sheet stock; 30 labels per Letter page.',
  },
];

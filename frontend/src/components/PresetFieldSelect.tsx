import { useQuery } from '@tanstack/react-query';

import { api, type FieldDefinition } from '../api/client';
import { Select } from './ui';

const materialValues = {
  // Bambu Studio PrintConfig.cpp at 2273faba1db5df289d62bb06884547c632bb9768.
  bambu_studio: [
    'PLA', 'ABS', 'ASA', 'ASA-CF', 'PETG', 'PCTG', 'TPU', 'TPU-AMS', 'PC', 'PA',
    'PA-CF', 'PA-GF', 'PA6-CF', 'PLA-CF', 'PET-CF', 'PETG-CF', 'PVA', 'HIPS',
    'PLA-AERO', 'PPS', 'PPS-CF', 'PPA-CF', 'PPA-GF', 'ABS-GF', 'ASA-AERO', 'PE',
    'PP', 'EVA', 'PHA', 'BVOH', 'PE-CF', 'PP-CF', 'PP-GF',
  ],
  // OrcaSlicer v2.4.2, MaterialType::all() in MaterialType.cpp.
  orcaslicer: [
    'ABS', 'ABS-CF', 'ABS-GF', 'ASA', 'ASA-CF', 'ASA-GF', 'ASA-AERO', 'BVOH',
    'CoPE', 'EVA', 'FLEX', 'HIPS', 'PA', 'PA-CF', 'PA-GF', 'PA6', 'PA6-CF',
    'PA6-GF', 'PA11', 'PA11-CF', 'PA11-GF', 'PA12', 'PA12-CF', 'PA12-GF',
    'PAHT', 'PAHT-CF', 'PAHT-GF', 'PC', 'PC-ABS', 'PC-CF', 'PC-PBT', 'PCL',
    'PCTG', 'PE', 'PE-CF', 'PE-GF', 'PEI-1010', 'PEI-1010-CF', 'PEI-1010-GF',
    'PEI-9085', 'PEI-9085-CF', 'PEI-9085-GF', 'PEEK', 'PEEK-CF', 'PEEK-GF',
    'PEKK', 'PEKK-CF', 'PES', 'PET', 'PET-CF', 'PET-GF', 'PETG', 'PETG-CF',
    'PETG-GF', 'PHA', 'PI', 'PLA', 'PLA-AERO', 'PLA-CF', 'POM', 'PP', 'PP-CF',
    'PP-GF', 'PPA-CF', 'PPA-GF', 'PPS', 'PPS-CF', 'PPSU', 'PSU', 'PVA', 'PVB',
    'PVDF', 'SBS', 'TPI', 'TPU',
  ],
};

const materialOptions = {
  bambu_studio: materialValues.bambu_studio.map(value => ({ value, label: value })),
  orcaslicer: materialValues.orcaslicer.map(value => ({ value, label: value })),
};

interface PresetFieldSelectProps {
  field: FieldDefinition;
  value: string;
  placeholder: string;
  controlClassName: string;
  onValueChange: (value: string) => void;
}

export function PresetFieldSelect({
  field, value, placeholder, controlClassName, onValueChange,
}: PresetFieldSelectProps) {
  const isMaterialType = field.key === 'filament_type';
  const { data: flags, isPending } = useQuery({
    queryKey: ['settings', 'ui-flags'],
    queryFn: api.getUiFlags,
    enabled: isMaterialType,
  });
  const slicer = flags?.preferred_slicer === 'orcaslicer' ? 'orcaslicer' : 'bambu_studio';
  const options = isMaterialType ? materialOptions[slicer] : field.options ?? [];
  const visibleOptions = [{ value: '', label: placeholder }, ...options];
  // Retain a preset's explicit value even if neither slicer lists it.
  if (isMaterialType && value && !options.some(option => option.value === value)) {
    visibleOptions.splice(1, 0, { value, label: value });
  }

  return (
    <Select
      ariaLabel={field.label}
      value={value}
      options={visibleOptions}
      disabled={isMaterialType && isPending}
      controlClassName={controlClassName}
      onValueChange={next => { if (!isMaterialType || next !== value) onValueChange(next); }}
    />
  );
}

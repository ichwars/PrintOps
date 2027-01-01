import { useTranslation } from 'react-i18next';

import { Checkbox } from './ui';
import { NumberField } from './ui/NumberField';

interface SliceLayoutPassesProps {
  autoOrient: boolean;
  onAutoOrientChange: (value: boolean) => void;
  autoArrange: boolean;
  onAutoArrangeChange: (value: boolean) => void;
  /** Copies drive the arrangement, so the switch is held while copies are set. */
  copiesActive: boolean;
  canCopy: boolean;
  copiesText: string;
  onCopiesTextChange: (value: string) => void;
  /** Restored on blur so a half-typed number cannot stick. */
  copies: number;
  sliceAllPlates: boolean;
  disabled: boolean;
}

/**
 * The three layout passes the slicer runs on the geometry (#2548).
 *
 * They are not disabled in embedded mode: these are CLI actions on the geometry,
 * so they work regardless of where the print config comes from.
 */
export function SliceLayoutPasses({
  autoOrient,
  onAutoOrientChange,
  autoArrange,
  onAutoArrangeChange,
  copiesActive,
  canCopy,
  copiesText,
  onCopiesTextChange,
  copies,
  sliceAllPlates,
  disabled,
}: SliceLayoutPassesProps) {
  const { t } = useTranslation();

  return (
    <div className="flex flex-col gap-2">
      <Checkbox
        checked={autoOrient}
        onCheckedChange={onAutoOrientChange}
        disabled={disabled}
        label={(
          <span>
            {t('slice.autoOrient')}
            <span className="block text-xs text-bambu-gray/70">{t('slice.autoOrientHint')}</span>
          </span>
        )}
      />
      <Checkbox
        checked={autoArrange || copiesActive}
        onCheckedChange={onAutoArrangeChange}
        disabled={disabled || copiesActive}
        label={(
          <span>
            {t('slice.autoArrange')}
            <span className="block text-xs text-bambu-gray/70">{t('slice.autoArrangeHint')}</span>
          </span>
        )}
      />
      {canCopy && (
        <label className="flex items-start gap-2 text-sm text-bambu-gray select-none">
          <NumberField
            min={1}
            max={100}
            step={1}
            value={copiesText}
            onValueChange={onCopiesTextChange}
            onBlur={() => onCopiesTextChange(String(copies))}
            disabled={disabled || sliceAllPlates}
            className="w-16 px-2 py-0.5 rounded bg-bambu-dark border border-bambu-dark-tertiary text-white text-sm disabled:opacity-50"
          />
          <span>
            {t('slice.copies')}
            <span className="block text-xs text-bambu-gray/70">{t('slice.copiesHint')}</span>
          </span>
        </label>
      )}
    </div>
  );
}

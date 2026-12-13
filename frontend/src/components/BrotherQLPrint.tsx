import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { Printer } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import type { BrotherQLResult, BrotherQLSettings } from '../api/client/brother-ql';
import { useToast } from '../contexts/ToastContext';
import { Button } from './Button';
import { NumberField } from './ui';

export function BrotherQLPrint({ printer, count, onPrint, disabled = false, test = false }: {
  printer: BrotherQLSettings;
  count: number;
  onPrint: (length?: number) => Promise<BrotherQLResult>;
  disabled?: boolean;
  test?: boolean;
}) {
  const { t } = useTranslation();
  const { showToast } = useToast();
  const [length, setLength] = useState(String(printer.length_mm));
  const continuous = printer.media === 'DK-22223';
  const cut = Number(length);
  const validLength = !continuous || (Number.isInteger(cut) &&
    cut >= printer.min_length_mm && cut <= printer.max_length_mm);
  const print = useMutation({
    mutationFn: onPrint,
    retry: false,
    onSuccess: ({ submitted, confirmed }) => {
      if (submitted === confirmed) {
        showToast(t('inventory.labels.brotherQL.confirmed', { confirmed }), 'success');
      } else {
        showToast(t('inventory.labels.brotherQL.sent', { submitted, confirmed }), 'info');
      }
    },
    onError: (error) => {
      const key = error.message === 'wrong_media' ? 'wrongMedia' :
        error.message === 'wrong_model' ? 'wrongModel' :
        error.message === 'busy' ? 'busy' : 'error';
      showToast(t(`inventory.labels.brotherQL.${key}`), 'error');
    },
  });
  const button = test ? t('inventory.labels.brotherQL.test') : t('inventory.labels.brotherQL.print');

  return (
    <div className="space-y-2">
      <p className="text-sm text-table-secondary">
        {printer.model} · {printer.media} · {printer.width_mm}
        {continuous ? ' mm' : ` × ${printer.length_mm} mm`}
      </p>
      {continuous && (
        <NumberField
          label={t('inventory.labels.brotherQL.length')}
          value={length}
          onValueChange={setLength}
          min={printer.min_length_mm}
          max={printer.max_length_mm}
          step={1}
          suffix="mm"
          disabled={disabled || print.isPending}
          error={validLength ? undefined : t('inventory.labels.brotherQL.lengthRange', {
            min: printer.min_length_mm,
            max: printer.max_length_mm,
          })}
        />
      )}
      <Button
        variant="secondary"
        disabled={disabled || print.isPending || count < 1 || count > printer.max_labels || !validLength}
        onClick={() => print.mutate(continuous ? cut : undefined)}
      >
        <Printer aria-hidden="true" className="mr-2 h-4 w-4" />
        {print.isPending ? t('inventory.labels.brotherQL.sending') : button}
      </Button>
      {count > printer.max_labels && (
        <p className="text-sm text-table-secondary">
          {t('inventory.labels.brotherQL.limit', { max: printer.max_labels })}
        </p>
      )}
    </div>
  );
}

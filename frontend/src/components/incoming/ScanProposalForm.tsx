import { useTranslation } from 'react-i18next';

import type { IncomingScanProposal, ScannedField } from '../../api/incomingDocuments';
import {
  SCAN_FIELD_LABELS,
  SCAN_VALUE_KEYS,
  type ScanFieldKey,
  type ScanFormValues,
} from '../../lib/scanProposal';
import { Button } from '../Button';
import { dashboardStyles } from '../dashboardStyles';
import { TextField } from '../ui';

/** The four fields a scan proposes, in the order the intake shows them. */
const FIELD_ORDER: ScanFieldKey[] = ['supplier', 'date', 'amount', 'invoice_number'];

const FIELD_PLACEHOLDERS: Record<ScanFieldKey, string> = {
  supplier: '',
  date: 'YYYY-MM-DD',
  amount: '0.00',
  invoice_number: '',
};

function fieldOf(proposal: IncomingScanProposal | null, key: ScanFieldKey): ScannedField | undefined {
  return proposal?.fields.find((field) => field.key === key);
}

interface Props {
  proposal: IncomingScanProposal | null;
  values: ScanFormValues;
  busy?: boolean;
  disabled?: boolean;
  changed: (values: ScanFormValues) => void;
  onConfirm: () => void;
}

/**
 * What the scan proposes, with the confidence and the line each value was read
 * from. The operator checks it against the picture, corrects what is wrong and
 * confirms — that confirmation is the only thing that records the fields.
 */
export function ScanProposalForm({ proposal, values, busy = false, disabled = false, changed, onConfirm }: Props) {
  const { t, i18n } = useTranslation();
  const text = (key: string) => t(`orders.runtimeDomain.incomingDocuments.${key}`);
  const percent = (confidence: number) =>
    new Intl.NumberFormat(i18n.language, { style: 'percent', maximumFractionDigits: 0 }).format(confidence);

  function update(formKey: keyof ScanFormValues, value: string) {
    const next: ScanFormValues = { ...values };
    next[formKey] = value;
    changed(next);
  }

  return (
    <section className="space-y-3" aria-label={text('scanProposalTitle')}>
      <h3 className={dashboardStyles.cardTitle}>{text('scanProposalTitle')}</h3>
      <p className="text-sm text-table-secondary">{text('scanProposalHint')}</p>

      <div className="grid gap-3 sm:grid-cols-2">
        {FIELD_ORDER.map((key) => {
          const field = fieldOf(proposal, key);
          const formKey = SCAN_VALUE_KEYS[key];
          return (
            <div key={key} className="space-y-1">
              <TextField
                label={text(SCAN_FIELD_LABELS[key])}
                placeholder={FIELD_PLACEHOLDERS[key]}
                value={values[formKey]}
                disabled={disabled}
                onValueChange={(value) => update(formKey, value)}
              />
              <p className="text-xs text-table-secondary">
                {field?.value === null || field === undefined
                  ? text('scanNotRead')
                  : `${text('scanConfidence')}: ${percent(field.confidence)}`}
              </p>
              {field && field.evidence.length > 0 && (
                <p className="text-xs text-table-secondary">
                  {text('scanEvidence')}: <span className="italic">{field.evidence.join(' · ')}</span>
                </p>
              )}
            </div>
          );
        })}
      </div>

      <Button loading={busy} disabled={disabled || busy} onClick={onConfirm}>
        {text('scanConfirm')}
      </Button>
    </section>
  );
}

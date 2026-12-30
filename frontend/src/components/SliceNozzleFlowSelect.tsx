import { useTranslation } from 'react-i18next';
import { NativeSelect } from './ui/NativeSelect';
import { NOZZLE_FLOWS, type NozzleFlowName } from '../utils/sliceNozzleFlow';

const LABELS: Record<NozzleFlowName, string> = {
  Standard: 'slice.nozzleFlow.standard',
  'High Flow': 'slice.nozzleFlow.highFlow',
  'E3D High Flow': 'slice.nozzleFlow.e3dHighFlow',
};

interface SliceNozzleFlowSelectProps {
  flows: NozzleFlowName[];
  extruders: number;
  /** The flows are the user's pick, so no printer hint is shown. */
  picked: boolean;
  fromPrinterName: string | null;
  disabled: boolean;
  onPick: (flows: NozzleFlowName[]) => void;
}

/** The nozzle flow per extruder, with the printer the shown flow comes from. */
export function SliceNozzleFlowSelect({
  flows,
  extruders,
  picked,
  fromPrinterName,
  disabled,
  onPick,
}: SliceNozzleFlowSelectProps) {
  const { t } = useTranslation();
  const side = (index: number) => (index === 0 ? t('slice.nozzleFlow.left') : t('slice.nozzleFlow.right'));
  return (
    <div className="block" data-testid="slice-nozzle-flow">
      <div className="text-xs text-bambu-gray mb-1">{t('slice.nozzleFlow.label')}</div>
      <div className="flex flex-wrap gap-2">
        {flows.map((flow, index) => (
          <label key={index} className="flex flex-1 min-w-[10rem] items-center gap-2 text-sm text-bambu-gray">
            {extruders === 2 && <span className="shrink-0">{side(index)}</span>}
            <NativeSelect
              value={flow}
              aria-label={extruders === 2 ? `${t('slice.nozzleFlow.label')}: ${side(index)}` : t('slice.nozzleFlow.label')}
              onChange={(e) => {
                const next = [...flows];
                next[index] = e.target.value as NozzleFlowName;
                onPick(next);
              }}
              disabled={disabled}
              className="w-full px-3 py-2 rounded-md bg-bambu-dark border border-bambu-dark-tertiary text-white text-sm focus:outline-none focus:border-bambu-gray disabled:opacity-50"
            >
              {NOZZLE_FLOWS.map((name) => (
                <option key={name} value={name}>{t(LABELS[name])}</option>
              ))}
            </NativeSelect>
          </label>
        ))}
      </div>
      {!picked && (
        <p className="text-xs text-bambu-gray/70 mt-1">
          {fromPrinterName
            ? t('slice.nozzleFlow.fromPrinter', { name: fromPrinterName })
            : t('slice.nozzleFlow.unknown')}
        </p>
      )}
    </div>
  );
}

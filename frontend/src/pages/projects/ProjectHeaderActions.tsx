import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Download, Edit3, Tag } from 'lucide-react';

import { api, type SpoolLabelTemplate } from '../../api/client';
import type { ProjectLabelOptions } from '../../api/client/business-projects';
import { brotherQLApi, type BrotherQLSettings } from '../../api/client/brother-ql';
import { BrotherQLPrint } from '../../components/BrotherQLPrint';
import { Button } from '../../components/Button';
import { LabelSheetLayoutEditor } from '../../components/LabelSheetLayoutEditor';
import { Modal, NumberField, Select } from '../../components/ui';
import { useToast } from '../../contexts/ToastContext';
import { downloadBlob } from '../../utils/clipboard';
import { DEFAULT_SHEET_DRAFT, parseSheetDraft } from '../../utils/labelSheetLayout';
import { LABEL_SHEET_CAPACITY, LABEL_TEMPLATE_OPTIONS } from '../../utils/labelTemplates';

const MAX_LABEL_COPIES = 500;

export function ProjectHeaderActions({ projectId, canRead, canEdit, brotherQL, onExport, onEdit }: {
  projectId: number;
  canRead: boolean;
  canEdit: boolean;
  brotherQL?: BrotherQLSettings | null;
  onExport: () => void;
  onEdit: () => void;
}) {
  const { t } = useTranslation();
  const { showToast } = useToast();
  const [labelOpen, setLabelOpen] = useState(false);
  const [template, setTemplate] = useState<SpoolLabelTemplate>('box_40x30');
  const [copies, setCopies] = useState('1');
  const [start, setStart] = useState('1');
  const [sheetDraft, setSheetDraft] = useState(DEFAULT_SHEET_DRAFT);
  const copyCount = Number(copies);
  const validCopies = Number.isInteger(copyCount) && copyCount >= 1 && copyCount <= MAX_LABEL_COPIES;
  const position = Number(start);
  const sheetLayout = template === 'custom' ? parseSheetDraft(sheetDraft) : null;
  const capacity = sheetLayout ? sheetLayout.cols * sheetLayout.rows : LABEL_SHEET_CAPACITY[template];
  const validPosition = !capacity || (Number.isInteger(position) && position >= 1 && position <= capacity);
  const label = useMutation({
    mutationFn: (options: ProjectLabelOptions) => api.downloadProjectLabel(projectId, options),
    onSuccess: (pdf, options) => {
      downloadBlob(pdf, `printops-project-label-${projectId}-${options.template}.pdf`);
      setLabelOpen(false);
    },
    onError: (error) => showToast(t('inventory.labels.error', { msg: error.message }), 'error'),
  });
  const downloadLabel = () => {
    const options = { copies: copyCount, start_position: capacity ? position : 1 };
    if (template !== 'custom') {
      label.mutate({ ...options, template });
    } else if (sheetLayout) {
      label.mutate({ ...options, template, layout: sheetLayout });
    }
  };
  const canDownload = canRead && validCopies && validPosition && (template !== 'custom' || sheetLayout !== null);
  const denied = canRead ? undefined : t('projectDetail.noExportPermission');
  const closeLabel = () => {
    if (!label.isPending) setLabelOpen(false);
  };

  return (
    <div className="flex flex-wrap gap-2">
      <Button variant="secondary" onClick={onExport} disabled={!canRead} title={denied ?? t('projectDetail.exportProject')}>
        <Download className="mr-2 h-4 w-4" />
        {t('projectDetail.export')}
      </Button>
      <Button variant="secondary" onClick={() => setLabelOpen(true)} disabled={!canRead} title={denied}>
        <Tag className="mr-2 h-4 w-4" />
        {t('projectDetail.label')}
      </Button>
      <Button onClick={onEdit} disabled={!canEdit} title={canEdit ? undefined : t('projectDetail.noEditPermission')}>
        <Edit3 className="mr-2 h-4 w-4" />
        {t('common.edit')}
      </Button>
      <Modal
        open={labelOpen}
        onClose={closeLabel}
        closeDisabled={label.isPending}
        closeLabel={t('common.close')}
        className={template === 'custom' ? 'max-w-3xl' : 'max-w-md'}
        title={t('projectDetail.label')}
        footer={
          <>
            <Button variant="secondary" disabled={label.isPending} onClick={closeLabel}>
              {t('common.cancel')}
            </Button>
            <Button disabled={!canDownload || label.isPending} onClick={downloadLabel}>
              {t('projectDetail.downloadLabelPdf')}
            </Button>
          </>
        }
      >
        <div className="space-y-3">
          <Select
            label={t('inventory.labels.template')}
            value={template}
            onValueChange={(selected: SpoolLabelTemplate) => { setTemplate(selected); setStart('1'); }}
            disabled={label.isPending}
            options={[
              ...LABEL_TEMPLATE_OPTIONS.map(({ value, i18nKey, fallbackLabel }) => ({
                value, label: t(`inventory.labels.templates.${i18nKey}.label`, fallbackLabel),
              })),
              { value: 'custom', label: t('inventory.labels.custom.option') },
            ]}
          />
          <NumberField
            label={t('projectDetail.labelCopies')}
            value={copies}
            onValueChange={setCopies}
            min={1}
            max={MAX_LABEL_COPIES}
            step={1}
            disabled={label.isPending}
            error={validCopies ? undefined : t('inventory.labels.startPositionError', { max: MAX_LABEL_COPIES })}
          />
          {template !== 'custom' && capacity && (
            <NumberField
              label={t('inventory.labels.startPosition')}
              value={start}
              onValueChange={setStart}
              min={1}
              max={capacity}
              step={1}
              disabled={label.isPending}
              helperText={t('inventory.labels.startPositionHint', { max: capacity })}
              error={validPosition ? undefined : t('inventory.labels.startPositionError', { max: capacity })}
            />
          )}
          {template === 'custom' && (
            <LabelSheetLayoutEditor
              draft={sheetDraft}
              onChange={setSheetDraft}
              layout={sheetLayout}
              labelCount={validCopies ? copyCount : 0}
              printing={label.isPending || !canRead}
              showSavedTemplates={false}
              startPosition={{ value: start, onChange: setStart }}
            />
          )}
          {labelOpen && canRead && canEdit && brotherQL && (
            <section aria-label={t('inventory.labels.brotherQL.title')} className="rounded-lg border border-bambu-dark-tertiary p-3">
              <BrotherQLPrint
                printer={brotherQL}
                count={validCopies ? copyCount : 0}
                onPrint={(length) => brotherQLApi.printProject(projectId, copyCount, length)}
                disabled={label.isPending}
              />
            </section>
          )}
        </div>
      </Modal>
    </div>
  );
}

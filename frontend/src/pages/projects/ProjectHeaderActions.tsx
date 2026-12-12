import { useState } from 'react';
import { useMutation } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Download, Edit3, Tag } from 'lucide-react';

import { api } from '../../api/client';
import { Button } from '../../components/Button';
import { Modal, Select } from '../../components/ui';
import { useToast } from '../../contexts/ToastContext';
import { downloadBlob } from '../../utils/clipboard';
import { LABEL_TEMPLATE_OPTIONS, type ProjectLabelTemplate } from '../../utils/labelTemplates';

export function ProjectHeaderActions({ projectId, canRead, canEdit, onExport, onEdit }: {
  projectId: number;
  canRead: boolean;
  canEdit: boolean;
  onExport: () => void;
  onEdit: () => void;
}) {
  const { t } = useTranslation();
  const { showToast } = useToast();
  const [labelOpen, setLabelOpen] = useState(false);
  const [template, setTemplate] = useState<ProjectLabelTemplate>('box_40x30');
  const label = useMutation({
    mutationFn: (selected: ProjectLabelTemplate) => api.downloadProjectLabel(projectId, selected),
    onSuccess: (pdf, selected) => {
      downloadBlob(pdf, `printops-project-label-${projectId}-${selected}.pdf`);
      setLabelOpen(false);
    },
    onError: (error) => showToast(t('inventory.labels.error', { msg: error.message }), 'error'),
  });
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
        className="max-w-md"
        title={t('projectDetail.label')}
        footer={
          <>
            <Button variant="secondary" disabled={label.isPending} onClick={closeLabel}>
              {t('common.cancel')}
            </Button>
            <Button disabled={!canRead || label.isPending} onClick={() => label.mutate(template)}>
              {t('projectDetail.downloadLabelPdf')}
            </Button>
          </>
        }
      >
        <Select
          label={t('inventory.labels.template')}
          value={template}
          onValueChange={setTemplate}
          disabled={label.isPending}
          options={LABEL_TEMPLATE_OPTIONS.map(({ value, i18nKey, fallbackLabel }) => ({
            value, label: t(`inventory.labels.templates.${i18nKey}.label`, fallbackLabel),
          }))}
        />
      </Modal>
    </div>
  );
}

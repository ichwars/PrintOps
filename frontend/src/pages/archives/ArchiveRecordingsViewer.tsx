import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { api, type Archive } from '../../api/client';
import { TimelapseViewer } from '../../components/TimelapseViewer';

export function ArchiveRecordingsViewer({ archive, onClose, onEdit }: {
  archive: Archive;
  onClose: () => void;
  onEdit: () => void;
}) {
  const { t } = useTranslation();
  const [layer, setLayer] = useState(!archive.timelapse_path);
  const name = archive.print_name || archive.filename;
  const hasBoth = Boolean(archive.timelapse_path && archive.layer_timelapse_path);

  return (
    <TimelapseViewer
      key={layer ? 'layer' : 'primary'}
      src={layer ? api.getArchiveTimelapse(archive.id, undefined, 'layer') : api.getArchiveTimelapse(archive.id)}
      title={layer ? t('archives.card.viewLayerTimelapse') : t('archives.modal.timelapse', { name })}
      downloadFilename={layer ? `${name}_external_timelapse.mp4` : `${name}_timelapse.mp4`}
      archiveId={layer ? undefined : archive.id}
      alternate={hasBoth ? {
        label: t(layer ? 'archives.card.viewTimelapse' : 'archives.card.viewLayerTimelapse'),
        onClick: () => setLayer(!layer),
      } : undefined}
      onClose={onClose}
      onEdit={onEdit}
    />
  );
}

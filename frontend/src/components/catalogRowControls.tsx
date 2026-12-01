import { Pencil, Trash2 } from 'lucide-react';
import { useTranslation } from 'react-i18next';

import { Button } from './ui';

export function CatalogRowControls({ id, subject, onEdit, onDelete }: {
  id: number;
  subject: string;
  onEdit: () => void;
  onDelete: () => void;
}) {
  const { t } = useTranslation();
  const className = 'grid h-8 w-8 place-items-center rounded transition-colors max-[768px]:h-11 max-[768px]:w-11';
  return (
    <div className="flex items-center justify-end gap-1">
      <Button
        type="button" variant="unstyled"
        className={`${className} text-table-secondary hover:text-white`}
        aria-label={`${t('common.edit')} · ${subject}`}
        title={t('common.edit')}
        data-catalog-action="edit" data-entry-id={id}
        onClick={onEdit}
      >
        <Pencil aria-hidden="true" className="h-4 w-4" />
      </Button>
      <Button
        type="button" variant="unstyled"
        className={`${className} text-table-secondary hover:text-red-700 dark:hover:text-red-400`}
        aria-label={`${t('common.delete')} · ${subject}`}
        title={t('common.delete')}
        data-catalog-action="delete" data-entry-id={id}
        onClick={onDelete}
      >
        <Trash2 aria-hidden="true" className="h-4 w-4" />
      </Button>
    </div>
  );
}

export function CatalogActionStatus({ message, announcement }: {
  message: string;
  announcement?: { id: number; text: string };
}) {
  return (
    <div className="h-10 shrink-0">
      <div aria-hidden="true" title={message} className="max-h-full overflow-auto wrap-anywhere text-sm text-accent-foreground">
        {message}
      </div>
      <div className="sr-only" aria-live="polite" aria-relevant="additions">
        {announcement && <span key={announcement.id}>{announcement.text}</span>}
      </div>
    </div>
  );
}

import { useRef } from 'react';
import type { ChangeEvent } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { Upload } from 'lucide-react';

import { api, type Archive } from '../../api/client';
import type { ContextMenuItem } from '../../components/ContextMenu';
import { FileInput } from '../../components/ui';
import { useToast } from '../../contexts/ToastContext';

/**
 * Attach the print file to an archive recorded without one (#735).
 *
 * Shared by the archive card and the archive list row, which used to carry
 * their own copy of the mutation, menu entry and hidden file input.
 */
export function useAttachPrintFile(archive: Archive) {
  const { t } = useTranslation();
  const { showToast } = useToast();
  const queryClient = useQueryClient();
  const inputRef = useRef<HTMLInputElement>(null);

  const mutation = useMutation({
    mutationFn: (file: File) => api.attachPrintFile(archive.id, file),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['archives'] });
      showToast(t('archives.toast.printFileAttached'));
    },
    onError: (error: Error) => {
      showToast(error.message || t('archives.toast.failedAttachPrintFile'), 'error');
    },
  });

  const handleFileChange = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) {
      mutation.mutate(file);
    }
    e.target.value = '';
  };

  const menuItem = (canModify: boolean): ContextMenuItem => ({
    label: t('archives.menu.attachPrintFile'),
    icon: <Upload className="w-4 h-4" />,
    onClick: () => inputRef.current?.click(),
    disabled: !canModify,
    title: !canModify ? t('archives.permission.noUploadFiles') : t('archives.menu.attachPrintFileHint'),
  });

  const input = !archive.file_path && (
    <FileInput
      ref={inputRef}
      accept=".3mf"
      className="hidden"
      data-testid="attach-print-file-input"
      onChange={handleFileChange}
    />
  );

  return { input, menuItem };
}

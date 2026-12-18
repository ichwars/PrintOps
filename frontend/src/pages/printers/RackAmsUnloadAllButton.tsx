import { useState } from 'react';
import { createPortal } from 'react-dom';
import { useMutation } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { api } from '../../api/client';
import { ConfirmModal } from '../../components/ConfirmModal';
import { useToast } from '../../contexts/ToastContext';

interface RackAmsUnloadAllButtonProps {
  printerId: number;
  amsId: number;
  disabled: boolean;
  unit: string;
}

export function RackAmsUnloadAllButton({ printerId, amsId, disabled, unit }: RackAmsUnloadAllButtonProps) {
  const { t } = useTranslation();
  const { showToast } = useToast();
  const [confirmOpen, setConfirmOpen] = useState(false);
  const unload = useMutation({
    mutationFn: () => api.unloadAllRackAms(printerId, amsId),
    onSuccess: () => {
      showToast(t('printers.toast.unloadAllAms3h', { unit }), 'warning');
      setConfirmOpen(false);
    },
    onError: (error) => {
      showToast(error.message || t('printers.toast.failedToSendCommand'), 'error');
      setConfirmOpen(false);
    },
  });
  const label = t('printers.ams.unloadAll');

  return (
    <>
      <button
        type="button"
        onClick={() => setConfirmOpen(true)}
        disabled={disabled || unload.isPending}
        className="shrink-0 rounded px-1.5 py-1 text-[10px] text-bambu-green hover:bg-bambu-dark-tertiary disabled:opacity-50"
      >
        {label}
      </button>
      {confirmOpen && createPortal(
        <ConfirmModal
          title={t('printers.ams.unloadAllTitle')}
          message={t('printers.ams.unloadAllMessage', { unit })}
          confirmText={label}
          variant="warning"
          confirmDisabled={disabled}
          isLoading={unload.isPending}
          onConfirm={() => unload.mutate()}
          onCancel={() => setConfirmOpen(false)}
        />,
        document.body,
      )}
    </>
  );
}

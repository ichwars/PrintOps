import { useState } from 'react';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { ApiError } from '../../api/client';
import { incomingDocumentsApi, type IncomingScanProposal } from '../../api/incomingDocuments';
import { confirmationOf, proposalValues, type ScanFormValues } from '../../lib/scanProposal';
import { ScanProposalForm } from './ScanProposalForm';

interface Props {
  documentId: number;
  proposal: IncomingScanProposal;
  onConfirmed?: (documentId: number) => void;
}

/**
 * The one place a scan is confirmed: it holds the form state, sends what the
 * operator accepted and refreshes the intake. The proposal itself stays what
 * recognition read — nothing is written before this call.
 */
export function ScanConfirmationSection({ documentId, proposal, onConfirmed }: Props) {
  const { t } = useTranslation();
  const text = (key: string) => t(`orders.runtimeDomain.incomingDocuments.${key}`);
  const queryClient = useQueryClient();
  const [values, setValues] = useState<ScanFormValues>(() => proposalValues(proposal));
  const [failure, setFailure] = useState<string | null>(null);

  const confirm = useMutation({
    mutationFn: (input: ScanFormValues) => incomingDocumentsApi.confirmScan(documentId, confirmationOf(input)),
    onSuccess: async (result) => {
      setFailure(null);
      await queryClient.invalidateQueries({ queryKey: ['incoming-documents'] });
      onConfirmed?.(result.document.id);
    },
    onError: (error: unknown) => {
      // A refusal names its reason; anything else keeps the readable message.
      setFailure(error instanceof ApiError || error instanceof Error ? error.message : text('scanConfirmFailed'));
    },
  });

  return (
    <div className="space-y-2">
      <ScanProposalForm
        proposal={proposal}
        values={values}
        busy={confirm.isPending}
        changed={setValues}
        onConfirm={() => confirm.mutate(values)}
      />
      {failure && (
        <p role="alert" className="text-sm text-red-700 dark:text-red-300">
          {failure}
        </p>
      )}
    </div>
  );
}

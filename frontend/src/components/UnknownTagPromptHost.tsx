import { useState } from 'react';
import { useUnknownTagPrompt, type UnknownSpoolPrompt } from '../hooks/useUnknownTagPrompt';
import { UnknownSpoolModal } from './UnknownSpoolModal';
import { LinkSpoolModal } from './LinkSpoolModal';

/**
 * The unknown-tag prompt, and the spool picker behind its "Link existing spool"
 * action (#847).
 *
 * Kept as its own component so Layout keeps room to breathe: the picker carries
 * the prompt it was opened for, which lets the dialog underneath hide and come
 * back untouched when the picker is closed.
 */
export function UnknownTagPromptHost() {
  const unknownSpool = useUnknownTagPrompt();
  const [linkExistingPrompt, setLinkExistingPrompt] = useState<UnknownSpoolPrompt | null>(null);

  return (
    <>
      <UnknownSpoolModal
        prompt={linkExistingPrompt ? null : unknownSpool.prompt}
        isPending={unknownSpool.isPending}
        onConfirm={unknownSpool.confirm}
        onCancel={unknownSpool.cancel}
        onLinkExisting={() => setLinkExistingPrompt(unknownSpool.prompt)}
      />

      {linkExistingPrompt && (
        <LinkSpoolModal
          isOpen
          onClose={() => setLinkExistingPrompt(null)}
          tagUid={linkExistingPrompt.tag_uid ?? ''}
          trayUuid={linkExistingPrompt.tray_uuid ?? ''}
          printerId={linkExistingPrompt.printer_id}
          amsId={linkExistingPrompt.ams_id}
          trayId={linkExistingPrompt.tray_id}
          onLinked={() => {
            // The tag is bound and the slot assigned: this slot is settled, so
            // the prompt behind must not stay queued for the same tag.
            unknownSpool.cancel();
            setLinkExistingPrompt(null);
          }}
        />
      )}
    </>
  );
}

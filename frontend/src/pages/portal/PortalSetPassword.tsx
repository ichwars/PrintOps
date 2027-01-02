import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';

import { Button } from '../../components/Button';
import { TextField } from '../../components/ui';
import { PortalApiError, portalApi } from '../../api/portal';
import { MIN_PASSWORD } from './portalShared';

/**
 * Set a password from an invite or reset link (#641).
 *
 * The link carries its purpose, so the page knows which endpoint to spend it
 * on; both are single-use and both end every other session of the account.
 */
export function PortalSetPassword({
  token,
  mode,
  onDone,
}: {
  token: string;
  mode: 'invite' | 'reset';
  onDone: () => void;
}) {
  const { t } = useTranslation();
  const [password, setPassword] = useState('');
  const [repeat, setRepeat] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  const tooShort = password.length > 0 && password.length < MIN_PASSWORD;
  const mismatch = repeat.length > 0 && repeat !== password;
  const ready = password.length >= MIN_PASSWORD && repeat === password;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!ready) return;
    setBusy(true);
    setError(null);
    try {
      if (mode === 'invite') await portalApi.acceptInvite(token, password);
      else await portalApi.resetPassword(token, password);
      setDone(true);
    } catch (failure) {
      setError(failure instanceof PortalApiError ? failure.message : String(failure));
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <div className="space-y-4">
        <h1 className="text-xl font-semibold">{t('portal.passwordSavedTitle')}</h1>
        <p className="text-sm text-table-secondary">{t('portal.passwordSaved')}</p>
        <Button type="button" onClick={onDone}>
          {t('login.signIn')}
        </Button>
      </div>
    );
  }

  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      <div>
        <h1 className="text-xl font-semibold">
          {mode === 'invite' ? t('portal.inviteTitle') : t('portal.resetTitle')}
        </h1>
        <p className="mt-1 text-sm text-table-secondary">
          {mode === 'invite' ? t('portal.inviteSubtitle') : t('portal.resetSubtitle')}
        </p>
      </div>
      <TextField
        label={t('changePassword.newPassword')}
        type="password"
        autoComplete="new-password"
        value={password}
        onValueChange={setPassword}
        helperText={t('portal.passwordRule', { min: MIN_PASSWORD })}
        error={tooShort ? t('portal.passwordTooShort', { min: MIN_PASSWORD }) : undefined}
        required
      />
      <TextField
        label={t('changePassword.confirmPassword')}
        type="password"
        autoComplete="new-password"
        value={repeat}
        onValueChange={setRepeat}
        error={mismatch ? t('changePassword.passwordsDoNotMatch') : undefined}
        required
      />
      {error && <p className="text-sm text-red-600 dark:text-red-400">{error}</p>}
      <div className="pt-2">
        <Button type="submit" loading={busy} disabled={!ready}>
          {t('portal.setPassword')}
        </Button>
      </div>
    </form>
  );
}

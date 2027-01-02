import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';

import { Button } from '../../components/Button';
import { Checkbox, TextField } from '../../components/ui';
import { PortalApiError, portalApi, type PortalSession } from '../../api/portal';

/**
 * Portal sign-in and the "forgot password" detour (#641).
 *
 * Both forms answer in the portal's own language and never reveal whether an
 * address exists: the request always reports the same confirmation.
 */
export function PortalLogin({ onSignedIn }: { onSignedIn: (session: PortalSession) => void }) {
  const { t } = useTranslation();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [persistent, setPersistent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [forgot, setForgot] = useState(false);
  const [forgotSent, setForgotSent] = useState(false);

  async function submitLogin(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const session = await portalApi.login(email.trim(), password, persistent);
      onSignedIn(session);
    } catch (failure) {
      setError(failure instanceof PortalApiError ? failure.message : String(failure));
    } finally {
      setBusy(false);
    }
  }

  async function submitForgot(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await portalApi.forgotPassword(email.trim());
      setForgotSent(true);
    } catch (failure) {
      setError(failure instanceof PortalApiError ? failure.message : String(failure));
    } finally {
      setBusy(false);
    }
  }

  if (forgot) {
    return (
      <form onSubmit={submitForgot} className="space-y-4" noValidate>
        <div>
          <h1 className="text-xl font-semibold">{t('portal.forgotTitle')}</h1>
          <p className="mt-1 text-sm text-table-secondary">{t('portal.forgotSubtitle')}</p>
        </div>
        <TextField
          label={t('portal.email')}
          type="email"
          autoComplete="username"
          value={email}
          onValueChange={setEmail}
          required
        />
        {error && <p className="text-sm text-red-600 dark:text-red-400">{error}</p>}
        {forgotSent && <p className="text-sm text-green-700 dark:text-green-300">{t('portal.forgotSent')}</p>}
        <div className="flex flex-wrap items-center gap-2 pt-2">
          <Button type="submit" loading={busy} disabled={!email.trim()}>
            {t('portal.forgotSend')}
          </Button>
          <Button
            type="button"
            variant="ghost"
            onClick={() => {
              setForgot(false);
              setForgotSent(false);
              setError(null);
            }}
          >
            {t('common.back')}
          </Button>
        </div>
      </form>
    );
  }

  return (
    <form onSubmit={submitLogin} className="space-y-4" noValidate>
      <div>
        <h1 className="text-xl font-semibold">{t('portal.signInTitle')}</h1>
        <p className="mt-1 text-sm text-table-secondary">{t('portal.signInSubtitle')}</p>
      </div>
      <TextField
        label={t('portal.email')}
        type="email"
        autoComplete="username"
        value={email}
        onValueChange={setEmail}
        required
      />
      <TextField
        label={t('login.password')}
        type="password"
        autoComplete="current-password"
        value={password}
        onValueChange={setPassword}
        required
      />
      <Checkbox checked={persistent} onCheckedChange={setPersistent} label={t('login.rememberMe')} />
      {error && <p className="text-sm text-red-600 dark:text-red-400">{error}</p>}
      <div className="flex flex-wrap items-center gap-2 pt-2">
        <Button type="submit" loading={busy} disabled={!email.trim() || !password}>
          {busy ? t('login.signingIn') : t('login.signIn')}
        </Button>
        <Button type="button" variant="ghost" onClick={() => setForgot(true)}>
          {t('login.forgotPassword')}
        </Button>
      </div>
    </form>
  );
}

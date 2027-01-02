import type { ReactNode } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';
import { useSearchParams } from 'react-router';

import { LanguagePicker } from '../../components/LanguagePicker';
import { PrintOpsWordmark } from '../../components/PrintOpsWordmark';
import { PortalApiError, portalApi, type PortalSession } from '../../api/portal';
import { PortalDashboard } from './PortalDashboard';
import { PortalLogin } from './PortalLogin';
import { PortalSetPassword } from './PortalSetPassword';

const SESSION_KEY = ['portal', 'session'] as const;

function PortalFrame({ children }: { children: ReactNode }) {
  return (
    <div className="min-h-screen bg-bambu-dark text-white">
      <div className="mx-auto flex w-full max-w-6xl items-center justify-between gap-3 p-4 md:p-6">
        <PrintOpsWordmark className="h-9 w-auto max-w-full object-contain" />
        <LanguagePicker compact />
      </div>
      {children}
    </div>
  );
}

function PortalCard({ children }: { children: ReactNode }) {
  return (
    <div className="mx-auto w-full max-w-md p-4 md:pb-12">
      <div className="rounded-xl border border-bambu-dark-tertiary bg-bambu-dark-secondary p-5">{children}</div>
    </div>
  );
}

/**
 * The customer portal's single entry point (#641).
 *
 * The page decides from three states only: a link token (set password), a live
 * portal session (dashboard), or neither (sign in). It renders outside the
 * app's `Layout` and `ProtectedRoute`, so an anonymous customer never touches
 * the internal session store.
 */
export function PortalPage() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [searchParams, setSearchParams] = useSearchParams();
  const token = searchParams.get('token');

  const sessionQuery = useQuery({
    queryKey: SESSION_KEY,
    queryFn: portalApi.session,
    retry: false,
    enabled: !token,
  });

  const session = sessionQuery.data ?? null;
  // 401 is the normal "not signed in" answer, not a failure to report.
  const signedOut = sessionQuery.error instanceof PortalApiError && sessionQuery.error.status === 401;

  function handleSignedIn(next: PortalSession) {
    // A different customer may sign in in this tab; drop every cached portal
    // answer before the new session's data arrives. The session entry itself
    // stays mounted, so it must not be removed here.
    queryClient.removeQueries({
      queryKey: ['portal'],
      predicate: (query) => query.queryKey[1] !== 'session',
    });
    queryClient.setQueryData(SESSION_KEY, next);
  }

  function handleSignedOut() {
    queryClient.removeQueries({
      queryKey: ['portal'],
      predicate: (query) => query.queryKey[1] !== 'session',
    });
    queryClient.setQueryData(SESSION_KEY, null);
  }

  if (token) {
    return (
      <PortalFrame>
        <PortalCard>
          <PortalSetPassword
            token={token}
            mode={searchParams.get('mode') === 'reset' ? 'reset' : 'invite'}
            onDone={() => setSearchParams({}, { replace: true })}
          />
        </PortalCard>
      </PortalFrame>
    );
  }

  if (session) {
    return (
      <PortalFrame>
        <PortalDashboard session={session} onSignedOut={handleSignedOut} />
      </PortalFrame>
    );
  }

  if (sessionQuery.isLoading) {
    return (
      <PortalFrame>
        <PortalCard>
          <p className="text-sm text-table-secondary">{t('common.loading')}</p>
        </PortalCard>
      </PortalFrame>
    );
  }

  if (sessionQuery.isError && !signedOut) {
    return (
      <PortalFrame>
        <PortalCard>
          <h1 className="text-xl font-semibold">{t('portal.title')}</h1>
          <p className="mt-2 text-sm text-red-600 dark:text-red-400">{t('common.errorLoading')}</p>
        </PortalCard>
      </PortalFrame>
    );
  }

  return (
    <PortalFrame>
      <PortalCard>
        <PortalLogin onSignedIn={handleSignedIn} />
      </PortalCard>
    </PortalFrame>
  );
}

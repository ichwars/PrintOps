import { Navigate, useLocation } from 'react-router';

import { makerworldDeepLinkFromShareParams } from '../utils/sharedLink';

/**
 * Entry point for the PWA share target declared in ``manifest.json`` (#738).
 *
 * Browsers send the shared link to ``/makerworld/share?url=…`` (or into
 * ``text``). This page does not resolve anything itself: it forwards the raw
 * candidate to the MakerWorld page, whose deep-link handling validates it and
 * only then starts the normal import flow.
 */
export function MakerworldShareTargetPage() {
  const { search } = useLocation();
  return <Navigate to={makerworldDeepLinkFromShareParams(new URLSearchParams(search))} replace />;
}

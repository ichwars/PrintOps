import { ArrowLeft } from 'lucide-react';
import { Link } from 'react-router';

/**
 * The way back from a detail view (#540).
 *
 * One affordance for every area: a real link (so middle-click and "open in new
 * tab" work), a visible label next to the arrow (so the target is named, not
 * guessed from an icon), and the same focus ring as the rest of the UI.
 */
export const backLinkClass =
  'inline-flex items-center gap-1.5 -ml-2 rounded-lg px-2 py-1.5 text-sm text-bambu-gray transition-colors hover:bg-bambu-dark-tertiary hover:text-white focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-bambu-green';

export function BackLink({
  to,
  label,
  className = '',
}: {
  to: string;
  label: string;
  className?: string;
}) {
  return (
    <Link to={to} className={`${backLinkClass} ${className}`.trimEnd()}>
      <ArrowLeft aria-hidden="true" className="h-4 w-4" />
      {label}
    </Link>
  );
}

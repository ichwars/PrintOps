import { screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { render } from '../../utils';
import { BackLink } from '../../../components/ui/BackLink';

describe('BackLink', () => {
  it('is a link that names its target, not an unlabelled button', async () => {
    render(<BackLink to="/projects" label="Back to Projects" />);

    const link = screen.getByRole('link', { name: 'Back to Projects' });
    expect(link).toHaveAttribute('href', '/projects');
  });

  it('keeps the arrow out of the accessible name', () => {
    render(<BackLink to="/printers" label="Back to Printers" />);

    expect(screen.getByRole('link').getAttribute('aria-label')).toBeNull();
    expect(screen.getByRole('link', { name: 'Back to Printers' })).toBeInTheDocument();
  });

  it('takes extra classes without losing the shared focus styling', () => {
    render(<BackLink to="/orders" label="Back" className="mb-2" />);

    const link = screen.getByRole('link', { name: 'Back' });
    expect(link.className).toContain('mb-2');
    expect(link.className).toContain('focus-visible:outline-bambu-green');
  });
});

import lightWordmark from '../assets/printops-logo.svg';
import darkWordmark from '../assets/printops-logo-dark.svg';
import { useTheme } from '../contexts/ThemeContext';

export function PrintOpsWordmark({ className }: { className: string }) {
  const { resolvedMode } = useTheme();
  return <img src={resolvedMode === 'dark' ? darkWordmark : lightWordmark} alt="PrintOps" className={className} />;
}

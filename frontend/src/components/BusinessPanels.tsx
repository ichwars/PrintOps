import { Eye } from 'lucide-react';
import { Children, isValidElement, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';

import { businessLayoutKey } from '../utils/businessDashboardDisplay';
import { Dashboard, type DashboardSize, type DashboardWidget } from './Dashboard';
import { Button } from './ui';

type BusinessWidgetProps = {
  id: string;
  title: string;
  subtitle?: string;
  size: DashboardSize;
  children: ReactNode;
};

export function BusinessWidget({ children }: BusinessWidgetProps) {
  return children;
}

export function BusinessPanels({ tab, revision, children }: { tab: string; revision: number; children: ReactNode }) {
  const { t } = useTranslation();
  const widgets: DashboardWidget[] = Children.toArray(children).flatMap(widget => {
    if (!isValidElement<BusinessWidgetProps>(widget) || widget.type !== BusinessWidget) return [];
    const { id, title, subtitle, size, children: content } = widget.props;
    return [{ id, title, description: subtitle, defaultSize: size, component: content }];
  });
  return (
    <Dashboard
      key={revision}
      widgets={widgets}
      storageKey={businessLayoutKey(tab)}
      columns={12}
      stackBelow={1023}
      hideControls
      renderControls={({ hiddenCount, showHiddenPanel, setShowHiddenPanel }) => hiddenCount > 0 && (
        <Button type="button" variant="secondary" aria-expanded={showHiddenPanel}
          onClick={() => setShowHiddenPanel(!showHiddenPanel)}>
          <Eye aria-hidden="true" className="h-4 w-4" />
          {t('stats.hiddenCount', { count: hiddenCount })}
        </Button>
      )}
    />
  );
}

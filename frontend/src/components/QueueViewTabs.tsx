import { CheckSquare, Clock, GanttChart, ListOrdered, Package, Workflow } from 'lucide-react';
import { useTranslation } from 'react-i18next';

export type QueueViewTab = 'queue' | 'tasks' | 'batches' | 'history' | 'timeline' | 'pipelines';

interface QueueViewTabsProps {
  activeTab: QueueViewTab;
  setActiveTab: (tab: QueueViewTab) => void;
  queueCount: number;
  activeBatchCount: number;
  historyCount: number;
}

export function QueueViewTabs({
  activeTab, setActiveTab, queueCount, activeBatchCount, historyCount,
}: QueueViewTabsProps) {
  const { t } = useTranslation();

  return (
    <div className="flex gap-1 border-b border-bambu-dark-tertiary mb-6 overflow-x-auto">
      {([
        { id: 'queue' as const, label: t('queue.tabs.queue'), icon: Clock, count: queueCount },
        { id: 'tasks' as const, label: t('queue.tasks.title'), icon: CheckSquare, count: null },
        { id: 'batches' as const, label: t('queue.tabs.batches'), icon: Package, count: activeBatchCount },
        { id: 'history' as const, label: t('queue.tabs.history'), icon: ListOrdered, count: historyCount },
        { id: 'timeline' as const, label: t('queue.tabs.timeline'), icon: GanttChart, count: null as number | null },
        { id: 'pipelines' as const, label: t('queue.tabs.pipelines'), icon: Workflow, count: null as number | null },
      ]).map(({ id, label, icon: Icon, count }) => (
        <button
          key={id}
          onClick={() => setActiveTab(id)}
          className={`px-4 py-2.5 text-sm flex items-center gap-2 border-b-2 -mb-px transition-colors whitespace-nowrap ${
            activeTab === id
              ? 'text-white border-bambu-green font-medium'
              : 'text-bambu-gray border-transparent hover:text-white'
          }`}
        >
          <Icon className="w-4 h-4" />
          {label}
          {count !== null && count > 0 && (
            <span className={`text-xs px-1.5 py-0.5 rounded-full ${
              activeTab === id ? 'bg-bambu-green/20 text-bambu-green' : 'bg-bambu-dark-tertiary text-bambu-gray'
            }`}>
              {count}
            </span>
          )}
        </button>
      ))}
    </div>
  );
}

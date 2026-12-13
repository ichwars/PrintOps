import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { api } from '../api/client';
import { brotherQLApi } from '../api/client/brother-ql';
import { BrotherQLPrint } from './BrotherQLPrint';
import { Card, CardContent, CardHeader } from './Card';

export function BrotherQLSettingsCard() {
  const { t } = useTranslation();
  const { data } = useQuery({ queryKey: ['settings', 'ui-flags'], queryFn: api.getUiFlags });
  const printer = data?.brother_ql;
  if (!printer) return null;

  return (
    <Card>
      <CardHeader>
        <h2 className="text-lg font-semibold text-white">{t('inventory.labels.brotherQL.title')}</h2>
      </CardHeader>
      <CardContent>
        <BrotherQLPrint printer={printer} count={1} onPrint={brotherQLApi.printTest} test />
      </CardContent>
    </Card>
  );
}

import { useEffect, useRef, useState } from 'react';
import { skipToken, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { weighedSpoolLoadApi, type WeighedSpoolLoad } from '../../api/client/weighed-spool-load';
import { formatAssignmentSlotLabel } from '../../utils/amsHelpers';
import { Button } from '../Button';

function canCancel(load: WeighedSpoolLoad | undefined) {
  return load?.status === 'waiting' || load?.status === 'armed' || load?.status === 'settling';
}

export function WeighedSpoolLoadControl({ deviceId, printerId, spoolId, alreadyAssigned }: {
  deviceId: string;
  printerId: number;
  spoolId: number;
  alreadyAssigned: boolean;
}) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const [reservation, setReservation] = useState<WeighedSpoolLoad>();
  const latest = useRef<WeighedSpoolLoad | undefined>(undefined);
  const mounted = useRef(false);
  const queryKey = ['weighed-spool-load', deviceId, reservation?.id];
  const status = useQuery({
    queryKey,
    queryFn: reservation ? () => weighedSpoolLoadApi.get(deviceId, reservation.id) : skipToken,
    refetchInterval: query => canCancel(query.state.data) || query.state.data?.status === 'assigning' ? 500 : false,
  });
  const load = status.data ?? reservation;
  useEffect(() => {
    latest.current = load;
    if (load?.status === 'assigned') {
      void client.invalidateQueries({ queryKey: ['spool-assignments'] });
      void client.invalidateQueries({ queryKey: ['inventory-spools'] });
    }
  }, [client, load]);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      const active = latest.current;
      if (active && canCancel(active)) {
        void weighedSpoolLoadApi.cancel(deviceId, active.id).catch(() => undefined);
      }
    };
  }, [deviceId]);

  const arm = useMutation({
    mutationFn: () => weighedSpoolLoadApi.arm(deviceId, printerId, spoolId),
    retry: false,
    onSuccess: next => {
      if (!mounted.current) {
        void weighedSpoolLoadApi.cancel(deviceId, next.id).catch(() => undefined);
        return;
      }
      latest.current = next;
      setReservation(next);
    },
  });
  const cancel = useMutation({
    mutationFn: (id: string) => weighedSpoolLoadApi.cancel(deviceId, id),
    retry: false,
    onMutate: () => client.cancelQueries({ queryKey }),
    onSuccess: next => client.setQueryData(queryKey, next),
  });

  if (alreadyAssigned && !reservation) return null;
  let message: string | null = null;
  if (arm.isError || cancel.isError || status.isError || load?.status === 'failed' || load?.status === 'expired') {
    message = t('spoolbuddy.weighedLoad.failed');
  } else if (load?.status === 'assigned' && load.ams_id !== null && load.tray_id !== null) {
    const slot = formatAssignmentSlotLabel({ ams_id: load.ams_id, tray_id: load.tray_id, printer_model: 'H2C' });
    message = t(load.configured ? 'spoolbuddy.weighedLoad.assigned' : 'spoolbuddy.weighedLoad.assignedWithoutPreset', { slot });
  } else if (load?.status === 'waiting') {
    message = t('spoolbuddy.weighedLoad.waiting');
  } else if (load?.status === 'armed') {
    message = t('spoolbuddy.weighedLoad.insert');
  } else if (load?.status === 'settling' || load?.status === 'assigning') {
    message = t('spoolbuddy.weighedLoad.settling');
  }

  return (
    <div className="mx-auto mt-3 max-w-md space-y-2">
      {message && <p role="status" className="text-sm text-bambu-gray-light">{message}</p>}
      {load && canCancel(load) ? (
        <Button className="min-h-[44px]! w-full" variant="secondary" disabled={cancel.isPending} onClick={() => cancel.mutate(load.id)}>
          {t('common.cancel')}
        </Button>
      ) : (
        <Button className="min-h-[44px]! w-full" variant="secondary" disabled={arm.isPending || load?.status === 'assigned' || load?.status === 'assigning'}
          onClick={() => { cancel.reset(); arm.mutate(); }}>
          {t('spoolbuddy.weighedLoad.reserve')}
        </Button>
      )}
    </div>
  );
}

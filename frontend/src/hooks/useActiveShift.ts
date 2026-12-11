import { useCallback, useEffect, useState } from 'react';
import api from '../services/api';

export interface CurrencyBalanceSummary {
  starting: number;
  total_in: number;
  total_out: number;
  refunds_out?: number;
  main_box_funding?: number;
  expected_cash?: number;
  ending_system?: number;
  current_system_balance: number;
}

export interface ActiveShiftInfo {
  id: number;
  shift_number: string;
  opened_at: string;
  stale?: boolean;
  opened_hours?: number;
  starting_balance: number;
  total_in: number;
  total_out: number;
  refunds_out?: number;
  main_box_funding?: number;
  current_system_balance: number;
  balances_by_currency?: {
    YER: CurrencyBalanceSummary;
    SAR: CurrencyBalanceSummary;
    USD: CurrencyBalanceSummary;
  };
}

export interface ActiveShiftState {
  active: boolean;
  shift: ActiveShiftInfo | null;
}

export const SHIFT_CHANGED_EVENT = 'arp-shift-status-changed';
export const SHIFT_OPEN_MODAL_EVENT = 'arp-open-shift-modal';

export function notifyShiftStatusChanged(): void {
  window.dispatchEvent(new CustomEvent(SHIFT_CHANGED_EVENT));
}

export function requestOpenShiftModal(): void {
  window.dispatchEvent(new CustomEvent(SHIFT_OPEN_MODAL_EVENT));
}

export function useActiveShift() {
  const [shiftState, setShiftState] = useState<ActiveShiftState>({ active: false, shift: null });
  const [loading, setLoading] = useState<boolean>(true);

  const refresh = useCallback(async () => {
    try {
      const res = await api.get('/finance/shifts/active');
      setShiftState(res.data || { active: false, shift: null });
    } catch {
      // الاحتفاظ بالحالة السابقة عند خطأ شبكي عابر
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refresh();
    const onChanged = () => {
      refresh();
    };
    window.addEventListener(SHIFT_CHANGED_EVENT, onChanged);
    return () => {
      window.removeEventListener(SHIFT_CHANGED_EVENT, onChanged);
    };
  }, [refresh]);

  return {
    active: shiftState.active,
    shift: shiftState.shift,
    loading,
    refresh,
  };
}

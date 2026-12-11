import React from 'react';
import { AlertTriangle, DollarSign } from 'lucide-react';
import { requestOpenShiftModal } from '../../hooks/useActiveShift';

interface ShiftRequiredBannerProps {
  visible: boolean;
  message?: string;
}

export const ShiftRequiredBanner: React.FC<ShiftRequiredBannerProps> = ({
  visible,
  message = 'لا توجد وردية مفتوحة. افتح وردية قبل تنفيذ أي عملية مالية.',
}) => {
  if (!visible) return null;

  return (
    <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-amber-900">
      <div className="flex items-center gap-2 text-xs font-bold">
        <AlertTriangle className="h-4 w-4 shrink-0 text-amber-600" />
        <span>{message}</span>
      </div>
      <button
        type="button"
        onClick={requestOpenShiftModal}
        className="inline-flex items-center gap-1 rounded-lg bg-amber-600 px-2.5 py-1 text-xs font-bold text-white hover:bg-amber-700 transition-colors cursor-pointer"
      >
        <DollarSign className="h-3.5 w-3.5" />
        فتح وردية
      </button>
    </div>
  );
};

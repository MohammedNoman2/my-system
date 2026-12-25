import React, { useEffect, useState } from 'react';
import { AlertTriangle, ShieldAlert } from 'lucide-react';
import api from '../../services/api';
import { useAuthStore } from '../../context/authStore';
import { useUIStore } from '../../context/uiStore';
import { Modal } from '../common/Modal';
import { Input } from '../common/Input';
import { Button } from '../common/Button';

interface BookingCancelModalProps {
  booking: {
    id: number;
    ticket_number: string;
    paid_amount: number;
    credit_applied?: number;
    currency?: string;
  } | null;
  isOpen: boolean;
  onClose: () => void;
  onSuccess: () => void;
}

export function BookingCancelModal({
  booking,
  isOpen,
  onClose,
  onSuccess,
}: BookingCancelModalProps) {
  const { role } = useAuthStore();
  const [reason, setReason] = useState('');
  const [proposedRefund, setProposedRefund] = useState(0);
  const [confirmCancelNow, setConfirmCancelNow] = useState(false);
  const [isLoading, setIsLoading] = useState(false);
  const addToast = useUIStore((state) => state.addToast);

  const creditApplied = Number(booking?.credit_applied || 0);
  const cashPaid = Math.max(
    0,
    Number((Number(booking?.paid_amount || 0) - creditApplied).toFixed(2))
  );
  const curr = (booking?.currency || 'YER').toUpperCase();
  const clampedRefund = Math.min(cashPaid, Math.max(0, Number(proposedRefund || 0)));
  const retainedPenalty = Math.max(0, Number((cashPaid - clampedRefund).toFixed(2)));

  useEffect(() => {
    if (booking && isOpen) {
      setProposedRefund(cashPaid);
      setReason('');
      setConfirmCancelNow(false);
    }
  }, [booking, isOpen, cashPaid]);

  if (!booking) return null;

  const handleSubmitRequest = async (e: React.FormEvent) => {
    e.preventDefault();
    if (reason.trim().length < 5) {
      addToast('سبب طلب الإلغاء إلزامي (5 أحرف على الأقل)', 'error');
      return;
    }

    setIsLoading(true);
    try {
      await api.post(`/bookings/${booking.id}/cancellation-requests`, {
        reason: reason.trim(),
        proposed_refund: Number(clampedRefund.toFixed(2)),
      });
      addToast('تم رفع طلب الإلغاء بنجاح وبانتظار الاعتماد', 'success');
      onSuccess();
      onClose();
    } catch (err: any) {
      addToast(err.response?.data?.detail || 'فشل رفع طلب الإلغاء', 'error');
    } finally {
      setIsLoading(false);
    }
  };

  const handleCancelNow = async () => {
    if (reason.trim().length < 5) {
      addToast('سبب الإلغاء إلزامي (5 أحرف على الأقل)', 'error');
      return;
    }
    if (!confirmCancelNow) {
      setConfirmCancelNow(true);
      return;
    }

    setIsLoading(true);
    try {
      await api.post(`/bookings/${booking.id}/cancel-now`, {
        reason: reason.trim(),
        proposed_refund: Number(clampedRefund.toFixed(2)),
      });
      addToast('تم الإلغاء الفوري والاعتماد الذاتي للحجز بنجاح', 'success');
      onSuccess();
      onClose();
    } catch (err: any) {
      addToast(err.response?.data?.detail || 'فشل الإلغاء الفوري للحجز', 'error');
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title={`رفع طلب إلغاء التذكرة (${booking.ticket_number})`}
      description="يرفع الطلب للمراجعة والاعتماد قبل عكس القيود المحاسبية وصرف الاسترداد"
      size="md"
    >
      <form onSubmit={handleSubmitRequest} className="space-y-4">
        <div className="p-3 rounded-xl bg-amber-50 border border-amber-200 text-amber-900 text-xs flex items-start gap-2">
          <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0 mt-0.5" />
          <div className="space-y-1">
            <p>
              المبلغ المدفوع نقداً في هذا الحجز هو ({cashPaid.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} {curr}).
              يبقى الحجز نشطاً دون أثر مالي حتى اعتماد الطلب، ويُصرف الاسترداد المعتمد لاحقاً من صفحة طلبات الإلغاء.
            </p>
            {creditApplied > 0 && (
              <p className="font-bold text-emerald-800">
                عند الاعتماد سيتم تلقائياً إعادة الرصيد الدائن المخصوم ({creditApplied.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} {curr}) إلى رصيد العميل.
              </p>
            )}
          </div>
        </div>

        <div>
          <label className="block text-sm font-semibold text-slate-700 mb-1">
            سبب طلب الإلغاء <span className="text-red-500">* (5 أحرف على الأقل)</span>
          </label>
          <textarea
            required
            rows={3}
            value={reason}
            onChange={(e) => setReason(e.target.value)}
            placeholder="مثال: طلب العميل إلغاء السفر لظروف خاصة..."
            className="w-full rounded-lg border border-slate-300 p-2.5 text-sm text-slate-900 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-red-500 focus:border-transparent"
          />
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <Input
            label={`المبلغ المقترح للاسترداد (${curr})`}
            type="number"
            min={0}
            step="0.01"
            max={cashPaid}
            value={proposedRefund}
            onChange={(e) => setProposedRefund(Number(e.target.value))}
            helperText={`الحد الأقصى: ${cashPaid.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })} ${curr}`}
          />
          <Input
            label={`الغرامة الناتجة (${curr})`}
            type="number"
            min={0}
            step="0.01"
            max={cashPaid}
            value={retainedPenalty}
            onChange={(e) => {
              const pen = Math.min(cashPaid, Math.max(0, Number(e.target.value) || 0));
              setProposedRefund(Number((cashPaid - pen).toFixed(2)));
            }}
            helperText="تُرحّل عند الاعتماد إلى حساب غرامات الإلغاء (4201)"
          />
        </div>

        {role === 'admin' && confirmCancelNow && (
          <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-red-800 text-xs flex items-start gap-2">
            <ShieldAlert className="w-4 h-4 text-red-600 shrink-0 mt-0.5" />
            <span>
              تأكيد الإلغاء الفوري: سيتم إنشاء الطلب واعتماده ذاتياً وإلغاء الحجز فوراً في خطوة واحدة (دون صرف نقدي تلقائي). اضغط «تأكيد الإلغاء الفوري» للمتابعة.
            </span>
          </div>
        )}

        <div className="flex flex-wrap items-center justify-end gap-2 pt-4 border-t border-slate-100">
          <Button type="button" variant="ghost" onClick={onClose}>
            تراجع
          </Button>
          {role === 'admin' && (
            <Button
              type="button"
              variant="danger"
              isLoading={isLoading}
              disabled={reason.trim().length < 5}
              onClick={handleCancelNow}
            >
              {confirmCancelNow ? 'تأكيد الإلغاء الفوري' : 'إلغاء فوري (اعتماد ذاتي)'}
            </Button>
          )}
          <Button
            type="submit"
            variant="primary"
            isLoading={isLoading}
            disabled={reason.trim().length < 5}
          >
            رفع طلب الإلغاء
          </Button>
        </div>
      </form>
    </Modal>
  );
}

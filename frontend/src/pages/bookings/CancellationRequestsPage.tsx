import React, { useCallback, useEffect, useState } from 'react';
import {
  CheckCircle2,
  Clock,
  DollarSign,
  RefreshCw,
  ShieldAlert,
  Undo2,
  XCircle,
} from 'lucide-react';
import api from '../../services/api';
import { useAuthStore } from '../../context/authStore';
import { useUIStore } from '../../context/uiStore';
import { useActiveShift } from '../../hooks/useActiveShift';
import { ShiftRequiredBanner } from '../../components/cash/ShiftRequiredBanner';
import { Button } from '../../components/common/Button';
import { Input } from '../../components/common/Input';
import { Select } from '../../components/common/Select';
import { Modal } from '../../components/common/Modal';
import { Spinner } from '../../components/common/Spinner';
import { EmptyState } from '../../components/common/EmptyState';
import type {
  CancellationRequestItem,
  CancellationRequestListResponse,
  CancellationStatus,
} from '../../types';

type TabKey = 'pending_approval' | 'approved_pending_disbursement' | 'history';

const STATUS_LABELS: Record<CancellationStatus, { label: string; className: string }> = {
  pending_approval: {
    label: 'بانتظار الاعتماد',
    className: 'bg-amber-50 text-amber-800 border border-amber-200',
  },
  approved_pending_disbursement: {
    label: 'معتمد بانتظار الصرف',
    className: 'bg-blue-50 text-blue-800 border border-blue-200',
  },
  completed: {
    label: 'مكتمل',
    className: 'bg-emerald-50 text-emerald-800 border border-emerald-200',
  },
  rejected: {
    label: 'مرفوض',
    className: 'bg-red-50 text-red-700 border border-red-200',
  },
  withdrawn: {
    label: 'مسحوب',
    className: 'bg-slate-100 text-slate-600 border border-slate-200',
  },
};

export function CancellationRequestsPage() {
  const { user, role } = useAuthStore();
  const addToast = useUIStore((state) => state.addToast);
  const { active: hasOpenShift, loading: shiftLoading } = useActiveShift();

  const canApprove = role === 'admin' || role === 'accountant';
  const [activeTab, setActiveTab] = useState<TabKey>(
    canApprove ? 'pending_approval' : 'approved_pending_disbursement'
  );
  const [items, setItems] = useState<CancellationRequestItem[]>([]);
  const [isLoading, setIsLoading] = useState(false);

  // Approve modal state
  const [approveTarget, setApproveTarget] = useState<CancellationRequestItem | null>(null);
  const [approvedRefund, setApprovedRefund] = useState<number>(0);
  const [approvalNote, setApprovalNote] = useState('');
  const [isSubmitting, setIsSubmitting] = useState(false);

  // Reject modal state
  const [rejectTarget, setRejectTarget] = useState<CancellationRequestItem | null>(null);
  const [rejectionReason, setRejectionReason] = useState('');

  // Disburse modal state
  const [disburseTarget, setDisburseTarget] = useState<CancellationRequestItem | null>(null);
  const [disburseMethod, setDisburseMethod] = useState<'cash' | 'bank_transfer'>('cash');
  const [disburseRef, setDisburseRef] = useState('');

  const fetchRequests = useCallback(async () => {
    setIsLoading(true);
    try {
      const res = await api.get<CancellationRequestListResponse>('/cancellation-requests', {
        params: { limit: 200 },
      });
      setItems(res.data.items || []);
    } catch (err: any) {
      addToast(err.response?.data?.detail || 'فشل تحميل طلبات الإلغاء', 'error');
    } finally {
      setIsLoading(false);
    }
  }, [addToast]);

  useEffect(() => {
    fetchRequests();
  }, [fetchRequests]);

  const filteredItems = items.filter((item) => {
    if (activeTab === 'pending_approval') return item.status === 'pending_approval';
    if (activeTab === 'approved_pending_disbursement') {
      return item.status === 'approved_pending_disbursement';
    }
    return item.status === 'completed' || item.status === 'rejected' || item.status === 'withdrawn';
  });

  const pendingCount = items.filter((i) => i.status === 'pending_approval').length;
  const disburseCount = items.filter((i) => i.status === 'approved_pending_disbursement').length;

  const openApproveModal = (item: CancellationRequestItem) => {
    setApproveTarget(item);
    setApprovedRefund(Number(item.proposed_refund || 0));
    setApprovalNote('');
  };

  const handleApproveSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!approveTarget) return;
    const diffAmount =
      Number(approvedRefund.toFixed(2)) !== Number(Number(approveTarget.proposed_refund).toFixed(2));
    if (diffAmount && approvalNote.trim().length < 5) {
      addToast('يجب إدخال ملاحظة مكتوبة (5 أحرف على الأقل) عند تعديل مبلغ الاسترداد', 'error');
      return;
    }
    setIsSubmitting(true);
    try {
      await api.post(`/cancellation-requests/${approveTarget.id}/approve`, {
        approved_refund: Number(approvedRefund.toFixed(2)),
        note: approvalNote.trim() || null,
      });
      addToast('تم اعتماد طلب الإلغاء بنجاح', 'success');
      setApproveTarget(null);
      fetchRequests();
    } catch (err: any) {
      addToast(err.response?.data?.detail || 'فشل اعتماد طلب الإلغاء', 'error');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleRejectSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!rejectTarget) return;
    if (rejectionReason.trim().length < 5) {
      addToast('سبب رفض طلب الإلغاء إلزامي (5 أحرف على الأقل)', 'error');
      return;
    }
    setIsSubmitting(true);
    try {
      await api.post(`/cancellation-requests/${rejectTarget.id}/reject`, {
        reason: rejectionReason.trim(),
      });
      addToast('تم رفض طلب الإلغاء وإبقاء الحجز نشطاً', 'success');
      setRejectTarget(null);
      fetchRequests();
    } catch (err: any) {
      addToast(err.response?.data?.detail || 'فشل رفض طلب الإلغاء', 'error');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleWithdraw = async (item: CancellationRequestItem) => {
    setIsSubmitting(true);
    try {
      await api.post(`/cancellation-requests/${item.id}/withdraw`);
      addToast('تم سحب طلب الإلغاء بنجاح', 'success');
      fetchRequests();
    } catch (err: any) {
      addToast(err.response?.data?.detail || 'فشل سحب طلب الإلغاء', 'error');
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleDisburseSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!disburseTarget) return;
    setIsSubmitting(true);
    try {
      await api.post(`/cancellation-requests/${disburseTarget.id}/disburse`, {
        payment_method: disburseMethod,
        reference_number: disburseMethod === 'bank_transfer' ? (disburseRef.trim() || null) : null,
      });
      addToast('تم صرف الاسترداد المعتمد وتقييده في الوردية بنجاح', 'success');
      setDisburseTarget(null);
      fetchRequests();
    } catch (err: any) {
      addToast(err.response?.data?.detail || 'فشل صرف الاسترداد', 'error');
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl font-black text-slate-900">طلبات الإلغاء والاسترداد</h1>
          <p className="text-sm text-slate-500">
            سير العمل الثلاثي: رفع طلب الإلغاء ← اعتماد المحاسب/المدير ← صرف الاسترداد من الوردية المفتوحة
          </p>
        </div>
        <Button
          type="button"
          variant="secondary"
          size="sm"
          onClick={fetchRequests}
          icon={<RefreshCw className={`w-4 h-4 ${isLoading ? 'animate-spin' : ''}`} />}
        >
          تحديث
        </Button>
      </div>

      {/* Tabs */}
      <div className="flex flex-wrap gap-2 bg-white p-2 rounded-2xl border border-slate-200">
        <button
          type="button"
          onClick={() => setActiveTab('pending_approval')}
          className={`px-4 py-2 rounded-xl text-xs font-bold transition-colors flex items-center gap-2 ${
            activeTab === 'pending_approval'
              ? 'bg-[#1e3a8a] text-white'
              : 'text-slate-700 hover:bg-slate-100'
          }`}
        >
          <Clock className="w-4 h-4" />
          <span>بانتظار الاعتماد</span>
          <span className="px-2 py-0.5 rounded-full text-[11px] bg-amber-100 text-amber-900">
            {pendingCount}
          </span>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('approved_pending_disbursement')}
          className={`px-4 py-2 rounded-xl text-xs font-bold transition-colors flex items-center gap-2 ${
            activeTab === 'approved_pending_disbursement'
              ? 'bg-[#1e3a8a] text-white'
              : 'text-slate-700 hover:bg-slate-100'
          }`}
        >
          <DollarSign className="w-4 h-4" />
          <span>معتمد بانتظار الصرف</span>
          <span className="px-2 py-0.5 rounded-full text-[11px] bg-blue-100 text-blue-900">
            {disburseCount}
          </span>
        </button>

        <button
          type="button"
          onClick={() => setActiveTab('history')}
          className={`px-4 py-2 rounded-xl text-xs font-bold transition-colors flex items-center gap-2 ${
            activeTab === 'history'
              ? 'bg-[#1e3a8a] text-white'
              : 'text-slate-700 hover:bg-slate-100'
          }`}
        >
          <CheckCircle2 className="w-4 h-4" />
          <span>المكتملة والمرفوضة والمسحوبة</span>
        </button>
      </div>

      {/* Table */}
      <div className="bg-white rounded-2xl border border-slate-200 shadow-2xs overflow-hidden">
        {isLoading ? (
          <div className="py-20 flex flex-col items-center justify-center gap-3">
            <Spinner size="lg" />
            <p className="text-sm font-semibold text-slate-600">جارٍ تحميل طلبات الإلغاء...</p>
          </div>
        ) : filteredItems.length === 0 ? (
          <EmptyState
            title="لا توجد طلبات في هذا التبويب"
            description="تظهر هنا طلبات إلغاء الحجوزات حسب مرحلتها الحالية."
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-right text-xs sm:text-sm">
              <thead className="bg-slate-50 text-slate-700 border-b border-slate-200 font-bold">
                <tr>
                  <th className="px-3 py-3">رقم الطلب</th>
                  <th className="px-3 py-3">التذكرة / العميل</th>
                  <th className="px-3 py-3">المقترح / المعتمد</th>
                  <th className="px-3 py-3">الغرامة</th>
                  <th className="px-3 py-3">السبب والملاحظة</th>
                  <th className="px-3 py-3">مقدّم الطلب / المعتمد</th>
                  <th className="px-3 py-3">الحالة</th>
                  <th className="px-3 py-3 text-center">الإجراءات</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {filteredItems.map((item) => {
                  const statusMeta = STATUS_LABELS[item.status];
                  const isSelfAccountant =
                    role === 'accountant' && user?.id === item.requested_by;
                  const canWithdraw =
                    item.status === 'pending_approval' && user?.id === item.requested_by;

                  return (
                    <tr key={item.id} className="hover:bg-slate-50/80">
                      <td className="px-3 py-3 font-mono font-bold text-[#1e3a8a] whitespace-nowrap">
                        <div>{item.request_number}</div>
                        <div className="text-[11px] font-normal text-slate-400">
                          {new Date(item.requested_at).toLocaleString('ar-EG')}
                        </div>
                      </td>
                      <td className="px-3 py-3">
                        <div className="font-mono font-bold text-slate-800">{item.ticket_number}</div>
                        <div className="text-xs text-slate-600">{item.customer_name}</div>
                      </td>
                      <td className="px-3 py-3 whitespace-nowrap">
                        <div className="text-xs text-slate-600">
                          المقترح:{' '}
                          <span className="font-bold text-slate-800">
                            {Number(item.proposed_refund).toLocaleString()} {item.currency}
                          </span>
                        </div>
                        {item.approved_refund !== null && item.approved_refund !== undefined && (
                          <div className="text-xs text-emerald-700 font-bold">
                            المعتمد: {Number(item.approved_refund).toLocaleString()} {item.currency}
                          </div>
                        )}
                      </td>
                      <td className="px-3 py-3 whitespace-nowrap font-bold text-amber-700">
                        {Number(item.retained_penalty).toLocaleString()} {item.currency}
                      </td>
                      <td className="px-3 py-3 max-w-[240px]">
                        <p className="text-xs text-slate-800">{item.reason}</p>
                        {item.approval_note && (
                          <p className="text-[11px] text-blue-700 mt-0.5">
                            ملاحظة الاعتماد: {item.approval_note}
                          </p>
                        )}
                        {item.rejection_reason && (
                          <p className="text-[11px] text-red-600 mt-0.5">
                            سبب الرفض: {item.rejection_reason}
                          </p>
                        )}
                      </td>
                      <td className="px-3 py-3 text-xs">
                        <div>مقدّم: {item.requested_by_name}</div>
                        {item.approved_by_name && (
                          <div className="text-slate-600">معتمد: {item.approved_by_name}</div>
                        )}
                        {item.is_self_approved && (
                          <span className="inline-flex items-center gap-1 mt-1 px-2 py-0.5 rounded-full text-[10px] font-bold bg-purple-100 text-purple-800 border border-purple-200">
                            <ShieldAlert className="w-3 h-3" />
                            اعتماد ذاتي
                          </span>
                        )}
                      </td>
                      <td className="px-3 py-3 whitespace-nowrap">
                        <span
                          className={`inline-flex px-2.5 py-0.5 rounded-full text-[11px] font-bold ${statusMeta.className}`}
                        >
                          {statusMeta.label}
                        </span>
                      </td>
                      <td className="px-3 py-3 text-center whitespace-nowrap">
                        <div className="flex items-center justify-center gap-1.5 flex-wrap">
                          {item.status === 'pending_approval' && canApprove && (
                            <>
                              <Button
                                type="button"
                                size="sm"
                                variant="primary"
                                disabled={isSelfAccountant || isSubmitting}
                                title={
                                  isSelfAccountant
                                    ? 'لا يجوز اعتماد طلب قدّمته بنفسك'
                                    : 'اعتماد الطلب'
                                }
                                onClick={() => openApproveModal(item)}
                              >
                                اعتماد
                              </Button>
                              <Button
                                type="button"
                                size="sm"
                                variant="danger"
                                disabled={isSubmitting}
                                onClick={() => {
                                  setRejectTarget(item);
                                  setRejectionReason('');
                                }}
                              >
                                رفض
                              </Button>
                            </>
                          )}
                          {canWithdraw && (
                            <Button
                              type="button"
                              size="sm"
                              variant="secondary"
                              disabled={isSubmitting}
                              onClick={() => handleWithdraw(item)}
                              icon={<Undo2 className="w-3.5 h-3.5" />}
                            >
                              سحب
                            </Button>
                          )}
                          {item.status === 'approved_pending_disbursement' && (
                            <Button
                              type="button"
                              size="sm"
                              variant="primary"
                              disabled={isSubmitting || (!shiftLoading && !hasOpenShift)}
                              title={
                                !hasOpenShift
                                  ? 'يجب فتح وردية نقدية قبل الصرف'
                                  : 'صرف الاسترداد المعتمد'
                              }
                              onClick={() => {
                                setDisburseTarget(item);
                                setDisburseMethod('cash');
                                setDisburseRef('');
                              }}
                            >
                              صرف الاسترداد
                            </Button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* Approve Modal */}
      {approveTarget && (() => {
        const diffAmount =
          Number(approvedRefund.toFixed(2)) !==
          Number(Number(approveTarget.proposed_refund).toFixed(2));
        const noteTooShort = diffAmount && approvalNote.trim().length < 5;
        return (
          <Modal
            isOpen={!!approveTarget}
            onClose={() => setApproveTarget(null)}
            title={`اعتماد طلب الإلغاء (${approveTarget.request_number})`}
            description={`التذكرة ${approveTarget.ticket_number} — ${approveTarget.customer_name}`}
            size="md"
          >
            <form onSubmit={handleApproveSubmit} className="space-y-4">
              <div className="p-3 bg-slate-50 border border-slate-200 rounded-xl text-xs space-y-1">
                <div className="flex justify-between">
                  <span className="text-slate-500">المدفوع نقداً بالحجز:</span>
                  <span className="font-bold">
                    {Number(approveTarget.cash_paid_amount).toLocaleString()} {approveTarget.currency}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">المبلغ المقترح للاسترداد:</span>
                  <span className="font-bold text-blue-700">
                    {Number(approveTarget.proposed_refund).toLocaleString()} {approveTarget.currency}
                  </span>
                </div>
                <div className="flex justify-between">
                  <span className="text-slate-500">الغرامة المشتقة:</span>
                  <span className="font-bold text-amber-700">
                    {Math.max(
                      0,
                      Number(approveTarget.cash_paid_amount) - Number(approvedRefund || 0)
                    ).toLocaleString()}{' '}
                    {approveTarget.currency}
                  </span>
                </div>
              </div>

              <Input
                label={`المبلغ المعتمد للاسترداد (${approveTarget.currency})`}
                type="number"
                min={0}
                max={approveTarget.cash_paid_amount}
                step="0.01"
                required
                value={approvedRefund}
                onChange={(e) => setApprovedRefund(Number(e.target.value))}
              />

              <div>
                <label className="block text-sm font-semibold text-slate-700 mb-1">
                  ملاحظة الاعتماد{' '}
                  {diffAmount && <span className="text-red-600">* (إلزامية عند تعديل المبلغ)</span>}
                </label>
                <textarea
                  rows={2}
                  required={diffAmount}
                  value={approvalNote}
                  onChange={(e) => setApprovalNote(e.target.value)}
                  placeholder="أدخل ملاحظة توثيقية..."
                  className="w-full rounded-lg border border-slate-300 p-2 text-sm text-slate-800 focus:outline-none focus:ring-2 focus:ring-[#1e3a8a]"
                />
                {noteTooShort && (
                  <p className="text-xs text-red-600 mt-1">
                    يجب إدخال ملاحظة مكتوبة (5 أحرف على الأقل) عند تعديل مبلغ الاسترداد
                  </p>
                )}
              </div>

              <div className="flex justify-end gap-2 pt-3 border-t border-slate-100">
                <Button type="button" variant="ghost" onClick={() => setApproveTarget(null)}>
                  تراجع
                </Button>
                <Button
                  type="submit"
                  variant="primary"
                  isLoading={isSubmitting}
                  disabled={noteTooShort}
                >
                  تأكيد الاعتماد وإلغاء الحجز
                </Button>
              </div>
            </form>
          </Modal>
        );
      })()}

      {/* Reject Modal */}
      {rejectTarget && (
        <Modal
          isOpen={!!rejectTarget}
          onClose={() => setRejectTarget(null)}
          title={`رفض طلب الإلغاء (${rejectTarget.request_number})`}
          description="سيتم رفض الطلب وبقاء الحجز نشطاً دون تغيير"
          size="md"
        >
          <form onSubmit={handleRejectSubmit} className="space-y-4">
            <div>
              <label className="block text-sm font-semibold text-slate-700 mb-1">
                سبب الرفض <span className="text-red-600">* (5 أحرف على الأقل)</span>
              </label>
              <textarea
                rows={3}
                required
                value={rejectionReason}
                onChange={(e) => setRejectionReason(e.target.value)}
                placeholder="اذكر سبب رفض طلب الإلغاء..."
                className="w-full rounded-lg border border-slate-300 p-2 text-sm text-slate-800 focus:outline-none focus:ring-2 focus:ring-red-500"
              />
            </div>
            <div className="flex justify-end gap-2 pt-3 border-t border-slate-100">
              <Button type="button" variant="ghost" onClick={() => setRejectTarget(null)}>
                تراجع
              </Button>
              <Button
                type="submit"
                variant="danger"
                isLoading={isSubmitting}
                disabled={rejectionReason.trim().length < 5}
              >
                تأكيد الرفض
              </Button>
            </div>
          </form>
        </Modal>
      )}

      {/* Disburse Modal */}
      {disburseTarget && (
        <Modal
          isOpen={!!disburseTarget}
          onClose={() => setDisburseTarget(null)}
          title={`صرف استرداد الطلب (${disburseTarget.request_number})`}
          description={`المبلغ المعتمد: ${Number(disburseTarget.approved_refund || 0).toLocaleString()} ${disburseTarget.currency}`}
          size="md"
        >
          <form onSubmit={handleDisburseSubmit} className="space-y-4">
            <ShiftRequiredBanner visible={!shiftLoading && !hasOpenShift} />

            <Select
              label="قناة الصرف"
              value={disburseMethod}
              onChange={(e) => setDisburseMethod(e.target.value as 'cash' | 'bank_transfer')}
              options={[
                { value: 'cash', label: 'نقداً من الصندوق (1101)' },
                { value: 'bank_transfer', label: 'تحويل بنكي / صرافة (1102)' },
              ]}
            />

            {disburseMethod === 'bank_transfer' && (
              <Input
                label="رقم المرجع / الحوالة"
                value={disburseRef}
                onChange={(e) => setDisburseRef(e.target.value)}
                placeholder="مثال: REF-9988"
              />
            )}

            <div className="flex justify-end gap-2 pt-3 border-t border-slate-100">
              <Button type="button" variant="ghost" onClick={() => setDisburseTarget(null)}>
                تراجع
              </Button>
              <Button
                type="submit"
                variant="primary"
                isLoading={isSubmitting}
                disabled={!shiftLoading && !hasOpenShift}
              >
                تأكيد الصرف وإصدار السند
              </Button>
            </div>
          </form>
        </Modal>
      )}
    </div>
  );
}

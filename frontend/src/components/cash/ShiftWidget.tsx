/**
 * ShiftWidget — مؤشر حالة الوردية النقدية متعدد العملات في الترويسة
 * يعرض شارة مع زر لفتح/إغلاق وردية الصندوق وجرد العملات الثلاث (YER / SAR / USD)
 */
import React, { useEffect, useState, useCallback } from 'react';
import { Clock, DollarSign, X, CheckCircle, AlertTriangle, Loader2 } from 'lucide-react';
import api from '../../services/api';
import { useUIStore } from '../../context/uiStore';
import {
  ActiveShiftInfo,
  ActiveShiftState,
  CurrencyBalanceSummary,
  SHIFT_OPEN_MODAL_EVENT,
  notifyShiftStatusChanged,
} from '../../hooks/useActiveShift';

const CURRENCIES: Array<{ code: 'YER' | 'SAR' | 'USD'; label: string; step: string }> = [
  { code: 'YER', label: 'ريال يمني (YER)', step: '100' },
  { code: 'SAR', label: 'ريال سعودي (SAR)', step: '10' },
  { code: 'USD', label: 'دولار أمريكي (USD)', step: '1' },
];

export function ShiftWidget() {
  const addToast = useUIStore((s) => s.addToast);
  const [shiftState, setShiftState] = useState<ActiveShiftState>({ active: false, shift: null });
  const [loading] = useState(false);
  const [showModal, setShowModal] = useState<'open' | 'close' | null>(null);

  // Open shift form state (3 currencies)
  const [startingYer, setStartingYer] = useState('0');
  const [startingSar, setStartingSar] = useState('0');
  const [startingUsd, setStartingUsd] = useState('0');

  // Close shift form state (3 currencies)
  const [actualYer, setActualYer] = useState('');
  const [actualSar, setActualSar] = useState('0');
  const [actualUsd, setActualUsd] = useState('0');
  const [closeNotes, setCloseNotes] = useState('');
  const [submitting, setSubmitting] = useState(false);

  const fetchShiftStatus = useCallback(async () => {
    try {
      const res = await api.get('/finance/shifts/active');
      setShiftState(res.data);
    } catch {
      // Silent fail
    }
  }, []);

  useEffect(() => {
    fetchShiftStatus();
    const interval = setInterval(fetchShiftStatus, 180_000);
    const onOpenModal = () => setShowModal('open');
    window.addEventListener(SHIFT_OPEN_MODAL_EVENT, onOpenModal);
    return () => {
      clearInterval(interval);
      window.removeEventListener(SHIFT_OPEN_MODAL_EVENT, onOpenModal);
    };
  }, [fetchShiftStatus]);

  const handleOpenShift = async () => {
    setSubmitting(true);
    try {
      const res = await api.post('/finance/shifts/open', {
        starting_balance: parseFloat(startingYer) || 0,
        starting_balance_sar: parseFloat(startingSar) || 0,
        starting_balance_usd: parseFloat(startingUsd) || 0,
      });
      addToast(`تم فتح الوردية ${res.data.shift_number} بنجاح ✅`, 'success');
      setShowModal(null);
      await fetchShiftStatus();
      notifyShiftStatusChanged();
    } catch (e: any) {
      addToast(e.response?.data?.detail || 'فشل فتح الوردية', 'error');
    } finally {
      setSubmitting(false);
    }
  };

  const handleCloseShift = async () => {
    if (!shiftState.shift) return;
    if (actualYer === '') {
      addToast('يجب إدخال النقدية الفعلية بالريال اليمني عند الجرد', 'error');
      return;
    }
    const vYer = parseFloat(actualYer);
    const vSar = parseFloat(actualSar || '0');
    const vUsd = parseFloat(actualUsd || '0');
    if (vYer < 0 || vSar < 0 || vUsd < 0) {
      addToast('لا يمكن أن تكون النقدية الفعلية سالبة؛ أدخل 0 أو قيمة موجبة', 'error');
      return;
    }
    setSubmitting(true);
    try {
      const res = await api.post('/finance/shifts/close', {
        shift_id: shiftState.shift.id,
        actual_cash: parseFloat(actualYer) || 0,
        actual_cash_sar: parseFloat(actualSar) || 0,
        actual_cash_usd: parseFloat(actualUsd) || 0,
        notes: closeNotes || null,
      });
      const diffYer = Number(res.data.difference || 0);
      const diffSar = Number(res.data.balances_by_currency?.SAR?.difference || 0);
      const diffUsd = Number(res.data.balances_by_currency?.USD?.difference || 0);
      addToast(
        `تم إغلاق الوردية ${res.data.shift_number} ✅ | الفروق: YER ${diffYer.toLocaleString()} | SAR ${diffSar.toLocaleString()} | USD ${diffUsd.toLocaleString()}`,
        'success'
      );
      setShowModal(null);
      setActualYer('');
      setActualSar('0');
      setActualUsd('0');
      setCloseNotes('');
      await fetchShiftStatus();
      notifyShiftStatusChanged();
    } catch (e: any) {
      addToast(e.response?.data?.detail || 'فشل إغلاق الوردية', 'error');
    } finally {
      setSubmitting(false);
    }
  };

  const getCurrencySummary = (code: 'YER' | 'SAR' | 'USD'): CurrencyBalanceSummary => {
    if (shiftState.shift?.balances_by_currency?.[code]) {
      return shiftState.shift.balances_by_currency[code];
    }
    if (code === 'YER' && shiftState.shift) {
      return {
        starting: shiftState.shift.starting_balance,
        total_in: shiftState.shift.total_in,
        total_out: shiftState.shift.total_out,
        current_system_balance: shiftState.shift.current_system_balance,
      };
    }
    return { starting: 0, total_in: 0, total_out: 0, current_system_balance: 0 };
  };

  const actualMap = {
    YER: actualYer,
    SAR: actualSar,
    USD: actualUsd,
  };

  return (
    <>
      {/* Shift Status Badge */}
      <div className="flex items-center gap-2">
        {loading ? (
          <Loader2 className="w-4 h-4 animate-spin text-slate-400" />
        ) : shiftState.active && shiftState.shift ? (
          <div className="flex items-center gap-1.5">
            {shiftState.shift.stale && (
              <span
                className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-amber-100 border border-amber-300 text-[11px] font-bold text-amber-900"
                title="هذه الوردية مفتوحة منذ يوم سابق، يُنصح بإغلاقها"
              >
                <AlertTriangle className="w-3.5 h-3.5 text-amber-600 shrink-0" />
                <span className="hidden md:inline">هذه الوردية مفتوحة منذ يوم سابق، يُنصح بإغلاقها</span>
                <span className="md:hidden">وردية قديمة</span>
              </span>
            )}
            <button
              onClick={() => {
                setActualYer('');
                setActualSar('0');
                setActualUsd('0');
                setShowModal('close');
              }}
              className={`flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg border transition-colors cursor-pointer ${
                shiftState.shift.stale
                  ? 'bg-amber-50 border-amber-300 hover:bg-amber-100'
                  : 'bg-emerald-50 border-emerald-200 hover:bg-emerald-100'
              }`}
              title="إغلاق الوردية"
            >
              <span className={`w-2 h-2 rounded-full animate-pulse ${shiftState.shift.stale ? 'bg-amber-500' : 'bg-emerald-500'}`} />
              <span className={`text-[11px] font-bold hidden sm:inline ${shiftState.shift.stale ? 'text-amber-800' : 'text-emerald-700'}`}>
                {shiftState.shift.shift_number}
              </span>
              <Clock className={`w-3.5 h-3.5 ${shiftState.shift.stale ? 'text-amber-600' : 'text-emerald-600'}`} />
            </button>
          </div>
        ) : (
          <button
            onClick={() => setShowModal('open')}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-amber-50 border border-amber-300 hover:bg-amber-100 transition-colors cursor-pointer shadow-sm"
            title="لا توجد وردية مفتوحة — اضغط لفتح وردية"
          >
            <AlertTriangle className="w-3.5 h-3.5 text-amber-600" />
            <span className="text-[11px] font-bold text-amber-900">فتح وردية</span>
          </button>
        )}
      </div>

      {/* ─── Open Shift Modal (Multi-Currency) ─────────────────────────── */}
      {showModal === 'open' && (
        <div className="fixed inset-0 z-[100] flex items-center justify-center bg-black/40 backdrop-blur-sm p-4">
          <div className="bg-white rounded-2xl shadow-2xl w-full max-w-md p-6 animate-in fade-in zoom-in-95 duration-200">
            <div className="flex items-center justify-between mb-5">
              <h2 className="text-lg font-bold text-slate-900 flex items-center gap-2">
                <DollarSign className="w-5 h-5 text-emerald-600" />
                فتح وردية نقدية جديدة (متعددة العملات)
              </h2>
              <button onClick={() => setShowModal(null)} className="p-1 rounded-lg hover:bg-slate-100">
                <X className="w-5 h-5 text-slate-500" />
              </button>
            </div>

            <div className="space-y-4">
              <div>
                <label className="block text-sm font-medium text-slate-700 mb-1">
                  العهدة الافتتاحية — ريال يمني (YER)
                </label>
                <input
                  type="number"
                  min="0"
                  step="100"
                  value={startingYer}
                  onChange={(e) => setStartingYer(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-[#1e3a8a]"
                  placeholder="0.00"
                />
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-sm font-medium text-slate-700 mb-1">
                    ريال سعودي (SAR)
                  </label>
                  <input
                    type="number"
                    min="0"
                    step="10"
                    value={startingSar}
                    onChange={(e) => setStartingSar(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-[#1e3a8a]"
                    placeholder="0.00"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium text-slate-700 mb-1">
                    دولار أمريكي (USD)
                  </label>
                  <input
                    type="number"
                    min="0"
                    step="1"
                    value={startingUsd}
                    onChange={(e) => setStartingUsd(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-[#1e3a8a]"
                    placeholder="0.00"
                  />
                </div>
              </div>

              <p className="text-xs text-slate-500">
                أدخل المبالغ النقدية الموجودة فعلياً في الصندوق لكل عملة عند بدء الوردية.
              </p>

              <button
                onClick={handleOpenShift}
                disabled={submitting}
                className="w-full py-3 rounded-xl bg-[#1e3a8a] text-white font-bold text-sm hover:bg-[#1e3a8a]/90 transition-colors disabled:opacity-60 flex items-center justify-center gap-2"
              >
                {submitting ? <Loader2 className="w-4 h-4 animate-spin" /> : <DollarSign className="w-4 h-4" />}
                {submitting ? 'جاري الفتح...' : 'فتح الوردية الآن'}
              </button>
            </div>
          </div>
        </div>
      )}

      {/* ─── Close Shift Modal (Multi-Currency) ────────────────────────── */}
      {showModal === 'close' && shiftState.shift && (
        <div className="fixed inset-0 z-[100] flex items-center justify-center bg-black/40 backdrop-blur-sm p-4 overflow-y-auto">
          <div className="bg-white rounded-2xl shadow-2xl w-full max-w-2xl p-6 animate-in fade-in zoom-in-95 duration-200 my-8">
            <div className="flex items-center justify-between mb-5">
              <h2 className="text-lg font-bold text-slate-900 flex items-center gap-2">
                <Clock className="w-5 h-5 text-amber-600" />
                إغلاق وجرد الوردية — {shiftState.shift.shift_number}
              </h2>
              <button onClick={() => setShowModal(null)} className="p-1 rounded-lg hover:bg-slate-100">
                <X className="w-5 h-5 text-slate-500" />
              </button>
            </div>

            {/* Multi-Currency Summary Cards */}
            {shiftState.shift.stale && (
              <div className="mb-4 flex items-center gap-2 rounded-xl border border-amber-300 bg-amber-50 px-3.5 py-2.5 text-xs font-bold text-amber-900">
                <AlertTriangle className="w-4 h-4 text-amber-600 shrink-0" />
                <span>هذه الوردية مفتوحة منذ يوم سابق، يُنصح بإغلاقها</span>
              </div>
            )}
            <div className="grid grid-cols-1 md:grid-cols-3 gap-3 mb-5">
              {CURRENCIES.map(({ code }) => {
                const summary = getCurrencySummary(code);
                const expectedCash = summary.expected_cash ?? summary.current_system_balance;
                const refundsOut = summary.refunds_out ?? 0;
                const mainBoxFunding = summary.main_box_funding ?? 0;
                const actualVal = parseFloat(actualMap[code] || '0');
                const diff = actualVal - expectedCash;
                const hasActual = actualMap[code] !== '';
                return (
                  <div key={code} className="border border-slate-200 rounded-xl p-3 bg-slate-50/70">
                    <div className="flex items-center justify-between mb-2">
                      <span className="text-xs font-bold text-slate-800">{code}</span>
                      <span className="text-[10px] text-slate-500">افتتاح: {summary.starting.toLocaleString()}</span>
                    </div>
                    <div className="text-xs space-y-1 text-slate-600 mb-2">
                      <div className="flex justify-between">
                        <span>مقبوض نقداً:</span>
                        <span className="font-semibold text-emerald-700">+{summary.total_in.toLocaleString()}</span>
                      </div>
                      <div className="flex justify-between">
                        <span>منصرف نقداً:</span>
                        <span className="font-semibold text-rose-700">-{summary.total_out.toLocaleString()}</span>
                      </div>
                      <div className="flex justify-between">
                        <span>المستردات المدفوعة:</span>
                        <span className="font-semibold text-amber-700">{refundsOut.toLocaleString()}</span>
                      </div>
                      {mainBoxFunding > 0 && (
                        <div className="flex justify-between text-indigo-700 font-semibold">
                          <span>تمويل من الصندوق الرئيسي:</span>
                          <span>{mainBoxFunding.toLocaleString()}</span>
                        </div>
                      )}
                      <div className="flex justify-between border-t border-slate-200 pt-1">
                        <span className="font-bold text-slate-800">الرصيد المتوقع في الدرج:</span>
                        <span className="font-bold text-blue-700">{expectedCash.toLocaleString()}</span>
                      </div>
                    </div>
                    {hasActual && (
                      <div
                        className={`text-[11px] font-bold px-2 py-1 rounded-lg flex items-center gap-1 ${
                          diff === 0
                            ? 'bg-emerald-100 text-emerald-800'
                            : diff > 0
                            ? 'bg-blue-100 text-blue-800'
                            : 'bg-red-100 text-red-800'
                        }`}
                      >
                        {diff === 0 ? (
                          <CheckCircle className="w-3.5 h-3.5 shrink-0" />
                        ) : (
                          <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                        )}
                        <span>
                          {diff === 0
                            ? 'متطابق ✅'
                            : diff > 0
                            ? `فائض +${diff.toLocaleString()}`
                            : `عجز -${Math.abs(diff).toLocaleString()}`}
                        </span>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>

            <div className="space-y-4">
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">
                    النقدية الفعلية (YER) <span className="text-red-500">*</span>
                  </label>
                  <input
                    type="number"
                    min="0"
                    step="100"
                    value={actualYer}
                    onChange={(e) => setActualYer(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-[#1e3a8a]"
                    placeholder="0.00"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">
                    النقدية الفعلية (SAR)
                  </label>
                  <input
                    type="number"
                    min="0"
                    step="10"
                    value={actualSar}
                    onChange={(e) => setActualSar(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-[#1e3a8a]"
                    placeholder="0.00"
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-slate-700 mb-1">
                    النقدية الفعلية (USD)
                  </label>
                  <input
                    type="number"
                    min="0"
                    step="1"
                    value={actualUsd}
                    onChange={(e) => setActualUsd(e.target.value)}
                    className="w-full rounded-xl border border-slate-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-[#1e3a8a]"
                    placeholder="0.00"
                  />
                </div>
              </div>

              <div>
                <label className="block text-sm font-medium text-slate-700 mb-1">ملاحظات التسليم</label>
                <textarea
                  value={closeNotes}
                  onChange={(e) => setCloseNotes(e.target.value)}
                  rows={2}
                  className="w-full rounded-xl border border-slate-300 px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-[#1e3a8a]"
                  placeholder="أي ملاحظات عند تسليم الوردية..."
                />
              </div>

              <button
                onClick={handleCloseShift}
                disabled={submitting || actualYer === ''}
                className="w-full py-3 rounded-xl bg-amber-600 text-white font-bold text-sm hover:bg-amber-700 transition-colors disabled:opacity-60 flex items-center justify-center gap-2"
              >
                {submitting ? <Loader2 className="w-4 h-4 animate-spin" /> : <Clock className="w-4 h-4" />}
                {submitting ? 'جاري الإغلاق...' : 'إغلاق الوردية وتسليمها'}
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}

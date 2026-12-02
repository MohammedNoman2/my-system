import React, { useState, useRef, useEffect, useMemo } from 'react';
import { Printer, Download, Loader2 } from 'lucide-react';
import { Modal } from '../common/Modal';
import { Button } from '../common/Button';
import api from '../../services/api';

interface BookingPrintModalProps {
  bookingId?: number | null;
  bookingIds?: number[];
  isOpen: boolean;
  onClose: () => void;
}

export function BookingPrintModal({
  bookingId,
  bookingIds,
  isOpen,
  onClose,
}: BookingPrintModalProps) {
  const effectiveIds = useMemo(() => {
    if (bookingIds && bookingIds.length > 0) return bookingIds;
    if (bookingId) return [bookingId];
    return [];
  }, [bookingId, bookingIds]);

  const idsParam = useMemo(() => effectiveIds.join(','), [effectiveIds]);

  const [printMode, setPrintMode] = useState<'thermal' | 'a4'>('thermal');
  const [htmlContent, setHtmlContent] = useState<string>('');
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const iframeRef = useRef<HTMLIFrameElement>(null);

  // Fetch all tickets in a single batch document via Axios (carries auth cookies automatically)
  useEffect(() => {
    if (effectiveIds.length === 0 || !isOpen) return;

    let cancelled = false;
    setIsLoading(true);
    setError(null);
    setHtmlContent('');

    api
      .get('/bookings/print-batch', {
        params: { ids: idsParam, mode: printMode, format: 'html' },
      })
      .then((res) => {
        if (cancelled) return;
        setHtmlContent(res.data as string);
      })
      .catch((err) => {
        if (cancelled) return;
        const msg =
          err.response?.data?.detail ||
          `فشل تحميل السند (${err.response?.status || 'خطأ شبكة'})`;
        setError(msg);
      })
      .finally(() => {
        if (!cancelled) setIsLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [effectiveIds.length, idsParam, isOpen, printMode]);

  if (effectiveIds.length === 0) return null;

  const handlePrint = () => {
    if (iframeRef.current?.contentWindow) {
      iframeRef.current.contentWindow.focus();
      iframeRef.current.contentWindow.print();
    }
  };

  const handleDownloadPdf = () => {
    window.open(
      `/api/bookings/print-batch?ids=${encodeURIComponent(idsParam)}&mode=${printMode}&format=pdf`,
      '_blank'
    );
  };

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title={
        effectiveIds.length > 1
          ? `معاينة وطباعة تذاكر الدفعة (${effectiveIds.length} تذاكر)`
          : 'معاينة وطباعة سند الحجز الرسمي'
      }
      description="اختر صيغة الطباعة المناسبة (سند حراري 210mm × 73mm أو قياس A4 رسمي)"
      size="xl"
    >
      <div className="space-y-4">
        {/* Toolbar */}
        <div className="flex flex-wrap items-center justify-between gap-3 p-3 bg-slate-50 rounded-xl border border-slate-200">
          <div className="flex items-center gap-2">
            <span className="text-xs font-bold text-slate-700">نوع السند:</span>
            <button
              type="button"
              onClick={() => setPrintMode('thermal')}
              className={`px-3 py-1.5 text-xs font-semibold rounded-lg transition-colors ${
                printMode === 'thermal'
                  ? 'bg-[#1e3a8a] text-white shadow-sm'
                  : 'bg-white text-slate-700 hover:bg-slate-100 border border-slate-200'
              }`}
            >
              حراري (210mm × 73mm أفقي)
            </button>
            <button
              type="button"
              onClick={() => setPrintMode('a4')}
              className={`px-3 py-1.5 text-xs font-semibold rounded-lg transition-colors ${
                printMode === 'a4'
                  ? 'bg-[#1e3a8a] text-white shadow-sm'
                  : 'bg-white text-slate-700 hover:bg-slate-100 border border-slate-200'
              }`}
            >
              ورق رسمي (A4 Standard)
            </button>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleDownloadPdf}
              disabled={isLoading || !!error || !htmlContent}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold text-slate-700 bg-white border border-slate-200 rounded-lg hover:bg-slate-50 transition-colors disabled:opacity-50"
              title="فتح أو حفظ ملف PDF مباشرة"
            >
              <Download className="w-3.5 h-3.5 text-slate-500" />
              حفظ PDF
            </button>
            <Button
              type="button"
              variant="primary"
              size="sm"
              onClick={handlePrint}
              disabled={isLoading || !!error || !htmlContent}
              icon={<Printer className="w-4 h-4" />}
            >
              {effectiveIds.length > 1
                ? `طباعة (${effectiveIds.length} تذاكر)`
                : 'طباعة'}
            </Button>
          </div>
        </div>

        {/* Preview Area */}
        <div className="border border-slate-200 rounded-xl overflow-auto bg-slate-200 h-[520px] flex justify-center">
          {isLoading && (
            <div className="flex flex-col items-center justify-center gap-3 text-slate-500 my-auto">
              <Loader2 className="w-8 h-8 animate-spin" />
              <span className="text-sm">جاري تحميل التذاكر...</span>
            </div>
          )}

          {error && !isLoading && (
            <div className="flex flex-col items-center justify-center gap-3 text-red-600 p-6 text-center my-auto">
              <div className="w-12 h-12 rounded-full bg-red-50 flex items-center justify-center">
                <span className="text-2xl">⚠️</span>
              </div>
              <p className="text-sm font-semibold">فشل تحميل السند</p>
              <p className="text-xs text-red-500">{error}</p>
            </div>
          )}

          {!isLoading && !error && htmlContent && (
            <iframe
              ref={iframeRef}
              srcDoc={htmlContent}
              title={
                effectiveIds.length > 1
                  ? `طباعة التذاكر (${effectiveIds.length})`
                  : 'سند الحجز'
              }
              className={`h-full bg-white shadow-sm ${
                printMode === 'thermal' ? 'w-[830px] min-w-[830px]' : 'w-full'
              }`}
            />
          )}
        </div>
      </div>
    </Modal>
  );
}

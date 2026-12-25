const PYDANTIC_VALUE_ERROR_PREFIX = /^Value error,\s*/i;

/**
 * تطبيع أي قيمة خطأ (خصوصاً مصفوفات وكائنات FastAPI/Pydantic 422)
 * إلى نص عربي آمن 100% للعرض في React وToast دون التسبب في أخطاء تصيير.
 */
export function normalizeErrorMessage(
  input: unknown,
  fallback = 'حدث خطأ غير متوقع'
): string {
  if (typeof input === 'string') {
    const cleaned = input.replace(PYDANTIC_VALUE_ERROR_PREFIX, '').trim();
    return cleaned || fallback;
  }

  if (Array.isArray(input)) {
    const parts = input
      .map((item) => normalizeErrorMessage(item, ''))
      .filter((msg) => msg.length > 0);
    return parts.length > 0 ? parts.join(' — ') : fallback;
  }

  if (input !== null && typeof input === 'object') {
    const record = input as Record<string, unknown>;
    if ('detail' in record && record.detail !== undefined && record.detail !== null) {
      return normalizeErrorMessage(record.detail, fallback);
    }
    if ('msg' in record && record.msg !== undefined && record.msg !== null) {
      return normalizeErrorMessage(record.msg, fallback);
    }
    if ('message' in record && record.message !== undefined && record.message !== null) {
      return normalizeErrorMessage(record.message, fallback);
    }
  }

  return fallback;
}

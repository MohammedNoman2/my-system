"""دالة مساعدة مشتركة لفتح وردية للمستخدم في إعداد الاختبارات القائمة دون تعطيل قاعدة الوردية الإلزامية."""
from decimal import Decimal
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.cash_shift import CashShift
from app.services.shift_service import get_active_shift, open_shift


async def ensure_open_shift(
    db: AsyncSession,
    user_id: int,
    starting_balance: Decimal = Decimal("0.00"),
) -> CashShift:
    existing = await get_active_shift(db, user_id, raise_if_none=False)
    if existing:
        return existing
    shift = await open_shift(db, user_id=user_id, starting_balance=starting_balance)
    await db.commit()
    return shift

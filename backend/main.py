import os
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from slowapi.errors import RateLimitExceeded
from sqlalchemy import select
from app.api.routes import (
    auth,
    bookings,
    cancellation_requests,
    customers,
    dashboard,
    finance,
    ocr,
    reports,
    settings as settings_route,
    suppliers,
)
from app.core.config import settings
from app.core.database import AsyncSessionLocal, Base, engine
from app.core.security import get_password_hash, verify_password
from app.middleware.csrf import CSRFMiddleware
from app.middleware.rate_limit import limiter
from app.models import ExchangeRate, Settings, User, UserRole
from app.services.counter_service import init_reference_counters


async def seed_initial_data(session) -> None:
    """تهيئة العدادات والمستخدمين والإعدادات الأولية حسب بيئة التشغيل."""
    # 1. Initialize Reference Counters
    await init_reference_counters(session)

    is_production = (settings.ENVIRONMENT or "").strip().lower() == "production"

    if is_production:
        # في وضع الإنتاج: يُمنع بقاء أي مستخدم بكلمة مرور افتراضية، ولا تُنشأ حسابات تجريبية
        all_users_res = await session.execute(select(User))
        existing_users = all_users_res.scalars().all()
        for u in existing_users:
            for weak_pw in ("admin123", "employee123", "accountant123"):
                if verify_password(weak_pw, u.password_hash):
                    raise RuntimeError(
                        f"خطأ أمني حرج في وضع الإنتاج: المستخدم '{u.username}' ما زال يستخدم كلمة مرور افتراضية؛ يجب تغيير كلمة المرور قبل التشغيل."
                    )

        has_admin = any(u.role == UserRole.ADMIN for u in existing_users)
        if not has_admin:
            init_user = (
                settings.INITIAL_ADMIN_USERNAME
                if settings.INITIAL_ADMIN_USERNAME is not None
                else os.getenv("INITIAL_ADMIN_USERNAME")
            )
            init_pass = (
                settings.INITIAL_ADMIN_PASSWORD
                if settings.INITIAL_ADMIN_PASSWORD is not None
                else os.getenv("INITIAL_ADMIN_PASSWORD")
            )
            init_user_clean = (init_user or "").strip()
            if (
                not init_user_clean
                or not init_pass
                or len(init_pass) < 12
                or init_pass in ("admin123", "employee123", "accountant123")
            ):
                raise RuntimeError(
                    "لا يوجد مدير في وضع الإنتاج: اضبط INITIAL_ADMIN_USERNAME و INITIAL_ADMIN_PASSWORD (12 حرفاً على الأقل)"
                )
            admin = User(
                username=init_user_clean,
                password_hash=get_password_hash(init_pass),
                full_name="مدير النظام",
                role=UserRole.ADMIN,
                is_active=True,
            )
            session.add(admin)
    else:
        # 2. Initialize default Admin user if none exists (development/test only)
        res = await session.execute(select(User).where(User.username == "admin"))
        admin = res.scalar_one_or_none()
        if not admin:
            admin = User(
                username="admin",
                password_hash=get_password_hash("admin123"),
                full_name="مدير النظام الرئيسي",
                role=UserRole.ADMIN,
                email="admin@alamalnaql.com",
                phone_number="778699440",
                is_active=True,
            )
            session.add(admin)

        # 3. Initialize default Employee user for testing (development/test only)
        emp_res = await session.execute(select(User).where(User.username == "employee"))
        emp = emp_res.scalar_one_or_none()
        if not emp:
            emp = User(
                username="employee",
                password_hash=get_password_hash("employee123"),
                full_name="أحمد الموظف",
                role=UserRole.EMPLOYEE,
                email="employee@alamalnaql.com",
                phone_number="771609217",
                is_active=True,
            )
            session.add(emp)

        # 4. Initialize default Accountant user for testing (development/test only)
        acc_res = await session.execute(select(User).where(User.username == "accountant"))
        acc = acc_res.scalar_one_or_none()
        if not acc:
            acc = User(
                username="accountant",
                password_hash=get_password_hash("accountant123"),
                full_name="سالم المحاسب",
                role=UserRole.ACCOUNTANT,
                email="accountant@alamalnaql.com",
                phone_number="771292978",
                is_active=True,
            )
            session.add(acc)

    # 5. Initialize Office Settings with Tagline
    s_res = await session.execute(select(Settings).limit(1))
    office_s = s_res.scalar_one_or_none()
    if not office_s:
        office_s = Settings(
            office_name="عالم النقل",
            tagline="للسفريات والنقل البري والتخليص",
            address="صنعاء - الستين الجنوبي - جوار فندق أبراج النيل",
            phone_numbers="778699440 - 771609217 - 771292978 01601217",
            email="info@alamalnaql.com",
            website="www.alamalnaql.com",
            default_currency="YER",
            footer_text="عالم النقل للسفريات - ثقتكم رصيدنا الأعلى",
        )
        session.add(office_s)

    # 6. Initialize Exchange Rates
    ex_res = await session.execute(select(ExchangeRate).limit(1))
    if not ex_res.scalars().first():
        session.add_all([
            ExchangeRate(from_currency="USD", to_currency="YER", rate=Decimal("530.0000")),
            ExchangeRate(from_currency="SAR", to_currency="YER", rate=Decimal("140.0000")),
            ExchangeRate(from_currency="USD", to_currency="SAR", rate=Decimal("3.7500")),
        ])

    await session.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Create tables if not present
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    # Initialize default data in a session
    async with AsyncSessionLocal() as session:
        await seed_initial_data(session)

    yield
    # Shutdown logic
    await engine.dispose()


app = FastAPI(
    title=settings.APP_NAME,
    description="منصة الحجوزات المتقدمة (ARP) لمكاتب السفر والسياحة",
    version="2.1.0",
    lifespan=lifespan,
)

# Slowapi state and Arabic 429 exception handler (in-memory, no Redis required)
async def arabic_rate_limit_handler(request: Request, exc: RateLimitExceeded):
    return JSONResponse(
        status_code=429,
        content={"detail": "تم تجاوز الحد المسموح لمحاولات الطلب، يرجى الانتظار دقيقة ثم المحاولة مجدداً."},
    )


app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, arabic_rate_limit_handler)

# CORS
origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://localhost:80",
    "http://localhost",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# CSRF Middleware
app.add_middleware(CSRFMiddleware)

import logging
from datetime import datetime
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

api_logger = logging.getLogger("arp.http")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)


@app.exception_handler(StarletteHTTPException)
async def custom_http_exception_handler(request: Request, exc: StarletteHTTPException):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    api_logger.warning(f"[{ts}] HTTP {exc.status_code} on {request.method} {request.url.path} -> {exc.detail}")
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=getattr(exc, "headers", None) or None,
    )


@app.exception_handler(RequestValidationError)
async def custom_validation_exception_handler(request: Request, exc: RequestValidationError):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    safe_errors = jsonable_encoder(exc.errors())
    api_logger.warning(f"[{ts}] HTTP 422 Validation Error on {request.method} {request.url.path} -> {safe_errors}")
    return JSONResponse(status_code=422, content={"detail": safe_errors})


@app.get("/api/health", tags=["Health"])
async def health_check():
    return {"status": "ok", "app": settings.APP_NAME, "version": "2.1.0"}


# Mount Static Files (Cairo fonts, uploads, etc.)
app.mount(
    "/static",
    StaticFiles(directory=str(Path(__file__).resolve().parent / "app" / "static")),
    name="static",
)

# Mount Routers
app.include_router(auth.router, prefix=settings.API_V1_STR)
app.include_router(dashboard.router, prefix=settings.API_V1_STR)
app.include_router(bookings.router, prefix=settings.API_V1_STR)
app.include_router(cancellation_requests.router, prefix=settings.API_V1_STR)
app.include_router(finance.router, prefix=settings.API_V1_STR)
app.include_router(customers.router, prefix=settings.API_V1_STR)
app.include_router(suppliers.router, prefix=settings.API_V1_STR)
app.include_router(reports.router, prefix=settings.API_V1_STR)
app.include_router(settings_route.router, prefix=settings.API_V1_STR)
app.include_router(ocr.router, prefix=settings.API_V1_STR)

"""Server-rendered Jinja2 + HTMX UI routes for PIMS."""

from __future__ import annotations

import json
import tempfile
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

from fastapi import APIRouter, Depends, File, Form, Path as ApiPath, Query, Request, Response, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.core.exceptions import (
    AuthenticationError,
    ConflictError,
    InactiveUserError,
    NotFoundError,
    RateLimitExceededError,
    ValidationDomainError,
)
from app.core.limits import MAX_PAGE, MAX_SQLITE_INT
from app.core.security import LoginRateLimiter, create_session_token
from app.database import get_db
from app.dependencies import (
    get_app_settings,
    get_client_ip,
    get_optional_user,
    get_rate_limiter,
)
from app.models import AuditLog, Batch, Medicine, Supplier, User
from app.schemas.auth import UserCreateRequest, UserUpdateRequest
from app.schemas.batch import BatchCreateRequest
from app.schemas.medicine import MedicineCreateRequest, MedicineUpdateRequest
from app.schemas.stock import (
    StockAdjustRequest,
    StockDispenseRequest,
    StockMovementCreateRequest,
)
from app.schemas.supplier import SupplierCreateRequest, SupplierUpdateRequest
from app.services import (
    alert_service,
    auth_service,
    batch_service,
    data_service,
    medicine_service,
    stock_service,
    supplier_service,
)
from app.services.data_service import CsvImportValidationError
from app.services.legacy_migration import migrate_legacy_db
from app.services.ui_charts import (
    build_expiry_donut_chart,
    build_form_distribution_chart,
    build_movement_trend_chart,
)

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter(include_in_schema=False)

ALLOWED_SORT_FIELDS = {
    "name",
    "form",
    "reorder_level",
    "total_quantity",
    "earliest_expiry",
    "created_at",
    "updated_at",
}


class UiAuthRequiredError(Exception):
    """Raised when an unauthenticated user requests a protected HTML route."""

    def __init__(self, next_url: str = "/") -> None:
        super().__init__("Authentication required")
        self.next_url = next_url


class UiPasswordResetRequiredError(Exception):
    """Raised when an admin with must_reset_password=True requests a protected UI route."""

    def __init__(self) -> None:
        super().__init__("Password reset required")


def _safe_next_url(next_url: str | None) -> str:
    if not next_url:
        return "/"
    candidate = next_url.strip()
    if candidate.startswith("/") and not candidate.startswith("//"):
        return candidate
    return "/"


def _is_htmx(request: Request) -> bool:
    return request.headers.get("HX-Request", "").lower() == "true"


def get_ui_user(
    request: Request,
    user: User | None = Depends(get_optional_user),
) -> User:
    """Require an authenticated user for HTML routes, redirecting to /login otherwise."""
    if user is None:
        target = request.url.path
        if request.url.query:
            target = f"{target}?{request.url.query}"
        raise UiAuthRequiredError(next_url=_safe_next_url(target))
    if (
        user.role == "admin"
        and user.must_reset_password
        and request.url.path not in ("/account/password", "/account/force-password", "/logout")
    ):
        raise UiPasswordResetRequiredError()
    return user


def _hx_trigger_header(payload: dict[str, Any]) -> dict[str, str]:
    return {"HX-Trigger": json.dumps(payload)}


def _parse_optional_int(raw: str | None) -> int | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        val = int(cleaned)
        return val if 1 <= val <= MAX_SQLITE_INT else None
    except ValueError:
        return None


def _parse_active_status(raw: str | None) -> tuple[str, bool | None]:
    cleaned = (raw or "true").strip().lower()
    if cleaned == "false":
        return "false", False
    if cleaned == "all":
        return "all", None
    return "true", True


def _parse_bool_flag(raw: str | None) -> bool:
    if raw is None:
        return False
    return raw.strip().lower() in ("true", "1", "on", "yes")


def _extract_validation_message(exc: ValidationError) -> str:
    errors = exc.errors()
    if not errors:
        return "Please check the submitted form values."
    first = errors[0]
    loc = ".".join(str(part) for part in first.get("loc", ()) if part != "__root__")
    msg = str(first.get("msg", "Invalid value"))
    if msg.startswith("Value error, "):
        msg = msg[len("Value error, ") :]
    return f"{loc}: {msg}" if loc else msg


def _sidebar_alert_context(db: Session) -> dict[str, Any]:
    overview = alert_service.get_alerts_overview(db)
    summary = overview.summary
    critical = (summary.out_of_stock_count + summary.expired_count) > 0
    return {
        "alert_badge_count": summary.total_alerts,
        "alert_badge_critical": critical,
    }


def _base_context(
    request: Request,
    db: Session,
    current_user: User,
    app_settings: Settings,
    *,
    active_nav: str,
    topbar_query: str = "",
) -> dict[str, Any]:
    ctx: dict[str, Any] = {
        "request": request,
        "current_user": current_user,
        "app_name": app_settings.app_name,
        "app_title": app_settings.app_title,
        "app_version": app_settings.app_version,
        "active_nav": active_nav,
        "topbar_query": topbar_query,
        "today": date.today(),
    }
    ctx.update(_sidebar_alert_context(db))
    return ctx


def _inventory_query_state(
    *,
    q: str | None = None,
    form: str | None = None,
    supplier_id: str | None = None,
    active_only: str | None = "true",
    low_stock_only: str | None = None,
    sort_by: str | None = "name",
    sort_dir: str | None = "asc",
    page: int = 1,
) -> dict[str, Any]:
    clean_q = (q or "").strip()
    clean_form = (form or "").strip()
    parsed_supplier_id = _parse_optional_int(supplier_id)
    active_status, active_bool = _parse_active_status(active_only)
    low_stock = _parse_bool_flag(low_stock_only)
    clean_sort_by = sort_by if sort_by in ALLOWED_SORT_FIELDS else "name"
    clean_sort_dir = sort_dir if sort_dir in ("asc", "desc") else "asc"
    clean_page = min(MAX_PAGE, max(1, page))
    return {
        "q": clean_q,
        "form": clean_form,
        "supplier_id": parsed_supplier_id,
        "active_status": active_status,
        "active_bool": active_bool,
        "low_stock_only": low_stock,
        "sort_by": clean_sort_by,
        "sort_dir": clean_sort_dir,
        "page": clean_page,
    }


def _filters_from_hx_current_url(request: Request) -> dict[str, Any]:
    """Extract current inventory table filters from HTMX's HX-Current-URL header."""
    current_url = request.headers.get("HX-Current-URL", "")
    qs = parse_qs(urlparse(current_url).query)
    raw_page = qs.get("page", ["1"])[0]
    try:
        page_num = min(MAX_PAGE, max(1, int(raw_page)))
    except ValueError:
        page_num = 1
    return _inventory_query_state(
        q=qs.get("q", [""])[0],
        form=qs.get("form", [""])[0],
        supplier_id=qs.get("supplier_id", [""])[0],
        active_only=qs.get("active_only", ["true"])[0],
        low_stock_only=qs.get("low_stock_only", [""])[0],
        sort_by=qs.get("sort_by", ["name"])[0],
        sort_dir=qs.get("sort_dir", ["asc"])[0],
        page=page_num,
    )


def _load_inventory_table_data(db: Session, filters: dict[str, Any]) -> dict[str, Any]:
    result = medicine_service.list_medicines(
        db,
        q=filters["q"] or None,
        form=filters["form"] or None,
        supplier_id=filters["supplier_id"],
        active_only=filters["active_bool"],
        low_stock_only=filters["low_stock_only"],
        sort_by=filters["sort_by"],
        sort_dir=filters["sort_dir"],
        page=filters["page"],
        page_size=15,
    )
    if result.total_pages > 0 and filters["page"] > result.total_pages:
        filters["page"] = result.total_pages
        result = medicine_service.list_medicines(
            db,
            q=filters["q"] or None,
            form=filters["form"] or None,
            supplier_id=filters["supplier_id"],
            active_only=filters["active_bool"],
            low_stock_only=filters["low_stock_only"],
            sort_by=filters["sort_by"],
            sort_dir=filters["sort_dir"],
            page=filters["page"],
            page_size=15,
        )
    return {
        "result": result,
        "filters": filters,
        "today": date.today(),
    }


def _list_suppliers_and_forms(db: Session) -> tuple[list[Supplier], list[str]]:
    suppliers = list(
        db.scalars(
            select(Supplier).where(Supplier.is_active.is_(True)).order_by(func.lower(Supplier.name).asc())
        ).all()
    )
    forms = list(
        db.scalars(
            select(Medicine.form).distinct().order_by(func.lower(Medicine.form).asc())
        ).all()
    )
    return suppliers, forms


# ==================== Authentication UI ====================


@router.get("/login", response_class=HTMLResponse)
def login_page(
    request: Request,
    next: str = Query(default="/"),
    user: User | None = Depends(get_optional_user),
    app_settings: Settings = Depends(get_app_settings),
) -> Response:
    """Render the login page or redirect already-authenticated users."""
    safe_next = _safe_next_url(next)
    if user is not None:
        return RedirectResponse(url=safe_next, status_code=303)
    return templates.TemplateResponse(
        request,
        "login.html",
        {
            "app_version": app_settings.app_version,
            "next_url": safe_next,
            "username": "",
            "error": None,
        },
    )


@router.post("/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    response: Response,
    username: str = Form(default=""),
    password: str = Form(default=""),
    next: str = Form(default="/"),
    db: Session = Depends(get_db),
    app_settings: Settings = Depends(get_app_settings),
    rate_limiter: LoginRateLimiter = Depends(get_rate_limiter),
    client_ip: str = Depends(get_client_ip),
) -> Response:
    """Authenticate form credentials, issue httpOnly session cookie, and redirect."""
    safe_next = _safe_next_url(next)
    try:
        user = auth_service.authenticate_user(
            db,
            username=username,
            password=password,
            client_ip=client_ip,
            rate_limiter=rate_limiter,
        )
    except (AuthenticationError, InactiveUserError, RateLimitExceededError) as exc:
        status_code = 429 if isinstance(exc, RateLimitExceededError) else 401
        if isinstance(exc, InactiveUserError):
            status_code = 403
        return templates.TemplateResponse(
            request,
            "login.html",
            {
                "app_version": app_settings.app_version,
                "next_url": safe_next,
                "username": username.strip(),
                "error": str(exc),
            },
            status_code=status_code,
        )

    token = create_session_token(
        user_id=user.id,
        role=user.role,
        secret_key=app_settings.secret_key,
    )
    target_url = (
        "/account/force-password"
        if user.role == "admin" and user.must_reset_password
        else safe_next
    )
    redirect = RedirectResponse(url=target_url, status_code=303)
    redirect.set_cookie(
        key=app_settings.session_cookie_name,
        value=token,
        max_age=app_settings.session_max_age_seconds,
        httponly=True,
        samesite="lax",
        secure=app_settings.cookie_secure,
        path="/",
    )
    return redirect


@router.post("/logout")
def logout_submit(
    db: Session = Depends(get_db),
    user: User | None = Depends(get_optional_user),
    app_settings: Settings = Depends(get_app_settings),
    client_ip: str = Depends(get_client_ip),
) -> RedirectResponse:
    """Clear the signed session cookie and redirect to /login."""
    auth_service.record_logout(db, user=user, ip_address=client_ip)
    redirect = RedirectResponse(url="/login", status_code=303)
    redirect.delete_cookie(
        key=app_settings.session_cookie_name,
        path="/",
        httponly=True,
        samesite="lax",
        secure=app_settings.cookie_secure,
    )
    return redirect


# ==================== Account Password Drawer & Forced Reset ====================


@router.get("/account/force-password", response_class=HTMLResponse)
def force_password_page(
    request: Request,
    current_user: User = Depends(get_ui_user),
    app_settings: Settings = Depends(get_app_settings),
) -> Response:
    """Render mandatory password-change page for accounts requiring reset."""
    if not current_user.must_reset_password:
        return RedirectResponse(url="/", status_code=303)
    return templates.TemplateResponse(
        request,
        "force_password.html",
        {
            "current_user": current_user,
            "app_version": app_settings.app_version,
            "error": None,
        },
    )


@router.post("/account/force-password", response_class=HTMLResponse)
def force_password_submit(
    request: Request,
    current_password: str = Form(default=""),
    new_password: str = Form(default=""),
    confirm_password: str = Form(default=""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    app_settings: Settings = Depends(get_app_settings),
    client_ip: str = Depends(get_client_ip),
) -> Response:
    """Process mandatory password update before allowing dashboard access."""
    if new_password != confirm_password:
        return templates.TemplateResponse(
            request,
            "force_password.html",
            {
                "current_user": current_user,
                "app_version": app_settings.app_version,
                "error": "New password and confirmation do not match.",
            },
            status_code=400,
        )
    if len(new_password) < 8:
        return templates.TemplateResponse(
            request,
            "force_password.html",
            {
                "current_user": current_user,
                "app_version": app_settings.app_version,
                "error": "New password must be at least 8 characters.",
            },
            status_code=400,
        )

    try:
        auth_service.change_password(
            db,
            user=current_user,
            current_password=current_password,
            new_password=new_password,
            ip_address=client_ip,
        )
    except (AuthenticationError, ValidationDomainError) as exc:
        return templates.TemplateResponse(
            request,
            "force_password.html",
            {
                "current_user": current_user,
                "app_version": app_settings.app_version,
                "error": str(exc),
            },
            status_code=400,
        )

    return RedirectResponse(url="/", status_code=303)


@router.get("/account/password", response_class=HTMLResponse)
def change_password_drawer(
    request: Request,
    current_user: User = Depends(get_ui_user),
) -> HTMLResponse:
    """Render the change-password slide-over drawer."""
    return templates.TemplateResponse(
        request,
        "partials/change_password_drawer.html",
        {"current_user": current_user, "error": None},
    )


@router.post("/account/password", response_class=HTMLResponse)
def change_password_submit(
    request: Request,
    current_password: str = Form(default=""),
    new_password: str = Form(default=""),
    confirm_password: str = Form(default=""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    client_ip: str = Depends(get_client_ip),
) -> Response:
    """Update the signed-in user's password via the drawer form."""
    if new_password != confirm_password:
        return templates.TemplateResponse(
            request,
            "partials/change_password_drawer.html",
            {"current_user": current_user, "error": "New password and confirmation do not match."},
            status_code=400,
        )
    if len(new_password) < 8:
        return templates.TemplateResponse(
            request,
            "partials/change_password_drawer.html",
            {"current_user": current_user, "error": "New password must be at least 8 characters."},
            status_code=400,
        )

    try:
        auth_service.change_password(
            db,
            user=current_user,
            current_password=current_password,
            new_password=new_password,
            ip_address=client_ip,
        )
    except (AuthenticationError, ValidationDomainError) as exc:
        return templates.TemplateResponse(
            request,
            "partials/change_password_drawer.html",
            {"current_user": current_user, "error": str(exc)},
            status_code=400,
        )

    return HTMLResponse(
        content="",
        headers={
            "HX-Trigger": json.dumps(
                {
                    "closeDrawer": True,
                    "showToast": {"message": "Password updated successfully.", "variant": "success"},
                }
            ),
            "HX-Refresh": "true",
        },
    )


# ==================== Dashboard (Phase 12) ====================


@router.get("/", response_class=HTMLResponse)
def dashboard_page(
    request: Request,
    trend_days: int = Query(default=7, ge=1, le=90),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    app_settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    """Render the main pharmacy dashboard with stat cards and inline SVG charts."""
    stats = alert_service.get_dashboard_stats(db, trend_days=trend_days)
    low_stock_preview = alert_service.get_low_stock_alerts(db)
    expiry_preview = alert_service.get_expiry_alerts(db, bucket="all")

    ctx = _base_context(request, db, current_user, app_settings, active_nav="dashboard")
    ctx.update(
        {
            "stats": stats,
            "trend_days": trend_days,
            "trend_chart": build_movement_trend_chart(stats.movement_trend),
            "expiry_chart": build_expiry_donut_chart(stats.expiry_breakdown),
            "form_chart": build_form_distribution_chart(stats.stock_by_form),
            "low_stock_preview": low_stock_preview,
            "expiry_preview": expiry_preview,
        }
    )
    return templates.TemplateResponse(request, "dashboard.html", ctx)


@router.get("/dashboard/trend", response_class=HTMLResponse)
def dashboard_trend_partial(
    request: Request,
    trend_days: int = Query(default=7, ge=1, le=90),
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_ui_user),
) -> HTMLResponse:
    """Return the inline SVG movement trend card partial for HTMX range switches."""
    stats = alert_service.get_dashboard_stats(db, trend_days=trend_days)
    return templates.TemplateResponse(
        request,
        "partials/dashboard_trend.html",
        {
            "stats": stats,
            "trend_days": trend_days,
            "trend_chart": build_movement_trend_chart(stats.movement_trend),
        },
    )


# ==================== Inventory (Phase 12) ====================


@router.get("/inventory", response_class=HTMLResponse)
def inventory_page(
    request: Request,
    q: str | None = Query(default=None),
    form: str | None = Query(default=None),
    supplier_id: str | None = Query(default=None),
    active_only: str | None = Query(default="true"),
    low_stock_only: str | None = Query(default=None),
    sort_by: str | None = Query(default="name"),
    sort_dir: str | None = Query(default="asc"),
    page: int = Query(default=1, ge=1, le=MAX_PAGE),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    app_settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    """Render the full Inventory page or the HTMX table partial."""
    filters = _inventory_query_state(
        q=q,
        form=form,
        supplier_id=supplier_id,
        active_only=active_only,
        low_stock_only=low_stock_only,
        sort_by=sort_by,
        sort_dir=sort_dir,
        page=page,
    )
    table_ctx = _load_inventory_table_data(db, filters)
    table_ctx["current_user"] = current_user
    table_ctx["oob_swap"] = False

    if _is_htmx(request):
        return templates.TemplateResponse(request, "partials/inventory_table.html", table_ctx)

    suppliers, available_forms = _list_suppliers_and_forms(db)
    ctx = _base_context(
        request,
        db,
        current_user,
        app_settings,
        active_nav="inventory",
        topbar_query=filters["q"],
    )
    ctx.update(table_ctx)
    ctx["suppliers"] = suppliers
    ctx["available_forms"] = available_forms
    return templates.TemplateResponse(request, "inventory.html", ctx)


@router.get("/inventory/new", response_class=HTMLResponse)
def new_medicine_drawer(
    request: Request,
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_ui_user),
) -> HTMLResponse:
    """Render the Add Medicine slide-over drawer."""
    suppliers, _ = _list_suppliers_and_forms(db)
    return templates.TemplateResponse(
        request,
        "partials/medicine_drawer_form.html",
        {
            "mode": "create",
            "medicine_id": None,
            "suppliers": suppliers,
            "error": None,
            "form_data": {
                "name": "",
                "generic_name": "",
                "form": "",
                "strength": "",
                "sku": "",
                "supplier_id": "",
                "reorder_level": 10,
                "notes": "",
                "is_active": True,
            },
        },
    )


@router.post("/inventory", response_class=HTMLResponse)
def create_medicine_submit(
    request: Request,
    name: str = Form(default=""),
    generic_name: str = Form(default=""),
    form: str = Form(default=""),
    strength: str = Form(default=""),
    sku: str = Form(default=""),
    supplier_id: str = Form(default=""),
    reorder_level: str = Form(default="10"),
    notes: str = Form(default=""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    client_ip: str = Depends(get_client_ip),
) -> HTMLResponse:
    """Create a medicine from the drawer form and swap updated table OOB."""
    suppliers, _ = _list_suppliers_and_forms(db)
    form_data = {
        "name": name,
        "generic_name": generic_name,
        "form": form,
        "strength": strength,
        "sku": sku,
        "supplier_id": supplier_id,
        "reorder_level": reorder_level,
        "notes": notes,
        "is_active": True,
    }

    try:
        parsed_reorder = int(reorder_level) if reorder_level.strip() else 10
        payload = MedicineCreateRequest(
            name=name,
            generic_name=generic_name or None,
            form=form,
            strength=strength or None,
            sku=sku or None,
            supplier_id=_parse_optional_int(supplier_id),
            reorder_level=parsed_reorder,
            notes=notes or None,
        )
        created = medicine_service.create_medicine(
            db, payload=payload, actor=current_user, ip_address=client_ip
        )
    except ValueError as exc:
        err_msg = _extract_validation_message(exc) if isinstance(exc, ValidationError) else str(exc)
        return templates.TemplateResponse(
            request,
            "partials/medicine_drawer_form.html",
            {
                "mode": "create",
                "medicine_id": None,
                "suppliers": suppliers,
                "error": err_msg,
                "form_data": form_data,
            },
        )
    except (ConflictError, NotFoundError, ValidationDomainError) as exc:
        return templates.TemplateResponse(
            request,
            "partials/medicine_drawer_form.html",
            {
                "mode": "create",
                "medicine_id": None,
                "suppliers": suppliers,
                "error": str(exc),
                "form_data": form_data,
            },
        )

    filters = _filters_from_hx_current_url(request)
    filters["page"] = 1
    table_ctx = _load_inventory_table_data(db, filters)
    table_ctx["current_user"] = current_user
    table_ctx["oob_swap"] = True

    return templates.TemplateResponse(
        request,
        "partials/inventory_table.html",
        table_ctx,
        headers=_hx_trigger_header(
            {
                "closeDrawer": True,
                "showToast": {"message": f"Added {created.name} to inventory.", "variant": "success"},
            }
        ),
    )


@router.get("/inventory/{medicine_id}", response_class=HTMLResponse)
def medicine_detail_drawer(
    request: Request,
    medicine_id: int = ApiPath(..., ge=1, le=MAX_SQLITE_INT),
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_ui_user),
) -> HTMLResponse:
    """Render medicine detail & FEFO batch management drawer."""
    try:
        medicine = medicine_service.get_medicine(db, medicine_id)
    except NotFoundError as exc:
        return HTMLResponse(
            f'<div class="drawer-header"><h2 id="drawer-title" class="drawer-title">Not Found</h2>'
            f'<button type="button" class="icon-btn" data-drawer-close>&times;</button></div>'
            f'<div class="drawer-body"><div class="banner banner-danger">{exc}</div></div>',
            status_code=404,
        )

    batches = batch_service.list_medicine_batches(db, medicine_id=medicine_id, page_size=100).items
    return templates.TemplateResponse(
        request,
        "partials/medicine_detail_drawer.html",
        {
            "medicine": medicine,
            "batches": batches,
            "batch_error": None,
            "batch_form": {},
        },
    )


@router.post("/inventory/{medicine_id}/batches", response_class=HTMLResponse)
def receive_batch_from_drawer(
    request: Request,
    medicine_id: int = ApiPath(..., ge=1, le=MAX_SQLITE_INT),
    batch_no: str = Form(default=""),
    initial_quantity: str = Form(default="0"),
    mfg_date: str = Form(default=""),
    expiry_date: str = Form(default=""),
    unit_price: str = Form(default="0.00"),
    reason: str = Form(default="Batch receipt"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    client_ip: str = Depends(get_client_ip),
) -> HTMLResponse:
    """Create a batch from the medicine detail drawer and update the inventory table OOB."""
    medicine = medicine_service.get_medicine(db, medicine_id)
    batch_form = {
        "batch_no": batch_no,
        "initial_quantity": initial_quantity,
        "mfg_date": mfg_date,
        "expiry_date": expiry_date,
        "unit_price": unit_price,
        "reason": reason,
    }
    try:
        qty_val = int(initial_quantity) if initial_quantity.strip() else 0
        price_val = Decimal(unit_price.strip() or "0.00")
        payload = BatchCreateRequest(
            medicine_id=medicine_id,
            supplier_id=medicine.supplier_id,
            batch_no=batch_no,
            mfg_date=mfg_date or None,
            expiry_date=expiry_date,
            unit_price=price_val,
            initial_quantity=qty_val,
            reason=reason or "Batch receipt",
        )
        created_batch = batch_service.create_batch(
            db, payload=payload, actor=current_user, ip_address=client_ip
        )
    except (ValueError, InvalidOperation, ValidationError, ConflictError, NotFoundError, ValidationDomainError) as exc:
        err_msg = _extract_validation_message(exc) if isinstance(exc, ValidationError) else str(exc)
        batches = batch_service.list_medicine_batches(db, medicine_id=medicine_id, page_size=100).items
        return templates.TemplateResponse(
            request,
            "partials/medicine_detail_drawer.html",
            {
                "medicine": medicine,
                "batches": batches,
                "batch_error": err_msg,
                "batch_form": batch_form,
            },
        )

    medicine = medicine_service.get_medicine(db, medicine_id)
    batches = batch_service.list_medicine_batches(db, medicine_id=medicine_id, page_size=100).items
    drawer_html = templates.get_template("partials/medicine_detail_drawer.html").render(
        {
            "request": request,
            "medicine": medicine,
            "batches": batches,
            "batch_error": None,
            "batch_form": {},
        }
    )

    filters = _filters_from_hx_current_url(request)
    table_ctx = _load_inventory_table_data(db, filters)
    table_ctx["current_user"] = current_user
    table_ctx["oob_swap"] = True
    table_html = templates.get_template("partials/inventory_table.html").render(
        {"request": request, **table_ctx}
    )

    return HTMLResponse(
        content=f"{drawer_html}\n{table_html}",
        headers=_hx_trigger_header(
            {"showToast": {"message": f"Batch {created_batch.batch_no} added.", "variant": "success"}}
        ),
    )


@router.post("/inventory/batches/{batch_id}/adjust", response_class=HTMLResponse)
def adjust_batch_from_drawer(
    request: Request,
    batch_id: int = ApiPath(..., ge=1, le=MAX_SQLITE_INT),
    quantity_delta: str = Form(default="0"),
    reason: str = Form(default="Inventory adjustment"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    client_ip: str = Depends(get_client_ip),
) -> HTMLResponse:
    """Apply a quick delta adjustment on a batch from the medicine detail drawer."""
    batch_obj = db.get(Batch, batch_id)
    if batch_obj is None:
        return HTMLResponse('<div class="banner banner-danger">Batch not found.</div>', status_code=404)
    medicine_id = batch_obj.medicine_id

    try:
        delta_int = int(quantity_delta)
        payload = StockAdjustRequest(quantity_delta=delta_int, reason=reason)
        movement = stock_service.adjust_batch_stock(
            db,
            batch_id=batch_id,
            payload=payload,
            actor=current_user,
            ip_address=client_ip,
        )
    except (ValueError, ValidationError, NotFoundError, ConflictError, ValidationDomainError) as exc:
        err_msg = _extract_validation_message(exc) if isinstance(exc, ValidationError) else str(exc)
        medicine = medicine_service.get_medicine(db, medicine_id)
        batches = batch_service.list_medicine_batches(db, medicine_id=medicine_id, page_size=100).items
        return templates.TemplateResponse(
            request,
            "partials/medicine_detail_drawer.html",
            {
                "medicine": medicine,
                "batches": batches,
                "batch_error": err_msg,
                "batch_form": {},
            },
        )

    medicine = medicine_service.get_medicine(db, medicine_id)
    batches = batch_service.list_medicine_batches(db, medicine_id=medicine_id, page_size=100).items
    drawer_html = templates.get_template("partials/medicine_detail_drawer.html").render(
        {
            "request": request,
            "medicine": medicine,
            "batches": batches,
            "batch_error": None,
            "batch_form": {},
        }
    )

    filters = _filters_from_hx_current_url(request)
    table_ctx = _load_inventory_table_data(db, filters)
    table_ctx["current_user"] = current_user
    table_ctx["oob_swap"] = True
    table_html = templates.get_template("partials/inventory_table.html").render(
        {"request": request, **table_ctx}
    )

    return HTMLResponse(
        content=f"{drawer_html}\n{table_html}",
        headers=_hx_trigger_header(
            {
                "showToast": {
                    "message": f"Batch {movement.batch_no} updated to {movement.quantity_after} units.",
                    "variant": "success",
                }
            }
        ),
    )


@router.get("/inventory/{medicine_id}/edit", response_class=HTMLResponse)
def edit_medicine_drawer(
    request: Request,
    medicine_id: int = ApiPath(..., ge=1, le=MAX_SQLITE_INT),
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_ui_user),
) -> HTMLResponse:
    """Render the Edit Medicine slide-over drawer pre-populated with current values."""
    try:
        med = medicine_service.get_medicine(db, medicine_id)
    except NotFoundError as exc:
        return HTMLResponse(
            f'<div class="drawer-header"><h2 id="drawer-title" class="drawer-title">Not Found</h2>'
            f'<button type="button" class="icon-btn" data-drawer-close>&times;</button></div>'
            f'<div class="drawer-body"><div class="banner banner-danger">{exc}</div></div>',
            status_code=404,
        )

    suppliers, _ = _list_suppliers_and_forms(db)
    return templates.TemplateResponse(
        request,
        "partials/medicine_drawer_form.html",
        {
            "mode": "edit",
            "medicine_id": med.id,
            "suppliers": suppliers,
            "error": None,
            "form_data": {
                "name": med.name,
                "generic_name": med.generic_name or "",
                "form": med.form,
                "strength": med.strength or "",
                "sku": med.sku or "",
                "supplier_id": med.supplier_id or "",
                "reorder_level": med.reorder_level,
                "notes": med.notes or "",
                "is_active": med.is_active,
            },
        },
    )


@router.post("/inventory/{medicine_id}/edit", response_class=HTMLResponse)
def edit_medicine_submit(
    request: Request,
    medicine_id: int = ApiPath(..., ge=1, le=MAX_SQLITE_INT),
    name: str = Form(default=""),
    generic_name: str = Form(default=""),
    form: str = Form(default=""),
    strength: str = Form(default=""),
    sku: str = Form(default=""),
    supplier_id: str = Form(default=""),
    reorder_level: str = Form(default="10"),
    notes: str = Form(default=""),
    is_active: str | None = Form(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    client_ip: str = Depends(get_client_ip),
) -> HTMLResponse:
    """Update a medicine from the drawer form and swap updated table OOB."""
    suppliers, _ = _list_suppliers_and_forms(db)
    active_bool = _parse_bool_flag(is_active)
    form_data = {
        "name": name,
        "generic_name": generic_name,
        "form": form,
        "strength": strength,
        "sku": sku,
        "supplier_id": supplier_id,
        "reorder_level": reorder_level,
        "notes": notes,
        "is_active": active_bool,
    }

    try:
        parsed_reorder = int(reorder_level) if reorder_level.strip() else 10
        payload = MedicineUpdateRequest(
            name=name,
            generic_name=generic_name or None,
            form=form,
            strength=strength or None,
            sku=sku or None,
            supplier_id=_parse_optional_int(supplier_id),
            reorder_level=parsed_reorder,
            notes=notes or None,
            is_active=active_bool,
        )
        updated = medicine_service.update_medicine(
            db,
            medicine_id=medicine_id,
            payload=payload,
            actor=current_user,
            ip_address=client_ip,
        )
    except ValueError as exc:
        err_msg = _extract_validation_message(exc) if isinstance(exc, ValidationError) else str(exc)
        return templates.TemplateResponse(
            request,
            "partials/medicine_drawer_form.html",
            {
                "mode": "edit",
                "medicine_id": medicine_id,
                "suppliers": suppliers,
                "error": err_msg,
                "form_data": form_data,
            },
        )
    except (ConflictError, NotFoundError, ValidationDomainError) as exc:
        return templates.TemplateResponse(
            request,
            "partials/medicine_drawer_form.html",
            {
                "mode": "edit",
                "medicine_id": medicine_id,
                "suppliers": suppliers,
                "error": str(exc),
                "form_data": form_data,
            },
        )

    filters = _filters_from_hx_current_url(request)
    table_ctx = _load_inventory_table_data(db, filters)
    table_ctx["current_user"] = current_user
    table_ctx["oob_swap"] = True

    return templates.TemplateResponse(
        request,
        "partials/inventory_table.html",
        table_ctx,
        headers=_hx_trigger_header(
            {
                "closeDrawer": True,
                "showToast": {"message": f"Saved changes to {updated.name}.", "variant": "success"},
            }
        ),
    )


@router.post("/inventory/{medicine_id}/delete", response_class=HTMLResponse)
def delete_medicine_submit(
    request: Request,
    medicine_id: int = ApiPath(..., ge=1, le=MAX_SQLITE_INT),
    soft: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    client_ip: str = Depends(get_client_ip),
) -> HTMLResponse:
    """Admin-only delete or soft-deactivate action returning updated inventory table."""
    filters = _filters_from_hx_current_url(request)

    if current_user.role != "admin":
        table_ctx = _load_inventory_table_data(db, filters)
        table_ctx["current_user"] = current_user
        table_ctx["oob_swap"] = False
        return templates.TemplateResponse(
            request,
            "partials/inventory_table.html",
            table_ctx,
            status_code=403,
            headers=_hx_trigger_header(
                {"showToast": {"message": "Only administrators can delete medicines.", "variant": "error"}}
            ),
        )

    try:
        medicine_service.delete_medicine(
            db, medicine_id=medicine_id, actor=current_user, soft=soft, ip_address=client_ip
        )
        toast_msg = "Medicine deactivated." if soft else "Medicine deleted."
        toast_variant = "success"
    except (ConflictError, NotFoundError) as exc:
        toast_msg = str(exc)
        toast_variant = "warning"

    table_ctx = _load_inventory_table_data(db, filters)
    table_ctx["current_user"] = current_user
    table_ctx["oob_swap"] = False

    return templates.TemplateResponse(
        request,
        "partials/inventory_table.html",
        table_ctx,
        headers=_hx_trigger_header({"showToast": {"message": toast_msg, "variant": toast_variant}}),
    )


# ==================== About & Phase 13 Operational Pages ====================


@router.get("/about", response_class=HTMLResponse)
def about_page(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    app_settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    """Render the About PIMS page."""
    ctx = _base_context(request, db, current_user, app_settings, active_nav="about")
    return templates.TemplateResponse(request, "about.html", ctx)


# ==================== Stock Alerts (Phase 13) ====================

ALLOWED_ALERT_BUCKETS = {"all", "expired", "expiring_30", "expiring_60", "expiring_90"}


def _alerts_query_state(
    *,
    q: str | None = None,
    bucket: str | None = "all",
    include_zero_stock: str | None = None,
) -> dict[str, Any]:
    clean_bucket = (bucket or "all").strip().lower()
    if clean_bucket not in ALLOWED_ALERT_BUCKETS:
        clean_bucket = "all"
    return {
        "q": (q or "").strip(),
        "bucket": clean_bucket,
        "include_zero_stock": _parse_bool_flag(include_zero_stock),
    }


def _alerts_filters_from_hx_url(request: Request) -> dict[str, Any]:
    current_url = request.headers.get("HX-Current-URL", "")
    qs = parse_qs(urlparse(current_url).query)
    return _alerts_query_state(
        q=qs.get("q", [""])[0],
        bucket=qs.get("bucket", ["all"])[0],
        include_zero_stock=qs.get("include_zero_stock", [""])[0],
    )


@router.get("/alerts", response_class=HTMLResponse)
def alerts_page(
    request: Request,
    q: str | None = Query(default=None),
    bucket: str = Query(default="all"),
    include_zero_stock: str | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    app_settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    """Render the Stock & Expiry Alerts page or HTMX content partial."""
    filters = _alerts_query_state(
        q=q, bucket=bucket, include_zero_stock=include_zero_stock
    )
    overview = alert_service.get_alerts_overview(
        db,
        bucket=filters["bucket"],
        include_zero_stock=filters["include_zero_stock"],
        q=filters["q"] or None,
    )
    content_ctx = {
        "overview": overview,
        "filters": filters,
        "oob_swap": False,
    }
    if _is_htmx(request):
        return templates.TemplateResponse(request, "partials/alerts_content.html", content_ctx)

    ctx = _base_context(request, db, current_user, app_settings, active_nav="alerts")
    ctx.update(content_ctx)
    return templates.TemplateResponse(request, "alerts.html", ctx)


@router.post("/alerts/batches/{batch_id}/write-off", response_class=HTMLResponse)
def write_off_expired_batch(
    request: Request,
    batch_id: int = ApiPath(..., ge=1, le=MAX_SQLITE_INT),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    client_ip: str = Depends(get_client_ip),
) -> HTMLResponse:
    """Write off an expired batch to zero via an audit-backed adjustment movement."""
    filters = _alerts_filters_from_hx_url(request)
    batch = db.get(Batch, batch_id)
    if batch is None:
        toast_msg = "Batch not found."
        toast_variant = "error"
    elif batch.expiry_date >= date.today():
        toast_msg = f"Batch {batch.batch_no} is not expired."
        toast_variant = "warning"
    elif batch.quantity == 0:
        toast_msg = f"Batch {batch.batch_no} already has 0 stock."
        toast_variant = "info"
    else:
        movement = stock_service.adjust_batch_stock(
            db,
            batch_id=batch_id,
            payload=StockAdjustRequest(
                new_quantity=0,
                reason="Expired batch write-off",
                reference="EXPIRY-WRITEOFF",
            ),
            actor=current_user,
            ip_address=client_ip,
        )
        toast_msg = f"Wrote off {abs(movement.quantity_delta)} expired units from {movement.batch_no}."
        toast_variant = "success"

    overview = alert_service.get_alerts_overview(
        db,
        bucket=filters["bucket"],
        include_zero_stock=filters["include_zero_stock"],
        q=filters["q"] or None,
    )
    return templates.TemplateResponse(
        request,
        "partials/alerts_content.html",
        {"overview": overview, "filters": filters, "oob_swap": False},
        headers=_hx_trigger_header({"showToast": {"message": toast_msg, "variant": toast_variant}}),
    )


# ==================== Stock Movements Ledger (Phase 13) ====================


def _parse_optional_iso_date(raw: str | None) -> tuple[date | None, str]:
    cleaned = (raw or "").strip()
    if not cleaned:
        return None, ""
    try:
        return date.fromisoformat(cleaned), cleaned
    except ValueError:
        return None, cleaned


def _movements_query_state(
    *,
    q: str | None = None,
    movement_type: str | None = None,
    medicine_id: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    sort_dir: str | None = "desc",
    page: int = 1,
) -> tuple[dict[str, Any], str | None]:
    clean_type = (movement_type or "").strip().lower()
    if clean_type not in ("in", "out", "adjust"):
        clean_type = ""
    parsed_med_id = _parse_optional_int(medicine_id)
    parsed_from, raw_from = _parse_optional_iso_date(date_from)
    parsed_to, raw_to = _parse_optional_iso_date(date_to)
    clean_sort_dir = sort_dir if sort_dir in ("asc", "desc") else "desc"

    error: str | None = None
    if raw_from and parsed_from is None:
        error = f"Invalid 'From Date': '{raw_from}'. Use YYYY-MM-DD."
    elif raw_to and parsed_to is None:
        error = f"Invalid 'To Date': '{raw_to}'. Use YYYY-MM-DD."
    elif parsed_from and parsed_to and parsed_from > parsed_to:
        error = "'From Date' cannot be after 'To Date'."
        parsed_from = None
        parsed_to = None

    filters = {
        "q": (q or "").strip(),
        "movement_type": clean_type,
        "medicine_id": parsed_med_id,
        "date_from": parsed_from.isoformat() if parsed_from else "",
        "date_to": parsed_to.isoformat() if parsed_to else "",
        "parsed_from": parsed_from,
        "parsed_to": parsed_to,
        "sort_dir": clean_sort_dir,
        "page": min(MAX_PAGE, max(1, page)),
    }
    return filters, error


def _movements_filters_from_hx_url(request: Request) -> dict[str, Any]:
    current_url = request.headers.get("HX-Current-URL", "")
    qs = parse_qs(urlparse(current_url).query)
    raw_page = qs.get("page", ["1"])[0]
    try:
        page_num = min(MAX_PAGE, max(1, int(raw_page)))
    except ValueError:
        page_num = 1
    filters, _ = _movements_query_state(
        q=qs.get("q", [""])[0],
        movement_type=qs.get("movement_type", [""])[0],
        medicine_id=qs.get("medicine_id", [""])[0],
        date_from=qs.get("date_from", [""])[0],
        date_to=qs.get("date_to", [""])[0],
        sort_dir=qs.get("sort_dir", ["desc"])[0],
        page=page_num,
    )
    return filters


def _load_movements_table_data(db: Session, filters: dict[str, Any]) -> dict[str, Any]:
    result = stock_service.list_movements(
        db,
        medicine_id=filters["medicine_id"],
        movement_type=filters["movement_type"] or None,
        q=filters["q"] or None,
        date_from=filters["parsed_from"],
        date_to=filters["parsed_to"],
        sort_dir=filters["sort_dir"],
        page=filters["page"],
        page_size=20,
    )
    if result.total_pages > 0 and filters["page"] > result.total_pages:
        filters["page"] = result.total_pages
        result = stock_service.list_movements(
            db,
            medicine_id=filters["medicine_id"],
            movement_type=filters["movement_type"] or None,
            q=filters["q"] or None,
            date_from=filters["parsed_from"],
            date_to=filters["parsed_to"],
            sort_dir=filters["sort_dir"],
            page=filters["page"],
            page_size=20,
        )
    return {"result": result, "filters": filters}


def _list_active_medicines_and_batches(db: Session) -> tuple[list[Any], list[Any]]:
    meds = medicine_service.list_medicines(
        db, active_only=True, sort_by="name", sort_dir="asc", page=1, page_size=100
    ).items
    batches = batch_service.list_batches(
        db, in_stock_only=False, sort_by="expiry_date", sort_dir="asc", page=1, page_size=100
    ).items
    return meds, batches


@router.get("/movements", response_class=HTMLResponse)
def movements_page(
    request: Request,
    q: str | None = Query(default=None),
    movement_type: str | None = Query(default=None),
    medicine_id: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    sort_dir: str | None = Query(default="desc"),
    page: int = Query(default=1, ge=1, le=MAX_PAGE),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    app_settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    """Render the Stock Movements ledger page or HTMX table partial."""
    filters, filter_error = _movements_query_state(
        q=q,
        movement_type=movement_type,
        medicine_id=medicine_id,
        date_from=date_from,
        date_to=date_to,
        sort_dir=sort_dir,
        page=page,
    )
    table_ctx = _load_movements_table_data(db, filters)
    table_ctx["filter_error"] = filter_error
    table_ctx["oob_swap"] = False

    if _is_htmx(request):
        return templates.TemplateResponse(request, "partials/movements_table.html", table_ctx)

    medicines, _ = _list_active_medicines_and_batches(db)
    ctx = _base_context(request, db, current_user, app_settings, active_nav="movements")
    ctx.update(table_ctx)
    ctx["medicines"] = medicines
    return templates.TemplateResponse(request, "movements.html", ctx)


@router.get("/movements/dispense", response_class=HTMLResponse)
def dispense_drawer(
    request: Request,
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_ui_user),
) -> HTMLResponse:
    """Render the FEFO Dispense Stock slide-over drawer."""
    medicines, _ = _list_active_medicines_and_batches(db)
    return templates.TemplateResponse(
        request,
        "partials/dispense_drawer_form.html",
        {
            "medicines": medicines,
            "error": None,
            "form_data": {
                "medicine_id": "",
                "quantity": 1,
                "reason": "Dispensed to patient",
                "reference": "",
            },
        },
    )


@router.post("/movements/dispense", response_class=HTMLResponse)
def dispense_submit(
    request: Request,
    medicine_id: str = Form(default=""),
    quantity: str = Form(default="1"),
    reason: str = Form(default="Dispensed to patient"),
    reference: str = Form(default=""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    client_ip: str = Depends(get_client_ip),
) -> HTMLResponse:
    """Dispense stock across non-expired batches in FEFO order and refresh ledger OOB."""
    medicines, _ = _list_active_medicines_and_batches(db)
    form_data = {
        "medicine_id": medicine_id,
        "quantity": quantity,
        "reason": reason,
        "reference": reference,
    }
    try:
        parsed_med_id = _parse_optional_int(medicine_id)
        if parsed_med_id is None:
            raise ValidationDomainError("Please select a medicine to dispense.")
        parsed_qty = int(quantity)
        payload = StockDispenseRequest(
            medicine_id=parsed_med_id,
            quantity=parsed_qty,
            reason=reason,
            reference=reference or None,
        )
        dispense_res = stock_service.dispense_stock(
            db, payload=payload, actor=current_user, ip_address=client_ip
        )
    except (ValueError, ValidationError, NotFoundError, ConflictError, ValidationDomainError) as exc:
        err_msg = _extract_validation_message(exc) if isinstance(exc, ValidationError) else str(exc)
        return templates.TemplateResponse(
            request,
            "partials/dispense_drawer_form.html",
            {"medicines": medicines, "error": err_msg, "form_data": form_data},
        )

    filters = _movements_filters_from_hx_url(request)
    filters["page"] = 1
    table_ctx = _load_movements_table_data(db, filters)
    table_ctx["oob_swap"] = True
    return templates.TemplateResponse(
        request,
        "partials/movements_table.html",
        table_ctx,
        headers=_hx_trigger_header(
            {
                "closeDrawer": True,
                "showToast": {
                    "message": f"Dispensed {dispense_res.total_dispensed} units (FEFO).",
                    "variant": "success",
                },
            }
        ),
    )


@router.get("/movements/adjust", response_class=HTMLResponse)
def stock_adjust_drawer(
    request: Request,
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_ui_user),
) -> HTMLResponse:
    """Render the Adjust / Receive Batch Stock slide-over drawer."""
    _, batches = _list_active_medicines_and_batches(db)
    return templates.TemplateResponse(
        request,
        "partials/stock_adjust_drawer_form.html",
        {
            "batches": batches,
            "error": None,
            "form_data": {
                "batch_id": "",
                "mode": "in",
                "quantity_value": 10,
                "reason": "Supplier restock",
                "reference": "",
            },
        },
    )


@router.post("/movements/adjust", response_class=HTMLResponse)
def stock_adjust_submit(
    request: Request,
    batch_id: str = Form(default=""),
    mode: str = Form(default="in"),
    quantity_value: str = Form(default="0"),
    reason: str = Form(default=""),
    reference: str = Form(default=""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    client_ip: str = Depends(get_client_ip),
) -> HTMLResponse:
    """Record a receipt or physical count adjustment on a batch and update ledger OOB."""
    _, batches = _list_active_medicines_and_batches(db)
    form_data = {
        "batch_id": batch_id,
        "mode": mode,
        "quantity_value": quantity_value,
        "reason": reason,
        "reference": reference,
    }
    try:
        parsed_batch_id = _parse_optional_int(batch_id)
        if parsed_batch_id is None:
            raise ValidationDomainError("Please select a batch.")
        qty_int = int(quantity_value)
        if mode == "in":
            mv = stock_service.record_movement(
                db,
                payload=StockMovementCreateRequest(
                    batch_id=parsed_batch_id,
                    movement_type="in",
                    quantity_delta=qty_int,
                    reason=reason,
                    reference=reference or None,
                ),
                actor=current_user,
                ip_address=client_ip,
            )
        elif mode == "adjust_count":
            mv = stock_service.adjust_batch_stock(
                db,
                batch_id=parsed_batch_id,
                payload=StockAdjustRequest(
                    new_quantity=qty_int,
                    reason=reason,
                    reference=reference or None,
                ),
                actor=current_user,
                ip_address=client_ip,
            )
        else:
            mv = stock_service.adjust_batch_stock(
                db,
                batch_id=parsed_batch_id,
                payload=StockAdjustRequest(
                    quantity_delta=qty_int,
                    reason=reason,
                    reference=reference or None,
                ),
                actor=current_user,
                ip_address=client_ip,
            )
    except (ValueError, ValidationError, NotFoundError, ConflictError, ValidationDomainError) as exc:
        err_msg = _extract_validation_message(exc) if isinstance(exc, ValidationError) else str(exc)
        return templates.TemplateResponse(
            request,
            "partials/stock_adjust_drawer_form.html",
            {"batches": batches, "error": err_msg, "form_data": form_data},
        )

    filters = _movements_filters_from_hx_url(request)
    filters["page"] = 1
    table_ctx = _load_movements_table_data(db, filters)
    table_ctx["oob_swap"] = True
    return templates.TemplateResponse(
        request,
        "partials/movements_table.html",
        table_ctx,
        headers=_hx_trigger_header(
            {
                "closeDrawer": True,
                "showToast": {
                    "message": f"Batch {mv.batch_no} stock updated to {mv.quantity_after} units.",
                    "variant": "success",
                },
            }
        ),
    )


# ==================== Suppliers (Phase 13) ====================


def _suppliers_query_state(
    *,
    q: str | None = None,
    active_only: str | None = "true",
    page: int = 1,
) -> dict[str, Any]:
    active_status, active_bool = _parse_active_status(active_only)
    return {
        "q": (q or "").strip(),
        "active_status": active_status,
        "active_bool": active_bool,
        "page": min(MAX_PAGE, max(1, page)),
    }


def _suppliers_filters_from_hx_url(request: Request) -> dict[str, Any]:
    current_url = request.headers.get("HX-Current-URL", "")
    qs = parse_qs(urlparse(current_url).query)
    raw_page = qs.get("page", ["1"])[0]
    try:
        page_num = min(MAX_PAGE, max(1, int(raw_page)))
    except ValueError:
        page_num = 1
    return _suppliers_query_state(
        q=qs.get("q", [""])[0],
        active_only=qs.get("active_only", ["true"])[0],
        page=page_num,
    )


def _load_suppliers_table_data(db: Session, filters: dict[str, Any]) -> dict[str, Any]:
    result = supplier_service.list_suppliers(
        db,
        q=filters["q"] or None,
        active_only=filters["active_bool"],
        page=filters["page"],
        page_size=15,
    )
    if result.total_pages > 0 and filters["page"] > result.total_pages:
        filters["page"] = result.total_pages
        result = supplier_service.list_suppliers(
            db,
            q=filters["q"] or None,
            active_only=filters["active_bool"],
            page=filters["page"],
            page_size=15,
        )
    return {"result": result, "filters": filters}


@router.get("/suppliers", response_class=HTMLResponse)
def suppliers_page(
    request: Request,
    q: str | None = Query(default=None),
    active_only: str | None = Query(default="true"),
    page: int = Query(default=1, ge=1, le=MAX_PAGE),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    app_settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    """Render the Suppliers directory page or HTMX table partial."""
    filters = _suppliers_query_state(q=q, active_only=active_only, page=page)
    table_ctx = _load_suppliers_table_data(db, filters)
    table_ctx["current_user"] = current_user
    table_ctx["oob_swap"] = False

    if _is_htmx(request):
        return templates.TemplateResponse(request, "partials/suppliers_table.html", table_ctx)

    ctx = _base_context(request, db, current_user, app_settings, active_nav="suppliers")
    ctx.update(table_ctx)
    return templates.TemplateResponse(request, "suppliers.html", ctx)


@router.get("/suppliers/new", response_class=HTMLResponse)
def new_supplier_drawer(
    request: Request,
    _current_user: User = Depends(get_ui_user),
) -> HTMLResponse:
    """Render the Add Supplier slide-over drawer."""
    return templates.TemplateResponse(
        request,
        "partials/supplier_drawer_form.html",
        {
            "mode": "create",
            "supplier_id": None,
            "error": None,
            "form_data": {
                "name": "",
                "contact_name": "",
                "phone": "",
                "email": "",
                "address": "",
                "notes": "",
                "is_active": True,
            },
        },
    )


@router.post("/suppliers", response_class=HTMLResponse)
def create_supplier_submit(
    request: Request,
    name: str = Form(default=""),
    contact_name: str = Form(default=""),
    phone: str = Form(default=""),
    email: str = Form(default=""),
    address: str = Form(default=""),
    notes: str = Form(default=""),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    client_ip: str = Depends(get_client_ip),
) -> HTMLResponse:
    """Create a supplier from the drawer form and swap updated table OOB."""
    form_data = {
        "name": name,
        "contact_name": contact_name,
        "phone": phone,
        "email": email,
        "address": address,
        "notes": notes,
        "is_active": True,
    }
    try:
        payload = SupplierCreateRequest(
            name=name,
            contact_name=contact_name or None,
            phone=phone or None,
            email=email or None,
            address=address or None,
            notes=notes or None,
        )
        created = supplier_service.create_supplier(
            db, payload=payload, actor=current_user, ip_address=client_ip
        )
    except (ValueError, ValidationError, ConflictError, ValidationDomainError) as exc:
        err_msg = _extract_validation_message(exc) if isinstance(exc, ValidationError) else str(exc)
        return templates.TemplateResponse(
            request,
            "partials/supplier_drawer_form.html",
            {"mode": "create", "supplier_id": None, "error": err_msg, "form_data": form_data},
        )

    filters = _suppliers_filters_from_hx_url(request)
    filters["page"] = 1
    table_ctx = _load_suppliers_table_data(db, filters)
    table_ctx["current_user"] = current_user
    table_ctx["oob_swap"] = True
    return templates.TemplateResponse(
        request,
        "partials/suppliers_table.html",
        table_ctx,
        headers=_hx_trigger_header(
            {
                "closeDrawer": True,
                "showToast": {"message": f"Added supplier {created.name}.", "variant": "success"},
            }
        ),
    )


@router.get("/suppliers/{supplier_id}/edit", response_class=HTMLResponse)
def edit_supplier_drawer(
    request: Request,
    supplier_id: int = ApiPath(..., ge=1, le=MAX_SQLITE_INT),
    db: Session = Depends(get_db),
    _current_user: User = Depends(get_ui_user),
) -> HTMLResponse:
    """Render the Edit Supplier slide-over drawer."""
    try:
        sup = supplier_service.get_supplier(db, supplier_id)
    except NotFoundError as exc:
        return HTMLResponse(
            f'<div class="drawer-header"><h2 id="drawer-title" class="drawer-title">Not Found</h2>'
            f'<button type="button" class="icon-btn" data-drawer-close aria-label="Close drawer">&times;</button></div>'
            f'<div class="drawer-body"><div class="banner banner-danger">{exc}</div></div>',
            status_code=404,
        )

    return templates.TemplateResponse(
        request,
        "partials/supplier_drawer_form.html",
        {
            "mode": "edit",
            "supplier_id": sup.id,
            "error": None,
            "form_data": {
                "name": sup.name,
                "contact_name": sup.contact_name or "",
                "phone": sup.phone or "",
                "email": sup.email or "",
                "address": sup.address or "",
                "notes": sup.notes or "",
                "is_active": sup.is_active,
            },
        },
    )


@router.post("/suppliers/{supplier_id}/edit", response_class=HTMLResponse)
def edit_supplier_submit(
    request: Request,
    supplier_id: int = ApiPath(..., ge=1, le=MAX_SQLITE_INT),
    name: str = Form(default=""),
    contact_name: str = Form(default=""),
    phone: str = Form(default=""),
    email: str = Form(default=""),
    address: str = Form(default=""),
    notes: str = Form(default=""),
    is_active: str | None = Form(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    client_ip: str = Depends(get_client_ip),
) -> HTMLResponse:
    """Update a supplier from the drawer form and swap updated table OOB."""
    active_bool = _parse_bool_flag(is_active)
    form_data = {
        "name": name,
        "contact_name": contact_name,
        "phone": phone,
        "email": email,
        "address": address,
        "notes": notes,
        "is_active": active_bool,
    }
    try:
        payload = SupplierUpdateRequest(
            name=name,
            contact_name=contact_name or None,
            phone=phone or None,
            email=email or None,
            address=address or None,
            notes=notes or None,
            is_active=active_bool,
        )
        updated = supplier_service.update_supplier(
            db, supplier_id=supplier_id, payload=payload, actor=current_user, ip_address=client_ip
        )
    except (ValueError, ValidationError, ConflictError, NotFoundError, ValidationDomainError) as exc:
        err_msg = _extract_validation_message(exc) if isinstance(exc, ValidationError) else str(exc)
        return templates.TemplateResponse(
            request,
            "partials/supplier_drawer_form.html",
            {
                "mode": "edit",
                "supplier_id": supplier_id,
                "error": err_msg,
                "form_data": form_data,
            },
        )

    filters = _suppliers_filters_from_hx_url(request)
    table_ctx = _load_suppliers_table_data(db, filters)
    table_ctx["current_user"] = current_user
    table_ctx["oob_swap"] = True
    return templates.TemplateResponse(
        request,
        "partials/suppliers_table.html",
        table_ctx,
        headers=_hx_trigger_header(
            {
                "closeDrawer": True,
                "showToast": {"message": f"Saved changes to {updated.name}.", "variant": "success"},
            }
        ),
    )


@router.post("/suppliers/{supplier_id}/delete", response_class=HTMLResponse)
def delete_supplier_submit(
    request: Request,
    supplier_id: int = ApiPath(..., ge=1, le=MAX_SQLITE_INT),
    soft: bool = Query(default=False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    client_ip: str = Depends(get_client_ip),
) -> HTMLResponse:
    """Admin-only delete or soft-deactivate action returning updated suppliers table."""
    filters = _suppliers_filters_from_hx_url(request)
    if current_user.role != "admin":
        table_ctx = _load_suppliers_table_data(db, filters)
        table_ctx["current_user"] = current_user
        table_ctx["oob_swap"] = False
        return templates.TemplateResponse(
            request,
            "partials/suppliers_table.html",
            table_ctx,
            status_code=403,
            headers=_hx_trigger_header(
                {"showToast": {"message": "Only administrators can delete suppliers.", "variant": "error"}}
            ),
        )

    try:
        supplier_service.delete_supplier(
            db, supplier_id=supplier_id, actor=current_user, soft=soft, ip_address=client_ip
        )
        toast_msg = "Supplier deactivated." if soft else "Supplier deleted."
        toast_variant = "success"
    except (ConflictError, NotFoundError) as exc:
        toast_msg = str(exc)
        toast_variant = "warning"

    table_ctx = _load_suppliers_table_data(db, filters)
    table_ctx["current_user"] = current_user
    table_ctx["oob_swap"] = False
    return templates.TemplateResponse(
        request,
        "partials/suppliers_table.html",
        table_ctx,
        headers=_hx_trigger_header({"showToast": {"message": toast_msg, "variant": toast_variant}}),
    )


# ==================== Settings, Users & Data Tools (Phase 13) ====================


def _list_recent_audit_logs(db: Session, limit: int = 15) -> list[dict[str, Any]]:
    rows = db.execute(
        select(AuditLog, User.username)
        .outerjoin(User, AuditLog.user_id == User.id)
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(limit)
    ).all()
    return [
        {
            "created_at": row[0].created_at,
            "action": row[0].action,
            "entity_type": row[0].entity_type,
            "entity_id": row[0].entity_id,
            "username": row[1],
        }
        for row in rows
    ]


@router.get("/settings", response_class=HTMLResponse)
def settings_page(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    app_settings: Settings = Depends(get_app_settings),
) -> HTMLResponse:
    """Render the Settings & Administration page."""
    ctx = _base_context(request, db, current_user, app_settings, active_nav="settings")
    if current_user.role == "admin":
        ctx["users"] = auth_service.list_users(db)
        ctx["audit_logs"] = _list_recent_audit_logs(db)
    else:
        ctx["users"] = []
        ctx["audit_logs"] = []
    ctx["oob_swap"] = False
    return templates.TemplateResponse(request, "settings.html", ctx)


@router.post("/settings/import-csv", response_class=HTMLResponse)
async def settings_import_csv(
    request: Request,
    file: UploadFile = File(...),
    on_duplicate_batch: str = Form(default="skip"),
    dry_run: str | None = Form(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    client_ip: str = Depends(get_client_ip),
) -> HTMLResponse:
    """Run CSV inventory import from Settings and render inline summary report."""
    is_dry_run = _parse_bool_flag(dry_run)
    policy = on_duplicate_batch if on_duplicate_batch in ("skip", "adjust") else "skip"
    raw_bytes = await file.read()
    try:
        csv_text = raw_bytes.decode("utf-8")
        report = data_service.import_inventory_csv(
            db,
            csv_text=csv_text,
            actor=current_user,
            filename=file.filename,
            dry_run=is_dry_run,
            on_duplicate_batch=policy,  # type: ignore[arg-type]
            strict=True,
            ip_address=client_ip,
        )
        if is_dry_run:
            db.rollback()
    except UnicodeDecodeError:
        return templates.TemplateResponse(
            request,
            "partials/data_import_result.html",
            {
                "title": "CSV Import",
                "error": "CSV file must be UTF-8 encoded.",
                "errors": [],
                "summary_items": [],
                "dry_run": is_dry_run,
            },
        )
    except CsvImportValidationError as exc:
        return templates.TemplateResponse(
            request,
            "partials/data_import_result.html",
            {
                "title": "CSV Import",
                "error": str(exc),
                "errors": exc.report.errors,
                "summary_items": [],
                "dry_run": is_dry_run,
            },
        )
    except ValidationDomainError as exc:
        return templates.TemplateResponse(
            request,
            "partials/data_import_result.html",
            {
                "title": "CSV Import",
                "error": str(exc),
                "errors": [],
                "summary_items": [],
                "dry_run": is_dry_run,
            },
        )

    summary_items = [
        f"Rows processed: {report.rows_processed}",
        f"Medicines created: {report.medicines_created}, Suppliers created: {report.suppliers_created}",
        f"Batches created: {report.batches_created}, Adjusted: {report.batches_adjusted}, Skipped: {report.batches_skipped}",
        f"Stock movements recorded: {report.stock_movements_created}",
    ]
    return templates.TemplateResponse(
        request,
        "partials/data_import_result.html",
        {
            "title": "CSV Import Complete",
            "error": None,
            "errors": [],
            "summary_items": summary_items,
            "dry_run": is_dry_run,
        },
        headers=_hx_trigger_header(
            {
                "showToast": {
                    "message": "CSV dry run complete." if is_dry_run else "CSV import completed.",
                    "variant": "success",
                }
            }
        ),
    )


@router.post("/settings/migrate-legacy", response_class=HTMLResponse)
async def settings_migrate_legacy(
    request: Request,
    file: UploadFile = File(...),
    dry_run: str | None = Form(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    client_ip: str = Depends(get_client_ip),
) -> HTMLResponse:
    """Admin-only legacy inventory.db migration from Settings."""
    if current_user.role != "admin":
        return templates.TemplateResponse(
            request,
            "partials/data_import_result.html",
            {
                "title": "Legacy Migration",
                "error": "Only administrators can run legacy database migration.",
                "errors": [],
                "summary_items": [],
                "dry_run": False,
            },
            status_code=403,
        )

    is_dry_run = _parse_bool_flag(dry_run)
    raw_bytes = await file.read()
    if not raw_bytes:
        return templates.TemplateResponse(
            request,
            "partials/data_import_result.html",
            {
                "title": "Legacy Migration",
                "error": "Uploaded legacy database file is empty.",
                "errors": [],
                "summary_items": [],
                "dry_run": is_dry_run,
            },
        )

    try:
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "legacy_inventory.db"
            db_path.write_bytes(raw_bytes)
            report = migrate_legacy_db(
                db,
                db_path,
                actor=current_user,
                dry_run=is_dry_run,
                ip_address=client_ip,
            )
            if is_dry_run:
                db.rollback()
    except ValidationDomainError as exc:
        return templates.TemplateResponse(
            request,
            "partials/data_import_result.html",
            {
                "title": "Legacy Migration",
                "error": str(exc),
                "errors": [],
                "summary_items": [],
                "dry_run": is_dry_run,
            },
        )

    summary_items = [
        f"Users migrated: {report.users_migrated} (skipped: {report.users_skipped}; password reset forced)",
        f"Medicines created: {report.medicines_created}, Batches created: {report.batches_created} (skipped: {report.batches_skipped})",
        f"Stock movements recorded: {report.stock_movements_created}",
    ]
    return templates.TemplateResponse(
        request,
        "partials/data_import_result.html",
        {
            "title": "Legacy Migration Complete",
            "error": None,
            "errors": report.errors + report.warnings,
            "summary_items": summary_items,
            "dry_run": is_dry_run,
        },
        headers=_hx_trigger_header(
            {
                "showToast": {
                    "message": "Legacy migration preview ready." if is_dry_run else "Legacy migration complete.",
                    "variant": "success",
                }
            }
        ),
    )


@router.get("/settings/users/new", response_class=HTMLResponse)
def new_user_drawer(
    request: Request,
    current_user: User = Depends(get_ui_user),
) -> HTMLResponse:
    """Admin-only Add User slide-over drawer."""
    if current_user.role != "admin":
        return HTMLResponse('<div class="banner banner-danger">Administrator access required.</div>', status_code=403)
    return templates.TemplateResponse(
        request,
        "partials/user_drawer_form.html",
        {
            "mode": "create",
            "target_user_id": None,
            "error": None,
            "form_data": {
                "username": "",
                "full_name": "",
                "role": "pharmacist",
                "is_active": True,
                "must_reset_password": True,
            },
        },
    )


@router.post("/settings/users", response_class=HTMLResponse)
def create_user_submit(
    request: Request,
    username: str = Form(default=""),
    full_name: str = Form(default=""),
    role: str = Form(default="pharmacist"),
    password: str = Form(default=""),
    must_reset_password: str | None = Form(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    client_ip: str = Depends(get_client_ip),
) -> HTMLResponse:
    """Admin-only user creation from Settings drawer."""
    if current_user.role != "admin":
        return HTMLResponse('<div class="banner banner-danger">Administrator access required.</div>', status_code=403)

    reset_flag = _parse_bool_flag(must_reset_password)
    form_data = {
        "username": username,
        "full_name": full_name,
        "role": role,
        "is_active": True,
        "must_reset_password": reset_flag,
    }
    try:
        payload = UserCreateRequest(
            username=username.strip(),
            full_name=full_name,
            role=role,  # type: ignore[arg-type]
            password=password,
            must_reset_password=reset_flag,
        )
        created = auth_service.create_user(
            db, payload=payload, actor=current_user, ip_address=client_ip
        )
    except (ValueError, ValidationError, ConflictError, ValidationDomainError) as exc:
        err_msg = _extract_validation_message(exc) if isinstance(exc, ValidationError) else str(exc)
        return templates.TemplateResponse(
            request,
            "partials/user_drawer_form.html",
            {"mode": "create", "target_user_id": None, "error": err_msg, "form_data": form_data},
        )

    return templates.TemplateResponse(
        request,
        "partials/settings_users_table.html",
        {"users": auth_service.list_users(db), "oob_swap": True},
        headers=_hx_trigger_header(
            {
                "closeDrawer": True,
                "showToast": {"message": f"Created user @{created.username}.", "variant": "success"},
            }
        ),
    )


@router.get("/settings/users/{target_user_id}/edit", response_class=HTMLResponse)
def edit_user_drawer(
    request: Request,
    target_user_id: int = ApiPath(..., ge=1, le=MAX_SQLITE_INT),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
) -> HTMLResponse:
    """Admin-only Edit User slide-over drawer."""
    if current_user.role != "admin":
        return HTMLResponse('<div class="banner banner-danger">Administrator access required.</div>', status_code=403)
    target = db.get(User, target_user_id)
    if target is None:
        return HTMLResponse(
            '<div class="drawer-header"><h2 id="drawer-title" class="drawer-title">Not Found</h2>'
            '<button type="button" class="icon-btn" data-drawer-close aria-label="Close drawer">&times;</button></div>'
            '<div class="drawer-body"><div class="banner banner-danger">User not found.</div></div>',
            status_code=404,
        )
    return templates.TemplateResponse(
        request,
        "partials/user_drawer_form.html",
        {
            "mode": "edit",
            "target_user_id": target.id,
            "error": None,
            "form_data": {
                "username": target.username,
                "full_name": target.full_name,
                "role": target.role,
                "is_active": target.is_active,
                "must_reset_password": target.must_reset_password,
            },
        },
    )


@router.post("/settings/users/{target_user_id}/edit", response_class=HTMLResponse)
def edit_user_submit(
    request: Request,
    target_user_id: int = ApiPath(..., ge=1, le=MAX_SQLITE_INT),
    full_name: str = Form(default=""),
    role: str = Form(default="pharmacist"),
    is_active: str | None = Form(default=None),
    must_reset_password: str | None = Form(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_ui_user),
    client_ip: str = Depends(get_client_ip),
) -> HTMLResponse:
    """Admin-only user update from Settings drawer."""
    if current_user.role != "admin":
        return HTMLResponse('<div class="banner banner-danger">Administrator access required.</div>', status_code=403)

    target = db.get(User, target_user_id)
    target_username = target.username if target else str(target_user_id)
    active_flag = _parse_bool_flag(is_active)
    reset_flag = _parse_bool_flag(must_reset_password)
    form_data = {
        "username": target_username,
        "full_name": full_name,
        "role": role,
        "is_active": active_flag,
        "must_reset_password": reset_flag,
    }
    try:
        payload = UserUpdateRequest(
            full_name=full_name,
            role=role,  # type: ignore[arg-type]
            is_active=active_flag,
            must_reset_password=reset_flag,
        )
        updated = auth_service.update_user(
            db, user_id=target_user_id, payload=payload, actor=current_user, ip_address=client_ip
        )
    except (ValueError, ValidationError, NotFoundError, ConflictError, ValidationDomainError) as exc:
        err_msg = _extract_validation_message(exc) if isinstance(exc, ValidationError) else str(exc)
        return templates.TemplateResponse(
            request,
            "partials/user_drawer_form.html",
            {
                "mode": "edit",
                "target_user_id": target_user_id,
                "error": err_msg,
                "form_data": form_data,
            },
        )

    return templates.TemplateResponse(
        request,
        "partials/settings_users_table.html",
        {"users": auth_service.list_users(db), "oob_swap": True},
        headers=_hx_trigger_header(
            {
                "closeDrawer": True,
                "showToast": {"message": f"Updated user @{updated.username}.", "variant": "success"},
            }
        ),
    )


def build_login_redirect_response(request: Request, next_url: str) -> Response:
    """Create either an HX-Redirect header or a 303 redirect to /login."""
    encoded_next = quote(next_url, safe="/?=&")
    login_url = f"/login?next={encoded_next}" if next_url and next_url != "/" else "/login"
    if _is_htmx(request):
        return Response(status_code=200, headers={"HX-Redirect": login_url})
    return RedirectResponse(url=login_url, status_code=303)


def build_force_password_redirect_response(request: Request) -> Response:
    """Create either an HX-Redirect header or a 303 redirect to /account/force-password."""
    target = "/account/force-password"
    if _is_htmx(request):
        return Response(status_code=200, headers={"HX-Redirect": target})
    return RedirectResponse(url=target, status_code=303)

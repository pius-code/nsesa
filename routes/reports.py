# routes/reports.py
from beanie import PydanticObjectId
from fastapi import APIRouter, Depends, Query, Response
from middleware.auth import require_any_permission
from model.Stakeholder import Stakeholder
from repository.reports import get_financial_report, generate_pdf_report
from schema.report import FinancialReportResponse

router = APIRouter(prefix="/api/v1/reports", tags=["reports"])


@router.get("/summary", response_model=FinancialReportResponse)
async def get_report_summary(
    period: str = Query(default="weekly", description="weekly | monthly | custom"),
    start_date: str | None = Query(default=None, description="YYYY-MM-DD"),
    end_date: str | None = Query(default=None, description="YYYY-MM-DD"),
    branch_name: str | None = Query(default=None, description="Optional branch filter"),
    user_id: str = Depends(require_any_permission("can_view_own_branch_report", "can_view_all_reports")),
):
    """Financial report summary with gross profit and margin metrics"""
    worker = await Stakeholder.get(PydanticObjectId(user_id))
    if not worker or not worker.worker_shop_name:
        return Response(status_code=400, content="Shop not found")

    perms = worker.permissions or {}
    effective_branch = branch_name
    # If worker cannot view all reports and is not an admin, lock to their own branch
    if not perms.get("can_view_all_reports", False) and worker.worker_role not in ("admin", "super_admin"):
        effective_branch = worker.worker_branch_name

    return await get_financial_report(
        shop_name=worker.worker_shop_name,
        period=period,
        start_date=start_date,
        end_date=end_date,
        branch_name=effective_branch,
    )


@router.get("/pdf")
async def download_report_pdf(
    period: str = Query(default="weekly", description="weekly | monthly | custom"),
    start_date: str | None = Query(default=None, description="YYYY-MM-DD"),
    end_date: str | None = Query(default=None, description="YYYY-MM-DD"),
    branch_name: str | None = Query(default=None, description="Optional branch filter"),
    user_id: str = Depends(require_any_permission("can_view_own_branch_report", "can_view_all_reports")),
):
    """Downloadable PDF financial report"""
    worker = await Stakeholder.get(PydanticObjectId(user_id))
    if not worker or not worker.worker_shop_name:
        return Response(status_code=400, content="Shop not found")

    perms = worker.permissions or {}
    effective_branch = branch_name
    if not perms.get("can_view_all_reports", False) and worker.worker_role not in ("admin", "super_admin"):
        effective_branch = worker.worker_branch_name

    report_data = await get_financial_report(
        shop_name=worker.worker_shop_name,
        period=period,
        start_date=start_date,
        end_date=end_date,
        branch_name=effective_branch,
    )

    pdf_bytes = generate_pdf_report(report_data)
    filename = f"financial-report-{period}-{worker.worker_shop_name.lower().replace(' ', '-')}.pdf"

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=\"{filename}\""},
    )

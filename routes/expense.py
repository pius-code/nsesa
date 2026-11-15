from fastapi import APIRouter, Depends, Query
from schema.expense import ExpenseCreate, ExpenseUpdate, ExpenseResponse
from repository.expense import (
    create_expense,
    get_shop_expenses,
    update_expense,
    delete_expense,
)
from middleware.auth import require_permission

router = APIRouter(prefix="/api/v1/expenses", tags=["expenses"])


@router.post("", response_model=ExpenseResponse)
async def add_expense(payload: ExpenseCreate, worker_id: str = Depends(require_permission("can_manage_expenses"))):
    """Permission: can_manage_expenses — record a new shop expense"""
    return await create_expense(payload, worker_id)


@router.get("", response_model=list[ExpenseResponse])
async def list_expenses(
    start_date: str | None = Query(default=None, description="YYYY-MM-DD"),
    end_date: str | None = Query(default=None, description="YYYY-MM-DD"),
    category: str | None = Query(default=None, description="Category filter"),
    branch_name: str | None = Query(default=None, description="Branch filter (admin/global only)"),
    limit: int = Query(default=100, ge=1, le=500),
    skip: int = Query(default=0, ge=0),
    worker_id: str = Depends(require_permission("can_manage_expenses")),
):
    """Permission: can_manage_expenses — view expenses for their shop / branch"""
    return await get_shop_expenses(
        user_id=worker_id,
        start_date=start_date,
        end_date=end_date,
        category=category,
        branch_name=branch_name,
        limit=limit,
        skip=skip,
    )


@router.patch("/{expense_id}", response_model=ExpenseResponse)
async def edit_expense(
    expense_id: str,
    payload: ExpenseUpdate,
    worker_id: str = Depends(require_permission("can_manage_expenses")),
):
    """Permission: can_manage_expenses — edit an existing expense"""
    return await update_expense(expense_id, payload, worker_id)


@router.delete("/{expense_id}")
async def remove_expense(
    expense_id: str,
    worker_id: str = Depends(require_permission("can_manage_expenses")),
):
    """Permission: can_manage_expenses — delete an expense"""
    return await delete_expense(expense_id, worker_id)


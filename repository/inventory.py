from model.Inventory import Inventory
from model.Category import Category
from model.Branch import Branch
from model.StockMovement import StockMovement
from schema.inventory import (
    InventoryCreate,
    InventoryUpdate,
    InventoryRestockRequest,
    BulkImportRowResult,
    BulkImportResponse,
)
from beanie import PydanticObjectId
from model.Stakeholder import Stakeholder
from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError
from datetime import datetime, timezone
import csv
import io
import re


async def _resolve_category(category_id: str | None, shop_name: str) -> Category | None: # noqa
    if not category_id:
        return None
    category = await Category.get(PydanticObjectId(category_id))
    if not category or category.is_deleted or category.worker_shop_name != shop_name: # noqa
        raise HTTPException(status_code=404, detail="Category not found")
    return category


async def add_to_shop_inventory(payload: InventoryCreate, admin: str):
    worker_admin = await Stakeholder.find_one(Stakeholder.id == PydanticObjectId(admin))  # noqa
    if not worker_admin:
        return {"message": "Unauthorized to add inventory items"}  # noqa
    worker_admin_shop_name = worker_admin.worker_shop_name

    if worker_admin.worker_role not in ["admin", "super_admin"]:
        branch_name = worker_admin.worker_branch_name or None
    else:
        branch_name = payload.branch_name.strip() if payload.branch_name else (worker_admin.worker_branch_name or None)

    category = await _resolve_category(payload.category_id, worker_admin_shop_name)

    new_inventory_item = Inventory(
        product_name=payload.product_name,
        product_price=payload.product_price,
        cost_price=payload.cost_price or 0.0,
        amount_available=payload.amount_available,
        sku=payload.sku or None,
        created_by=admin,
        worker_shop_name=worker_admin_shop_name,
        branch_name=branch_name,
        category_id=str(category.id) if category else None,
        category_name=category.name if category else None,
        supplier_name=payload.supplier_name or None,
        supplier_contact=payload.supplier_contact or None,
    )
    try:
        await new_inventory_item.insert()
        # Log initial stock movement for the product ledger
        movement = StockMovement(
            product_id=str(new_inventory_item.id),
            product_name=new_inventory_item.product_name,
            sku=new_inventory_item.sku,
            shop_name=worker_admin_shop_name,
            branch_name=new_inventory_item.branch_name or worker_admin.worker_branch_name or "Main Branch",
            movement_type="INITIAL",
            quantity_change=new_inventory_item.amount_available,
            previous_quantity=0,
            new_quantity=new_inventory_item.amount_available,
            unit_cost=new_inventory_item.cost_price or 0.0,
            unit_price=new_inventory_item.product_price,
            performed_by_id=str(worker_admin.id),
            performed_by_name=worker_admin.worker_name,
            reason="Initial stock upon product creation",
            created_at=datetime.now(timezone.utc),
        )
        await movement.insert()
    except DuplicateKeyError:
        raise HTTPException(status_code=400, detail="Another product in this shop already uses that SKU") # noqa
    return {
        "message": "Inventory item added successfully",
        "inventory_id": str(new_inventory_item.id),
    }


async def get_all_inventory_items_for_shop(worker_id: str, branch_name: str | None = None):
    worker = await Stakeholder.find_one(Stakeholder.id == PydanticObjectId(worker_id))  # noqa
    if not worker:
        return {"message": "Unauthorized to view inventory items"}  # noqa
    filters = [Inventory.worker_shop_name == worker.worker_shop_name, Inventory.is_deleted == False] # noqa

    perms = worker.permissions or {}
    is_global = perms.get("is_global", False) or worker.worker_role in ("admin", "super_admin")

    main_branch = await Branch.find_one(
        Branch.shop_name == worker.worker_shop_name,
        Branch.is_main == True,
        Branch.is_active == True,
    )

    # If branch_name is explicitly provided (e.g. from an admin filter dropdown or "all"), use it.
    # Otherwise, default to the worker's active operating branch.
    target_branch = branch_name if branch_name is not None else worker.worker_branch_name

    if target_branch and target_branch.strip().lower() != "all":
        is_main = main_branch and main_branch.branch_name.strip().lower() == target_branch.strip().lower()
        if is_main:
            filters.append(
                {
                    "$or": [
                        {"branch_name": target_branch},
                        {"branch_name": None},
                        {"branch_name": ""},
                        {"branch_name": {"$regex": r"^main(\s+branch)?$", "$options": "i"}},
                    ]
                }
            )
        else:
            filters.append(Inventory.branch_name == target_branch)

    items = await Inventory.find(*filters).sort(-Inventory.updated_at).to_list()
    return items



async def update_inventory_item(inventory_id: str, payload: InventoryUpdate, admin: str): # noqa
    admin_record = await Stakeholder.find_one(Stakeholder.id == PydanticObjectId(admin))  # noqa
    if not admin_record:
        raise HTTPException(status_code=403, detail="Unauthorized")

    item = await Inventory.get(PydanticObjectId(inventory_id))
    if not item:
        raise HTTPException(status_code=404, detail="Inventory item not found")

    if item.worker_shop_name != admin_record.worker_shop_name:
        raise HTTPException(status_code=403, detail="Item does not belong to your shop")  # noqa

    if admin_record.worker_role not in ["admin", "super_admin"]:
        if item.branch_name and admin_record.worker_branch_name and item.branch_name != admin_record.worker_branch_name:
            raise HTTPException(status_code=403, detail="Cannot edit stock for another branch")

    update_data = payload.model_dump(exclude_none=True)

    if "category_id" in update_data:
        category = await _resolve_category(update_data.pop("category_id"), admin_record.worker_shop_name) # noqa
        item.category_id = str(category.id) if category else None
        item.category_name = category.name if category else None

    if "amount_available" in update_data:
        item.amount_available = update_data.pop("amount_available")
        item.is_available = item.amount_available > 0

    for field, value in update_data.items():
        setattr(item, field, value)

    try:
        await item.save()
    except DuplicateKeyError:
        raise HTTPException(status_code=400, detail="Another product in this shop already uses that SKU") # noqa
    return {"message": "Inventory item updated successfully", "item": item}


async def delete_inventory_item(inventory_id: str, admin: str):
    admin_record = await Stakeholder.find_one(Stakeholder.id == PydanticObjectId(admin))  # noqa
    if not admin_record:
        raise HTTPException(status_code=403, detail="Unauthorized")

    item = await Inventory.get(PydanticObjectId(inventory_id))
    if not item:
        raise HTTPException(status_code=404, detail="Inventory item not found")

    if item.worker_shop_name != admin_record.worker_shop_name:
        raise HTTPException(status_code=403, detail="Item does not belong to your shop")  # noqa

    item.is_deleted = True
    await item.save()
    return {"message": "Inventory item deleted successfully"}


COLUMN_ALIASES = {
    "product_name": {
        "product_name", "product name", "product", "name", "item_name", "item name", "item"
    },
    "product_price": {
        "product_price", "product price", "retail_price", "retail price", "retail price (ghs)", "price", "selling_price", "selling price", "unit_price", "unit price"
    },
    "amount_available": {
        "amount_available", "amount available", "quantity in stock", "quantity", "qty", "stock", "stock count", "units"
    },
    "cost_price": {
        "cost_price", "cost price", "cost price (ghs)", "cost", "unit_cost", "unit cost", "purchase_price", "purchase price"
    },
    "sku": {
        "sku", "barcode", "item_sku", "product_sku", "code"
    },
    "category": {
        "category", "category_name", "category name", "department"
    },
    "branch": {
        "branch", "branch_name", "branch name", "location", "store"
    },
    "supplier_name": {
        "supplier_name", "supplier name", "supplier", "vendor", "vendor_name"
    },
    "supplier_contact": {
        "supplier_contact", "supplier contact", "supplier_phone", "supplier phone", "vendor_contact", "contact"
    },
}


def _clean_numeric(val: str | None, default: float = 0.0) -> float:
    if val is None or str(val).strip() == "":
        return default
    cleaned = re.sub(r"[^\d.-]", "", str(val).strip())
    try:
        return float(cleaned)
    except ValueError:
        return default


async def bulk_import_inventory(file_bytes: bytes, admin: str) -> BulkImportResponse:
    worker_admin = await Stakeholder.find_one(Stakeholder.id == PydanticObjectId(admin))  # noqa
    if not worker_admin:
        raise HTTPException(status_code=403, detail="Unauthorized")

    try:
        text = file_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="File must be UTF-8 encoded CSV") # noqa

    reader = csv.reader(io.StringIO(text))
    rows = [r for r in reader if any(field.strip() for field in r)]
    if not rows:
        raise HTTPException(status_code=400, detail="CSV file is empty")

    raw_headers = rows[0]
    col_map: dict[int, str] = {}
    for idx, header in enumerate(raw_headers):
        clean_header = header.strip().lower()
        for canonical, aliases in COLUMN_ALIASES.items():
            if clean_header in aliases:
                col_map[idx] = canonical
                break

    mapped_keys = set(col_map.values())
    required_keys = {"product_name", "product_price", "amount_available"}
    if not required_keys.issubset(mapped_keys):
        missing = required_keys - mapped_keys
        missing_friendly = {
            "product_name": "Product Name (or product_name)",
            "product_price": "Retail Price (or product_price)",
            "amount_available": "Quantity in Stock (or amount_available)",
        }
        missing_names = [missing_friendly.get(m, m) for m in sorted(missing)]
        raise HTTPException(
            status_code=400,
            detail=f"Missing required columns in CSV: {', '.join(missing_names)}. Supported columns include: Product Name, Retail Price (GHS), Quantity in Stock, SKU, Category, Branch, Cost Price (GHS), Supplier Name, Supplier Contact.",
        )

    categories = await Category.find(
        Category.worker_shop_name == worker_admin.worker_shop_name,
        Category.is_deleted == False, # noqa
    ).to_list()
    category_by_name = {c.name.strip().lower(): c for c in categories}

    results: list[BulkImportRowResult] = []
    created = 0

    for row_number, row in enumerate(rows[1:], start=2):  # header is row 1
        row_data: dict[str, str] = {}
        for idx, val in enumerate(row):
            if idx in col_map:
                row_data[col_map[idx]] = val.strip()

        product_name = row_data.get("product_name", "").strip()
        price_raw = row_data.get("product_price", "").strip()
        amount_raw = row_data.get("amount_available", "").strip()
        cost_raw = row_data.get("cost_price", "").strip()
        sku = row_data.get("sku", "").strip() or None
        category_name = row_data.get("category", "").strip()
        supplier_name = row_data.get("supplier_name", "").strip() or None
        supplier_contact = row_data.get("supplier_contact", "").strip() or None

        # Determine target branch
        row_branch = row_data.get("branch", "").strip()
        if worker_admin.worker_role not in ["admin", "super_admin"]:
            branch = worker_admin.worker_branch_name or "Main Branch"
        else:
            branch = row_branch if row_branch else (worker_admin.worker_branch_name or "Main Branch")
        if branch.lower() in ("main", "main branch", ""):
            branch = "Main Branch"

        if not product_name:
            results.append(BulkImportRowResult(row=row_number, status="skipped", reason="Missing product_name"))
            continue

        try:
            price = _clean_numeric(price_raw, -1.0)
            amount = int(_clean_numeric(amount_raw, -1.0))
            cost_price = _clean_numeric(cost_raw, 0.0)
            if price < 0 or amount < 0:
                raise ValueError("Negative values")
        except (ValueError, TypeError):
            results.append(BulkImportRowResult(
                row=row_number, status="skipped", product_name=product_name,
                reason="product_price and amount_available must be valid positive numbers",
            ))
            continue

        category = category_by_name.get(category_name.lower()) if category_name else None

        # Check if item already exists by SKU or by Product Name in this branch
        existing_item = None
        if sku:
            existing_item = await Inventory.find_one(
                Inventory.worker_shop_name == worker_admin.worker_shop_name,
                Inventory.branch_name == branch,
                Inventory.sku == sku,
                Inventory.is_deleted == False,
            )
        if not existing_item:
            existing_item = await Inventory.find_one(
                Inventory.worker_shop_name == worker_admin.worker_shop_name,
                Inventory.branch_name == branch,
                Inventory.product_name == product_name,
                Inventory.is_deleted == False,
            )

        if existing_item:
            prev_qty = existing_item.amount_available
            existing_item.product_price = price
            if cost_price > 0:
                existing_item.cost_price = cost_price
            existing_item.amount_available = amount
            if sku:
                existing_item.sku = sku
            if category:
                existing_item.category_id = str(category.id)
                existing_item.category_name = category.name
            if supplier_name:
                existing_item.supplier_name = supplier_name
            if supplier_contact:
                existing_item.supplier_contact = supplier_contact
            await existing_item.save()

            if prev_qty != amount:
                diff = amount - prev_qty
                movement = StockMovement(
                    product_id=str(existing_item.id),
                    product_name=existing_item.product_name,
                    sku=existing_item.sku,
                    shop_name=worker_admin.worker_shop_name,
                    branch_name=branch,
                    movement_type="ADJUSTMENT",
                    quantity_change=diff,
                    previous_quantity=prev_qty,
                    new_quantity=amount,
                    unit_cost=existing_item.cost_price or 0.0,
                    unit_price=existing_item.product_price,
                    performed_by_id=str(worker_admin.id),
                    performed_by_name=worker_admin.worker_name,
                    reason="Stock updated via bulk import",
                    created_at=datetime.now(timezone.utc),
                )
                await movement.insert()

            reason = "Updated existing product stock & price"
            if category_name and not category:
                reason += f" (Category '{category_name}' not found)"
            results.append(BulkImportRowResult(row=row_number, status="created", product_name=product_name, reason=reason))
            created += 1
            continue

        item = Inventory(
            product_name=product_name,
            product_price=price,
            cost_price=cost_price,
            amount_available=amount,
            sku=sku,
            branch_name=branch,
            created_by=admin,
            worker_shop_name=worker_admin.worker_shop_name,
            category_id=str(category.id) if category else None,
            category_name=category.name if category else None,
            supplier_name=supplier_name,
            supplier_contact=supplier_contact,
        )

        try:
            await item.insert()
            if item.amount_available > 0:
                movement = StockMovement(
                    product_id=str(item.id),
                    product_name=item.product_name,
                    sku=item.sku,
                    shop_name=worker_admin.worker_shop_name,
                    branch_name=branch,
                    movement_type="INITIAL",
                    quantity_change=item.amount_available,
                    previous_quantity=0,
                    new_quantity=item.amount_available,
                    unit_cost=item.cost_price or 0.0,
                    unit_price=item.product_price,
                    performed_by_id=str(worker_admin.id),
                    performed_by_name=worker_admin.worker_name,
                    reason="Initial stock via bulk import",
                    created_at=datetime.now(timezone.utc),
                )
                await movement.insert()
        except DuplicateKeyError:
            results.append(BulkImportRowResult(
                row=row_number, status="skipped", product_name=product_name,
                reason=f"SKU '{sku}' already exists in branch '{branch}'",
            ))
            continue

        reason = None
        if category_name and not category:
            reason = f"Category '{category_name}' not found — added without a category"
        results.append(BulkImportRowResult(row=row_number, status="created", product_name=product_name, reason=reason))
        created += 1

    return BulkImportResponse(
        total_rows=len(results),
        created=created,
        skipped=len(results) - created,
        results=results,
    )


async def restock_inventory_item(inventory_id: str, payload: InventoryRestockRequest, admin: str):
    worker_admin = await Stakeholder.find_one(Stakeholder.id == PydanticObjectId(admin))
    if not worker_admin:
        raise HTTPException(status_code=403, detail="Unauthorized")

    item = await Inventory.get(PydanticObjectId(inventory_id))
    if not item or item.is_deleted:
        raise HTTPException(status_code=404, detail="Inventory item not found")

    if item.worker_shop_name != worker_admin.worker_shop_name:
        raise HTTPException(status_code=403, detail="Item does not belong to your shop")

    prev_qty = item.amount_available
    new_qty = prev_qty + payload.added_quantity
    item.amount_available = new_qty
    item.is_available = new_qty > 0
    await item.save()

    reason = payload.reason.strip() if payload.reason and payload.reason.strip() else "No reason given"
    ts = payload.restock_date or datetime.now(timezone.utc)

    movement = StockMovement(
        product_id=str(item.id),
        product_name=item.product_name,
        sku=item.sku,
        shop_name=worker_admin.worker_shop_name,
        branch_name=item.branch_name or worker_admin.worker_branch_name or "Main Branch",
        movement_type="RESTOCK",
        quantity_change=payload.added_quantity,
        previous_quantity=prev_qty,
        new_quantity=new_qty,
        unit_cost=item.cost_price or 0.0,
        unit_price=item.product_price,
        performed_by_id=str(worker_admin.id),
        performed_by_name=worker_admin.worker_name,
        reason=reason,
        created_at=ts,
    )
    await movement.insert()

    return {
        "message": f"Successfully added {payload.added_quantity} units to stock.",
        "previous_quantity": prev_qty,
        "added_quantity": payload.added_quantity,
        "new_quantity": new_qty,
        "item": item,
    }


async def get_product_stock_logs(inventory_id: str, admin: str):
    worker_admin = await Stakeholder.find_one(Stakeholder.id == PydanticObjectId(admin))
    if not worker_admin:
        raise HTTPException(status_code=403, detail="Unauthorized")

    item = await Inventory.get(PydanticObjectId(inventory_id))
    if not item or item.is_deleted or item.worker_shop_name != worker_admin.worker_shop_name:
        raise HTTPException(status_code=404, detail="Inventory item not found")

    logs = await StockMovement.find(
        StockMovement.product_id == str(item.id),
        StockMovement.shop_name == worker_admin.worker_shop_name,
    ).sort(-StockMovement.created_at).to_list()

    # Fallback for legacy items: if no movement log exists yet, display initial stock entry
    if not logs:
        synthetic = StockMovement(
            product_id=str(item.id),
            product_name=item.product_name,
            sku=item.sku,
            shop_name=item.worker_shop_name,
            branch_name=item.branch_name or "Main Branch",
            movement_type="INITIAL",
            quantity_change=item.amount_available,
            previous_quantity=0,
            new_quantity=item.amount_available,
            unit_cost=item.cost_price or 0.0,
            unit_price=item.product_price,
            performed_by_id=item.created_by or "",
            performed_by_name="Store System",
            reason="Initial stock recorded",
            created_at=item.created_at or datetime.now(timezone.utc),
        )
        return [synthetic]

    return logs

import pytest
from model.Transaction import Transaction


def test_transaction_settings_contain_required_performance_indexes():
    """
    PERF-01 Reproduction Test:
    Transaction collection must have indexes configured for:
    - receipt_id (unique or sparse lookup index to prevent full collection scan on public e-receipts)
    - compound index on (at_shop, is_deleted, created_at) or (at_shop, status, created_at)
    """
    indexes = getattr(Transaction.Settings, "indexes", [])
    assert len(indexes) > 0, "PERF-01 FLAW: Transaction model has no indexes defined in Settings.indexes!"

    # Extract all indexed field combinations
    indexed_keys = []
    for idx in indexes:
        if hasattr(idx, "document") and "key" in idx.document:
            indexed_keys.append(list(idx.document["key"].keys()))
        elif isinstance(idx, list):
            indexed_keys.append([field[0] for field in idx])

    # Check for receipt_id index
    has_receipt_index = any("receipt_id" in keys for keys in indexed_keys)
    assert has_receipt_index, "PERF-01 FLAW: Missing index on 'receipt_id'!"

    # Check for compound index covering at_shop and created_at
    has_shop_created_index = any("at_shop" in keys and "created_at" in keys for keys in indexed_keys)
    assert has_shop_created_index, "PERF-01 FLAW: Missing compound index covering (at_shop, created_at)!"

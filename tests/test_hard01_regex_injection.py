import pytest
from model.Stakeholder import Stakeholder
from model.Client import Client
from repository.client import search_clients


@pytest.mark.asyncio
async def test_search_clients_with_special_regex_characters_does_not_crash_and_matches_literally():
    """
    HARD-01 Reproduction Test:
    A search query containing special regex characters like '+', '(', or '.*'
    must NOT cause a regex compilation exception (ReDoS / syntax error)
    and must treat characters literally.
    """
    worker = Stakeholder(
        worker_name="Cashier Jane",
        worker_shop_name="Regex Test Shop",
        worker_role="worker",
        worker_email="jane@regextest.com",
        worker_hashed_password="hashed_pwd",
        is_active=True,
    )
    await worker.insert()

    client1 = Client(
        client_name="Nana (CEO)",
        client_phone="+233244000111",
        worker_shop_name="Regex Test Shop",
        created_by="admin",
    )
    await client1.insert()

    # 1. Searching with an unbalanced regex parenthesis must NOT crash with 500 error
    results_paren = await search_clients(worker_id=str(worker.id), query="Nana (CEO")
    assert len(results_paren) == 1
    assert results_paren[0].client_name == "Nana (CEO)"

    # 2. Searching with '+' prefix must match literal '+' and not fail as a regex quantifier
    results_phone = await search_clients(worker_id=str(worker.id), query="+233")
    assert len(results_phone) == 1
    assert results_phone[0].client_phone == "+233244000111"

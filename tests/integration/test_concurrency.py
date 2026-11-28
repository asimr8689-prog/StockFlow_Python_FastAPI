"""Concurrent stock updates against a real PostgreSQL database.

Each worker uses its own database session (= its own connection and transaction), exactly
like concurrent API requests. Row locks (SELECT ... FOR UPDATE) must serialise them so that
stock is never oversold and never goes negative.
"""

import threading
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.exceptions import InsufficientStockError
from app.db.session import SessionLocal
from app.models import InventoryMovement, Product, User, Warehouse
from app.schemas.inventory import StockChangeRequest, TransferItemIn, TransferRequest
from app.services.inventory_service import InventoryService
from tests import factories


def _stock_out_worker(
    barrier: threading.Barrier, user_id: int, product_id: int, warehouse_id: int, quantity: int
) -> bool:
    with SessionLocal() as session:
        user = session.get(User, user_id)
        assert user is not None
        barrier.wait()
        try:
            InventoryService(session).stock_out(
                user,
                StockChangeRequest(
                    product_id=product_id, warehouse_id=warehouse_id, quantity=quantity
                ),
            )
            session.commit()
            return True
        except InsufficientStockError:
            session.rollback()
            return False


def test_two_simultaneous_withdrawals_cannot_oversell(
    db: Session, manager: User, warehouse_a: Warehouse
) -> None:
    product = factories.create_product(db, "HOT-1")
    factories.set_stock(db, product, warehouse_a, 10)
    barrier = threading.Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda _: _stock_out_worker(barrier, manager.id, product.id, warehouse_a.id, 7),
                range(2),
            )
        )
    assert sorted(results) == [False, True]
    assert factories.stock_of(db, product.id, warehouse_a.id) == 3


def test_many_concurrent_withdrawals_stop_exactly_at_zero(
    db: Session, manager: User, warehouse_a: Warehouse
) -> None:
    product = factories.create_product(db, "HOT-2")
    factories.set_stock(db, product, warehouse_a, 5)
    workers = 12
    barrier = threading.Barrier(workers)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(
            pool.map(
                lambda _: _stock_out_worker(barrier, manager.id, product.id, warehouse_a.id, 1),
                range(workers),
            )
        )
    assert results.count(True) == 5
    assert results.count(False) == workers - 5
    assert factories.stock_of(db, product.id, warehouse_a.id) == 0
    movements = db.scalar(
        select(func.count())
        .select_from(InventoryMovement)
        .where(InventoryMovement.product_id == product.id)
    )
    assert movements == 5
    # Ledger and balance agree: every movement's running balance is unique and >= 0.
    balances = db.scalars(
        select(InventoryMovement.balance_after).where(InventoryMovement.product_id == product.id)
    ).all()
    assert sorted(balances) == [0, 1, 2, 3, 4]


def _transfer_worker(
    barrier: threading.Barrier,
    user_id: int,
    product_id: int,
    source_id: int,
    destination_id: int,
) -> bool:
    with SessionLocal() as session:
        user = session.get(User, user_id)
        assert user is not None
        barrier.wait()
        InventoryService(session).transfer(
            user,
            TransferRequest(
                source_warehouse_id=source_id,
                destination_warehouse_id=destination_id,
                items=[TransferItemIn(product_id=product_id, quantity=1)],
            ),
        )
        session.commit()
        return True


def test_opposite_transfers_do_not_deadlock(
    db: Session, manager: User, warehouse_a: Warehouse, warehouse_b: Warehouse
) -> None:
    """A->B and B->A at the same time lock rows in the same (sorted) order, so PostgreSQL
    never has to abort one of them with a deadlock error."""
    product: Product = factories.create_product(db, "SWAP-1")
    factories.set_stock(db, product, warehouse_a, 50)
    factories.set_stock(db, product, warehouse_b, 50)
    rounds = 10
    barrier = threading.Barrier(2 * rounds)
    with ThreadPoolExecutor(max_workers=2 * rounds) as pool:
        futures = [
            pool.submit(
                _transfer_worker,
                barrier,
                manager.id,
                product.id,
                *((warehouse_a.id, warehouse_b.id) if i % 2 else (warehouse_b.id, warehouse_a.id)),
            )
            for i in range(2 * rounds)
        ]
        assert all(f.result(timeout=60) for f in futures)
    total = factories.stock_of(db, product.id, warehouse_a.id) + factories.stock_of(
        db, product.id, warehouse_b.id
    )
    assert total == 100

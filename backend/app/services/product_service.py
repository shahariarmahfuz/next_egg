from datetime import datetime, timezone
from typing import Optional, Sequence
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.exceptions.custom import BadRequestException, ConflictException, NotFoundException
from app.models.product import Product
from app.models.stock_adjustment import StockAdjustment
from app.models.user import User
from app.models.sale import SaleItem
from app.models.purchase import PurchaseItem
from app.models.sale_return import SaleReturnItem
from app.models.product_return import ProductReturnItem
from app.models.inventory_batch import InventoryBatch
from app.repositories.product_repository import product_repository
from app.schemas.product import ProductCreate, ProductUpdate
from app.services.inventory_helper import reconcile_uncovered_sales_for_batch


class ProductService:
    async def create_product(self, db: AsyncSession, product_in: ProductCreate) -> Product:
        """
        Creates a new catalog product.
        Opening stock automatically initializes the current stock.
        """
        # Product code handling
        if product_in.product_code and product_in.product_code.strip():
            existing_code = await product_repository.get_by_code(db, product_in.product_code.strip())
            if existing_code:
                raise ConflictException(f"Product code '{product_in.product_code}' already exists.")
            code = product_in.product_code.strip()
        else:
            code = await product_repository.generate_product_code(db)

        # Barcode uniqueness check if provided
        if product_in.barcode and product_in.barcode.strip():
            existing_barcode = await product_repository.get_by_barcode(db, product_in.barcode.strip())
            if existing_barcode:
                raise ConflictException(f"Product barcode '{product_in.barcode}' already exists.")

        # Create model dictionary
        product_data = product_in.model_dump()
        product_data["product_code"] = code

        # Automatic rule: Opening Stock initializes Current Stock
        product_data["current_stock"] = product_in.opening_stock

        product = await product_repository.create(db, obj_in=product_data)

        if product.product_type != "FARM" and product.opening_stock > 0:
            batch = InventoryBatch(
                product_id=product.id,
                purchase_id=None,
                quantity=product.opening_stock,
                remaining_quantity=product.opening_stock,
                unit_cost=product.opening_stock_unit_cost,
            )
            db.add(batch)
            await db.flush()

        return product

    async def update_product(
        self, db: AsyncSession, product_id: str, product_in: ProductUpdate
    ) -> Product:
        """
        Updates product attributes.
        Current stock and opening stock CANNOT be modified directly here.
        """
        product = await product_repository.get_by_id(db, id=product_id)
        if not product:
            raise NotFoundException(f"Product with ID '{product_id}' not found.")

        # Barcode uniqueness check if updated
        if product_in.barcode and product_in.barcode.strip() != (product.barcode or ""):
            existing_barcode = await product_repository.get_by_barcode(db, product_in.barcode.strip())
            if existing_barcode and existing_barcode.id != product_id:
                raise ConflictException(f"Product barcode '{product_in.barcode}' already exists.")

        update_data = product_in.model_dump(exclude_unset=True)
        return await product_repository.update(db, db_obj=product, obj_in=update_data)

    async def correct_stock(
        self,
        db: AsyncSession,
        product_id: str,
        new_stock: float,
        adjustment_type: str = "tracked",
        adjustment_date: Optional[datetime] = None,
        reason: Optional[str] = None,
        notes: Optional[str] = None,
        current_user: Optional[User] = None,
    ) -> Product:
        """
        Corrects product stock directly and records a date-stamped StockAdjustment entry.
        - adjustment_type="tracked": visible as an Adjust (+/-) line in Cash Book Print & Stock Report.
        - adjustment_type="direct": silent closing-stock adjustment (no Adjust line shown; Previous Stock preserved).
        Updates product.current_stock and adds/consumes InventoryBatches to match the new stock total (for non-FARM products).
        """
        adj_type = (adjustment_type or "tracked").strip().lower()
        if adj_type not in {"tracked", "direct"}:
            raise BadRequestException("Invalid adjustment_type. Must be 'tracked' or 'direct'.")

        product = await product_repository.get_by_id(db, id=product_id)
        if not product:
            raise NotFoundException(f"Product with ID '{product_id}' not found.")

        old_stock = float(product.current_stock or 0.0)
        new_stock_val = float(new_stock)
        diff = round(new_stock_val - old_stock, 4)
        if abs(diff) < 1e-6:
            return product

        if product.product_type != "FARM":
            if diff > 0:
                # Increase stock -> Create a new pseudo-batch
                batch = InventoryBatch(
                    product_id=product.id,
                    purchase_id=None,
                    quantity=diff,
                    remaining_quantity=diff,
                    unit_cost=product.opening_stock_unit_cost,
                )
                db.add(batch)
                await db.flush()
                await reconcile_uncovered_sales_for_batch(db, batch)
            else:
                # Decrease stock -> Consume existing batches FIFO
                qty_to_deduct = abs(diff)
                batch_query = select(InventoryBatch).where(
                    InventoryBatch.product_id == product.id,
                    InventoryBatch.remaining_quantity > 0
                ).order_by(InventoryBatch.purchase_date.asc(), InventoryBatch.created_at.asc())

                batch_result = await db.execute(batch_query)
                available_batches = batch_result.scalars().all()
                for b in available_batches:
                    if qty_to_deduct <= 0:
                        break
                    deduct = min(b.remaining_quantity, qty_to_deduct)
                    b.remaining_quantity = max(0.0, round(b.remaining_quantity - deduct, 4))
                    qty_to_deduct = max(0.0, round(qty_to_deduct - deduct, 4))
                    db.add(b)

        effective_dt = adjustment_date or datetime.now(timezone.utc)
        if effective_dt.tzinfo is None:
            effective_dt = effective_dt.replace(tzinfo=timezone.utc)
        else:
            effective_dt = effective_dt.astimezone(timezone.utc)

        adj_record = StockAdjustment(
            product_id=product.id,
            adjustment_type=adj_type,
            previous_stock=old_stock,
            new_stock=new_stock_val,
            quantity_change=diff,
            adjustment_date=effective_dt,
            reason=reason.strip() if reason and reason.strip() else None,
            notes=notes.strip() if notes and notes.strip() else None,
            created_by_user_id=current_user.id if current_user else None,
            created_by_user_name=(
                (current_user.full_name or current_user.username)
                if current_user
                else None
            ),
        )
        db.add(adj_record)

        product.current_stock = new_stock_val
        db.add(product)
        await db.commit()
        await db.refresh(product)
        return product

    async def get_stock_adjustments(
        self,
        db: AsyncSession,
        product_id: str,
        include_direct: bool = False,
        limit: int = 50,
    ) -> Sequence[StockAdjustment]:
        product = await product_repository.get_by_id(db, id=product_id)
        if not product:
            raise NotFoundException(f"Product with ID '{product_id}' not found.")

        stmt = select(StockAdjustment).where(StockAdjustment.product_id == product_id)
        if not include_direct:
            stmt = stmt.where(StockAdjustment.adjustment_type == "tracked")
        stmt = stmt.order_by(
            StockAdjustment.adjustment_date.desc(),
            StockAdjustment.created_at.desc(),
        ).limit(limit)
        res = await db.execute(stmt)
        return res.scalars().all()

    async def delete_product(self, db: AsyncSession, product_id: str) -> bool:
        product = await product_repository.get_by_id(db, id=product_id)
        if not product:
            raise NotFoundException(f"Product with ID '{product_id}' not found.")

        await db.delete(product)
        await db.commit()
        return True

    async def hard_delete_product(self, db: AsyncSession, product_id: str) -> bool:
        """
        Permanently hard deletes a product and all line items referencing it across all transaction tables:
        1. SaleItem
        2. PurchaseItem
        3. SaleReturnItem
        4. ProductReturnItem
        5. InventoryBatch
        6. Product record
        """
        product = await product_repository.get_by_id(db, id=product_id)
        if not product:
            raise NotFoundException(f"Product with ID '{product_id}' not found.")

        await db.execute(delete(SaleItem).where(SaleItem.product_id == product_id))
        await db.execute(delete(PurchaseItem).where(PurchaseItem.product_id == product_id))
        await db.execute(delete(SaleReturnItem).where(SaleReturnItem.product_id == product_id))
        await db.execute(delete(ProductReturnItem).where(ProductReturnItem.product_id == product_id))
        await db.execute(delete(InventoryBatch).where(InventoryBatch.product_id == product_id))
        await db.execute(delete(StockAdjustment).where(StockAdjustment.product_id == product_id))

        await db.delete(product)
        await db.commit()
        return True

    async def get_product(self, db: AsyncSession, product_id: str) -> Product:
        product = await product_repository.get_by_id(db, id=product_id)
        if not product:
            raise NotFoundException(f"Product with ID '{product_id}' not found.")
        return product

    async def get_products_paginated(
        self,
        db: AsyncSession,
        *,
        skip: int = 0,
        limit: int = 100,
        search: Optional[str] = None,
        category: Optional[str] = None,
        brand: Optional[str] = None,
        status: Optional[str] = None,
        product_type: Optional[str] = None,
    ) -> tuple[Sequence[Product], int]:
        return await product_repository.get_filtered(
            db, skip=skip, limit=limit, search=search, category=category, brand=brand, status=status, product_type=product_type
        )

    async def get_categories(self, db: AsyncSession) -> list[str]:
        return await product_repository.get_distinct_categories(db)


product_service = ProductService()

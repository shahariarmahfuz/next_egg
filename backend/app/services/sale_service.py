import json
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Sequence
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.text_utils import strip_bengali_diacritics_for_fuzzy
from app.exceptions.custom import BadRequestException, ConflictException, NotFoundException
from app.models.activity_log import ActivityLog
from app.models.customer import Customer
from app.models.product import Product
from app.models.sale import Sale, SaleItem
from app.models.inventory_batch import InventoryBatch
from app.repositories.customer_repository import customer_repository
from app.repositories.product_repository import product_repository
from app.repositories.sale_repository import sale_repository
from app.schemas.sale import SaleCreate, SaleItemCreate, SaleUpdate
from app.services.inventory_helper import (
    get_last_purchase_cost,
    record_uncovered_sale_item,
    remove_uncovered_sale_logs,
)


DEFAULT_CASH_SALE_ALIASES = (
    "নগদ বিক্রি",
    "নগদ বিক্রয়",
    "নগদ বিক্রয়",
    "cash sale",
    "nagad bikri",
    "walk-in cash",
    "walk in cash",
)


class SaleService:
    async def _ensure_product_batches(self, db: AsyncSession, product: Product) -> None:
        """
        Ensures that an active product with stock has an opening InventoryBatch if none exists.
        This guarantees backward compatibility for products created with opening stock
        prior to batch-tracking or initialized directly without calling product_service.create_product.
        """
        if product.product_type == "FARM":
            return
        q = select(func.count(InventoryBatch.id)).where(InventoryBatch.product_id == product.id)
        res = await db.execute(q)
        batch_count = res.scalar() or 0
        if batch_count == 0 and product.opening_stock > 0:
            initial_qty = float(product.opening_stock)
            if initial_qty <= 0.0:
                return
            rem_qty = max(0.0, min(initial_qty, float(product.current_stock)))
            unit_cost = (
                float(product.opening_stock_unit_cost)
                if product.opening_stock_unit_cost and product.opening_stock_unit_cost > 0
                else 0.0
            )
            batch = InventoryBatch(
                product_id=product.id,
                purchase_id=None,
                quantity=initial_qty,
                remaining_quantity=round(rem_qty, 4),
                unit_cost=unit_cost,
                purchase_date=product.created_at or datetime.now(timezone.utc),
            )
            db.add(batch)
            await db.flush()

    async def create_sale(
        self, db: AsyncSession, user_id: str, sale_in: SaleCreate, *, commit: bool = True
    ) -> Sale:

        """
        Creates a new Sale invoice inside a single atomic database transaction.
        Automatically decreases product stock and increases customer due balance.
        Enforces non-negative stock constraint.
        """
        # 1. Validate Customer
        customer = await customer_repository.get_by_id(db, id=sale_in.customer_id)
        if not customer:
            raise NotFoundException(f"Customer with ID '{sale_in.customer_id}' not found.")
        if customer.status != "active":
            raise BadRequestException(f"Customer '{customer.name}' is currently inactive.")

        # 2. Invoice Number handling
        if sale_in.invoice_no and sale_in.invoice_no.strip():
            existing_invoice = await sale_repository.get_by_invoice_no(db, sale_in.invoice_no.strip())
            if existing_invoice:
                raise ConflictException(f"Invoice number '{sale_in.invoice_no}' already exists.")
            inv_no = sale_in.invoice_no.strip()
        else:
            inv_no = await sale_repository.generate_invoice_no(db)

        # 3. Process Line Items and Validate Stock
        prepared_items = []
        subtotal_dec = Decimal("0.0")

        for item_in in sale_in.items:
            product = await product_repository.get_by_id(db, id=item_in.product_id)
            if not product:
                raise NotFoundException(f"Product with ID '{item_in.product_id}' not found.")
            if product.product_type == "FARM":
                raise BadRequestException(f"Farm products cannot be sold via regular sales (Product: {product.name}).")
            if product.status != "active":
                raise BadRequestException(f"Product '{product.name}' is inactive and cannot be sold.")

            qty_dec = Decimal(str(item_in.quantity))
            discount_dec = Decimal(str(item_in.discount or 0.0))
            mode = item_in.pricing_mode or "unit_price"

            if mode == "total_price" and item_in.total_price is not None:
                # Mode B: User entered Total Price is AUTHORITATIVE.
                item_total_dec = Decimal(str(item_in.total_price))
                if item_total_dec < Decimal("0.0"):
                    item_total_dec = Decimal("0.0")
                if item_in.unit_price > 0:
                    unit_price = item_in.unit_price
                else:
                    unit_price = float(((item_total_dec + discount_dec) / qty_dec).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)) if qty_dec > 0 else 0.0
            else:
                # Mode A: User entered Unit Price is AUTHORITATIVE.
                mode = "unit_price"
                unit_price_dec = Decimal(str(item_in.unit_price))
                item_total_dec = (qty_dec * unit_price_dec) - discount_dec
                if item_total_dec < Decimal("0.0"):
                    item_total_dec = Decimal("0.0")
                unit_price = item_in.unit_price

            item_total = float(item_total_dec)
            subtotal_dec += item_total_dec

            prepared_items.append({
                "product_id": product.id,
                "quantity": item_in.quantity,
                "unit_price": unit_price,
                "discount": item_in.discount,
                "total_price": item_total,
                "pricing_mode": mode,
                "product_model": product,
            })

        # 4. Financial Calculations
        discount_amount_dec = Decimal(str(sale_in.discount_amount or 0.0))
        tax_amount_dec = Decimal(str(sale_in.tax_amount or 0.0))
        paid_amount_dec = Decimal(str(sale_in.paid_amount or 0.0))

        grand_total_dec = subtotal_dec - discount_amount_dec + tax_amount_dec
        if grand_total_dec < Decimal("0.0"):
            grand_total_dec = Decimal("0.0")

        due_amount_dec = grand_total_dec - paid_amount_dec
        if due_amount_dec <= Decimal("0.0"):
            due_amount_dec = Decimal("0.0")
            payment_status = "paid"
        elif paid_amount_dec > Decimal("0.0"):
            payment_status = "partial"
        else:
            payment_status = "unpaid"

        subtotal = float(subtotal_dec)
        grand_total = float(grand_total_dec)
        due_amount = float(due_amount_dec)

        sale_date = sale_in.sale_date or datetime.now(timezone.utc)

        # 5. Atomic Transaction: Create Sale Header
        sale = Sale(
            invoice_no=inv_no,
            customer_id=customer.id,
            user_id=user_id,
            sale_date=sale_date,
            subtotal=subtotal,
            discount_amount=float(discount_amount_dec),
            tax_amount=float(tax_amount_dec),
            grand_total=grand_total,
            paid_amount=float(paid_amount_dec),
            due_amount=due_amount,
            payment_status=payment_status,
            notes=(sale_in.notes or sale_in.note).strip() if (sale_in.notes or sale_in.note) and (sale_in.notes or sale_in.note).strip() else None,
        )
        db.add(sale)
        await db.flush()

        # 6. Create Line Items and Decrease Product Stock
        for item_data in prepared_items:
            product = item_data["product_model"]
            await self._ensure_product_batches(db, product)

            # FIFO COGS Calculation
            batch_query = select(InventoryBatch).where(
                InventoryBatch.product_id == item_data["product_id"],
                InventoryBatch.remaining_quantity > 0
            ).order_by(InventoryBatch.purchase_date.asc(), InventoryBatch.created_at.asc())
            
            batch_result = await db.execute(batch_query)
            available_batches = batch_result.scalars().all()

            qty_to_deduct = item_data["quantity"]
            total_cogs = 0.0

            for b in available_batches:
                if qty_to_deduct <= 0:
                    break
                deduct = min(b.remaining_quantity, qty_to_deduct)
                b.remaining_quantity = max(0.0, round(b.remaining_quantity - deduct, 4))
                total_cogs += deduct * b.unit_cost
                qty_to_deduct = max(0.0, round(qty_to_deduct - deduct, 4))
                db.add(b)

            uncovered_qty = 0.0
            fallback_cost = 0.0
            if qty_to_deduct > 0:
                uncovered_qty = qty_to_deduct
                fallback_cost = await get_last_purchase_cost(db, product)
                total_cogs += uncovered_qty * fallback_cost

            sale_item = SaleItem(
                sale_id=sale.id,
                product_id=item_data["product_id"],
                quantity=item_data["quantity"],
                unit_price=item_data["unit_price"],
                discount=item_data["discount"],
                total_price=item_data["total_price"],
                pricing_mode=item_data["pricing_mode"],
                cogs=round(total_cogs, 4),
            )
            db.add(sale_item)
            await db.flush()

            if uncovered_qty > 0:
                await record_uncovered_sale_item(
                    db=db,
                    user_id=user_id,
                    sale_id=sale.id,
                    sale_item_id=sale_item.id,
                    product_id=product.id,
                    uncovered_quantity=uncovered_qty,
                    provisional_unit_cost=fallback_cost,
                )

            # DECREASE PRODUCT STOCK (Allows negative stock)
            product = item_data["product_model"]
            product.current_stock -= item_data["quantity"]
            db.add(product)

        # 7. Update Customer Current Balance
        customer.current_balance += due_amount
        db.add(customer)

        if commit:
            await db.commit()
        else:
            await db.flush()
        return await self.get_sale(db, sale.id)

    async def update_sale(self, db: AsyncSession, sale_id: str, sale_in: SaleUpdate) -> Sale:
        """
        Updates an existing Sale invoice inside a single atomic transaction.
        Recalculates stock differences and updates customer balance.
        """
        sale = await sale_repository.get_by_id(db, id=sale_id)
        if not sale:
            raise NotFoundException(f"Sale invoice with ID '{sale_id}' not found.")

        old_due = sale.due_amount
        old_customer_id = sale.customer_id

        # Update customer if changed
        if sale_in.customer_id and sale_in.customer_id != sale.customer_id:
            new_customer = await customer_repository.get_by_id(db, id=sale_in.customer_id)
            if not new_customer:
                raise NotFoundException(f"Customer with ID '{sale_in.customer_id}' not found.")
            sale.customer_id = new_customer.id

        if sale_in.sale_date:
            sale.sale_date = sale_in.sale_date
        if "notes" in sale_in.model_fields_set or "note" in sale_in.model_fields_set:
            raw_note = sale_in.notes if "notes" in sale_in.model_fields_set else sale_in.note
            sale.notes = raw_note.strip() if raw_note and raw_note.strip() else None

        # Process Line Items Update if provided
        if sale_in.items is not None:
            # 1. Restore product stock and inventory batches from previous line items
            for old_item in sale.items:
                product = await product_repository.get_by_id(db, id=old_item.product_id)
                if product:
                    product.current_stock += old_item.quantity
                    db.add(product)
                
                # Determine how much was actually covered by inventory batches vs uncovered
                q_log = select(ActivityLog).where(
                    ActivityLog.entity_type == "SaleItem",
                    ActivityLog.entity_id == old_item.id,
                    ActivityLog.action.in_(["UNCOVERED_SALE_ITEM", "RECONCILED_SALE_ITEM"])
                )
                res_log = await db.execute(q_log)
                log_entry = res_log.scalar_one_or_none()
                net_uncovered = 0.0
                if log_entry:
                    try:
                        data = json.loads(log_entry.payload or "{}")
                        unc = float(data.get("uncovered_quantity", 0.0))
                        rec = float(data.get("reconciled_quantity", 0.0))
                        net_uncovered = max(0.0, unc - rec)
                    except Exception:
                        pass

                qty_to_restore = max(0.0, round(old_item.quantity - net_uncovered, 4))

                # Restore InventoryBatches (reverse FIFO)
                if qty_to_restore > 0:
                    restore_query = select(InventoryBatch).where(
                        InventoryBatch.product_id == old_item.product_id,
                        InventoryBatch.remaining_quantity < InventoryBatch.quantity
                    ).order_by(InventoryBatch.purchase_date.desc(), InventoryBatch.created_at.desc())
                    
                    restore_result = await db.execute(restore_query)
                    for b in restore_result.scalars().all():
                        if qty_to_restore <= 0:
                            break
                        can_restore = max(0.0, round(b.quantity - b.remaining_quantity, 4))
                        if can_restore <= 0:
                            continue
                        restore_amt = min(can_restore, qty_to_restore)
                        b.remaining_quantity = min(b.quantity, max(0.0, round(b.remaining_quantity + restore_amt, 4)))
                        qty_to_restore = max(0.0, round(qty_to_restore - restore_amt, 4))
                        db.add(b)

            await remove_uncovered_sale_logs(db, [old_item.id for old_item in sale.items])
            # Explicit flush so PostgreSQL session state is synchronized before Step 2 queries
            await db.flush()

            # 2. Process new items and calculate COGS
            subtotal_dec = Decimal("0.0")
            new_items_with_uncovered = []
            for item_in in sale_in.items:
                product = await product_repository.get_by_id(db, id=item_in.product_id)
                if not product:
                    raise NotFoundException(f"Product with ID '{item_in.product_id}' not found.")
                if product.product_type == "FARM":
                    raise BadRequestException(f"Farm products cannot be sold via regular sales (Product: {product.name}).")

                qty_dec = Decimal(str(item_in.quantity))
                discount_dec = Decimal(str(item_in.discount or 0.0))
                mode = item_in.pricing_mode or "unit_price"

                if mode == "total_price" and item_in.total_price is not None:
                    # Mode B: User entered Total Price is AUTHORITATIVE.
                    item_total_dec = Decimal(str(item_in.total_price))
                    if item_total_dec < Decimal("0.0"):
                        item_total_dec = Decimal("0.0")
                    if item_in.unit_price > 0:
                        unit_price = item_in.unit_price
                    else:
                        unit_price = float(((item_total_dec + discount_dec) / qty_dec).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)) if qty_dec > 0 else 0.0
                else:
                    # Mode A: User entered Unit Price is AUTHORITATIVE.
                    mode = "unit_price"
                    unit_price_dec = Decimal(str(item_in.unit_price))
                    item_total_dec = (qty_dec * unit_price_dec) - discount_dec
                    if item_total_dec < Decimal("0.0"):
                        item_total_dec = Decimal("0.0")
                    unit_price = item_in.unit_price

                item_total = float(item_total_dec)
                subtotal_dec += item_total_dec

                await self._ensure_product_batches(db, product)

                # FIFO COGS Calculation
                batch_query = select(InventoryBatch).where(
                    InventoryBatch.product_id == product.id,
                    InventoryBatch.remaining_quantity > 0
                ).order_by(InventoryBatch.purchase_date.asc(), InventoryBatch.created_at.asc())
                
                batch_result = await db.execute(batch_query)
                available_batches = batch_result.scalars().all()

                qty_to_deduct = item_in.quantity
                total_cogs = 0.0

                for b in available_batches:
                    if qty_to_deduct <= 0:
                        break
                    deduct = min(b.remaining_quantity, qty_to_deduct)
                    b.remaining_quantity = max(0.0, round(b.remaining_quantity - deduct, 4))
                    total_cogs += deduct * b.unit_cost
                    qty_to_deduct = max(0.0, round(qty_to_deduct - deduct, 4))
                    db.add(b)

                uncovered_qty = 0.0
                fallback_cost = 0.0
                if qty_to_deduct > 0:
                    uncovered_qty = qty_to_deduct
                    fallback_cost = await get_last_purchase_cost(db, product)
                    total_cogs += uncovered_qty * fallback_cost

                sale_item = SaleItem(
                    sale_id=sale.id,
                    product_id=product.id,
                    quantity=item_in.quantity,
                    unit_price=unit_price,
                    discount=item_in.discount,
                    total_price=item_total,
                    pricing_mode=mode,
                    cogs=round(total_cogs, 4),
                )
                new_items_with_uncovered.append((sale_item, uncovered_qty, fallback_cost, product.id))

                # Deduct new stock (Allows negative stock)
                product.current_stock -= item_in.quantity
                db.add(product)

            # Clear old items and flush delete first to ensure strict ordering
            sale.items.clear()
            await db.flush()
            for s_item, unc_qty, fb_cost, prod_id in new_items_with_uncovered:
                s_item.sale_id = sale.id
                sale.items.append(s_item)
            sale.subtotal = float(subtotal_dec)
            await db.flush()

            for s_item, unc_qty, fb_cost, prod_id in new_items_with_uncovered:
                if unc_qty > 0:
                    await record_uncovered_sale_item(
                        db=db,
                        user_id=sale.user_id,
                        sale_id=sale.id,
                        sale_item_id=s_item.id,
                        product_id=prod_id,
                        uncovered_quantity=unc_qty,
                        provisional_unit_cost=fb_cost,
                    )

        # Financial Calculations Update
        discount_amount_dec = Decimal(str(sale_in.discount_amount if sale_in.discount_amount is not None else sale.discount_amount))
        tax_amount_dec = Decimal(str(sale_in.tax_amount if sale_in.tax_amount is not None else sale.tax_amount))
        paid_amount_dec = Decimal(str(sale_in.paid_amount if sale_in.paid_amount is not None else sale.paid_amount))
        subtotal_dec = Decimal(str(sale.subtotal))

        sale.discount_amount = float(discount_amount_dec)
        sale.tax_amount = float(tax_amount_dec)
        sale.paid_amount = float(paid_amount_dec)

        grand_total_dec = subtotal_dec - discount_amount_dec + tax_amount_dec
        if grand_total_dec < Decimal("0.0"):
            grand_total_dec = Decimal("0.0")
        sale.grand_total = float(grand_total_dec)

        due_amount_dec = grand_total_dec - paid_amount_dec
        if due_amount_dec <= Decimal("0.0"):
            sale.due_amount = 0.0
            sale.payment_status = "paid"
        elif paid_amount_dec > Decimal("0.0"):
            sale.due_amount = float(due_amount_dec)
            sale.payment_status = "partial"
        else:
            sale.due_amount = float(due_amount_dec)
            sale.payment_status = "unpaid"

        new_due = sale.due_amount
        db.add(sale)

        # Update Customer Balance Differences
        if old_customer_id == sale.customer_id:
            customer = await customer_repository.get_by_id(db, id=sale.customer_id)
            if customer:
                customer.current_balance -= old_due
                customer.current_balance += new_due
                db.add(customer)
        else:
            # Reverse due on old customer
            old_customer = await customer_repository.get_by_id(db, id=old_customer_id)
            if old_customer:
                old_customer.current_balance -= old_due
                db.add(old_customer)
            # Add due to new customer
            new_customer = await customer_repository.get_by_id(db, id=sale.customer_id)
            if new_customer:
                new_customer.current_balance += new_due
                db.add(new_customer)

        await db.commit()
        return await self.get_sale(db, sale.id)

    async def delete_sale(self, db: AsyncSession, sale_id: str) -> bool:
        """
        Deletes a Sale invoice inside an atomic transaction.
        Restores product current_stock and reduces customer due balance.
        """
        sale = await sale_repository.get_by_id(db, id=sale_id)
        if not sale:
            raise NotFoundException(f"Sale invoice with ID '{sale_id}' not found.")

        # 1. Restore Product Current Stock and Inventory Batches
        for item in sale.items:
            product = await product_repository.get_by_id(db, id=item.product_id)
            if product:
                product.current_stock += item.quantity
                db.add(product)
                
            q_log = select(ActivityLog).where(
                ActivityLog.entity_type == "SaleItem",
                ActivityLog.entity_id == item.id,
                ActivityLog.action.in_(["UNCOVERED_SALE_ITEM", "RECONCILED_SALE_ITEM"])
            )
            res_log = await db.execute(q_log)
            log_entry = res_log.scalar_one_or_none()
            net_uncovered = 0.0
            if log_entry:
                try:
                    data = json.loads(log_entry.payload or "{}")
                    unc = float(data.get("uncovered_quantity", 0.0))
                    rec = float(data.get("reconciled_quantity", 0.0))
                    net_uncovered = max(0.0, unc - rec)
                except Exception:
                    pass

            qty_to_restore = max(0.0, round(item.quantity - net_uncovered, 4))
            if qty_to_restore > 0:
                restore_query = select(InventoryBatch).where(
                    InventoryBatch.product_id == item.product_id,
                    InventoryBatch.remaining_quantity < InventoryBatch.quantity
                ).order_by(InventoryBatch.purchase_date.desc(), InventoryBatch.created_at.desc())
                
                restore_result = await db.execute(restore_query)
                for b in restore_result.scalars().all():
                    if qty_to_restore <= 0:
                        break
                    can_restore = max(0.0, round(b.quantity - b.remaining_quantity, 4))
                    if can_restore <= 0:
                        continue
                    restore_amt = min(can_restore, qty_to_restore)
                    b.remaining_quantity = min(b.quantity, max(0.0, round(b.remaining_quantity + restore_amt, 4)))
                    qty_to_restore = max(0.0, round(qty_to_restore - restore_amt, 4))
                    db.add(b)

        await remove_uncovered_sale_logs(db, [item.id for item in sale.items])

        # 2. Adjust Customer Due Balance (Reverse the sale due)
        customer = await customer_repository.get_by_id(db, id=sale.customer_id)
        if customer:
            customer.current_balance -= sale.due_amount
            db.add(customer)

        # 3. Delete Sale Record
        await db.delete(sale)
        await db.commit()
        return True

    async def hard_delete_sale(self, db: AsyncSession, sale_id: str) -> bool:
        """
        Permanently hard deletes a Sale invoice and all linked returns/collections:
        1. SaleReturnItems & SaleReturns for this sale
        2. CustomerCollections linked to this sale
        3. Restores stock quantities for line items
        4. Adjusts Customer balance
        5. Deletes SaleItems & Sale record
        """
        from app.models.customer_collection import CustomerCollection
        from app.models.sale_return import SaleReturn, SaleReturnItem

        sale = await sale_repository.get_by_id(db, id=sale_id)
        if not sale:
            raise NotFoundException(f"Sale invoice with ID '{sale_id}' not found.")

        # 1. Delete linked SaleReturns and items
        returns_q = select(SaleReturn.id).where(SaleReturn.sale_id == sale_id)
        returns_res = await db.execute(returns_q)
        return_ids = returns_res.scalars().all()
        if return_ids:
            await db.execute(delete(SaleReturnItem).where(SaleReturnItem.sale_return_id.in_(return_ids)))
            await db.execute(delete(SaleReturn).where(SaleReturn.id.in_(return_ids)))

        # 2. Delete linked CustomerCollections
        await db.execute(delete(CustomerCollection).where(CustomerCollection.sale_id == sale_id))

        # 3. Restore Product Current Stock and Inventory Batches
        for item in sale.items:
            product = await product_repository.get_by_id(db, id=item.product_id)
            if product:
                product.current_stock += item.quantity
                db.add(product)
                
            q_log = select(ActivityLog).where(
                ActivityLog.entity_type == "SaleItem",
                ActivityLog.entity_id == item.id,
                ActivityLog.action.in_(["UNCOVERED_SALE_ITEM", "RECONCILED_SALE_ITEM"])
            )
            res_log = await db.execute(q_log)
            log_entry = res_log.scalar_one_or_none()
            net_uncovered = 0.0
            if log_entry:
                try:
                    data = json.loads(log_entry.payload or "{}")
                    unc = float(data.get("uncovered_quantity", 0.0))
                    rec = float(data.get("reconciled_quantity", 0.0))
                    net_uncovered = max(0.0, unc - rec)
                except Exception:
                    pass

            qty_to_restore = max(0.0, round(item.quantity - net_uncovered, 4))
            if qty_to_restore > 0:
                restore_query = select(InventoryBatch).where(
                    InventoryBatch.product_id == item.product_id,
                    InventoryBatch.remaining_quantity < InventoryBatch.quantity
                ).order_by(InventoryBatch.purchase_date.desc(), InventoryBatch.created_at.desc())
                
                restore_result = await db.execute(restore_query)
                for b in restore_result.scalars().all():
                    if qty_to_restore <= 0:
                        break
                    can_restore = max(0.0, round(b.quantity - b.remaining_quantity, 4))
                    if can_restore <= 0:
                        continue
                    restore_amt = min(can_restore, qty_to_restore)
                    b.remaining_quantity = min(b.quantity, max(0.0, round(b.remaining_quantity + restore_amt, 4)))
                    qty_to_restore = max(0.0, round(qty_to_restore - restore_amt, 4))
                    db.add(b)

        await remove_uncovered_sale_logs(db, [item.id for item in sale.items])

        # 4. Adjust Customer Due Balance (Reverse the sale due)
        customer = await customer_repository.get_by_id(db, id=sale.customer_id)
        if customer:
            customer.current_balance -= sale.due_amount
            db.add(customer)

        # 5. Delete Sale Record
        await db.delete(sale)
        await db.commit()
        return True

    async def get_sale(self, db: AsyncSession, sale_id: str) -> Sale:
        sale = await sale_repository.get_by_id(db, id=sale_id)
        if not sale:
            raise NotFoundException(f"Sale invoice with ID '{sale_id}' not found.")
        return sale

    async def get_sales_paginated(
        self,
        db: AsyncSession,
        *,
        skip: int = 0,
        limit: int = 100,
        search: Optional[str] = None,
        customer_id: Optional[str] = None,
        payment_status: Optional[str] = None,
        product_id: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        sort_by: Optional[str] = "newest",
    ) -> tuple[Sequence[Sale], int]:
        return await sale_repository.get_filtered(
            db,
            skip=skip,
            limit=limit,
            search=search,
            customer_id=customer_id,
            payment_status=payment_status,
            product_id=product_id,
            start_date=start_date,
            end_date=end_date,
            sort_by=sort_by,
        )

    async def get_sale_reports(
        self,
        db: AsyncSession,
        *,
        search: Optional[str] = None,
        customer_id: Optional[str] = None,
        payment_status: Optional[str] = None,
        product_id: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
    ) -> dict:
        return await sale_repository.get_report_summary(
            db,
            search=search,
            customer_id=customer_id,
            payment_status=payment_status,
            product_id=product_id,
            start_date=start_date,
            end_date=end_date,
        )


    async def find_default_cash_sale_customer_matches(
        self, db: AsyncSession
    ) -> tuple[str, List[Customer], List[Customer]]:
        """
        Return `(match_kind, matched_customers, all_active_customers)` for standard
        cash-sale customer names ('নগদ বিক্রি', etc.).
        """
        all_active = list(
            (await db.execute(select(Customer).where(Customer.status == "active"))).scalars().all()
        )
        alias_fuzzy = [strip_bengali_diacritics_for_fuzzy(a) for a in DEFAULT_CASH_SALE_ALIASES]

        for target_f in alias_fuzzy:
            exact = [c for c in all_active if strip_bengali_diacritics_for_fuzzy(c.name) == target_f]
            if exact:
                return "exact", exact, all_active

        for target_f in alias_fuzzy:
            partial = [c for c in all_active if target_f in strip_bengali_diacritics_for_fuzzy(c.name)]
            if partial:
                return "partial", partial, all_active

        return "none", [], all_active

    async def resolve_cash_sale_customer_by_id_or_default(
        self, db: AsyncSession, customer_id: Optional[str] = None
    ) -> Customer:
        """Resolve explicit active customer by ID or auto-resolve the default cash-sale customer."""
        if customer_id and customer_id.strip():
            customer = await customer_repository.get_by_id(db, id=customer_id.strip())
            if not customer:
                raise NotFoundException(f"Customer with ID '{customer_id}' not found.")
            if customer.status != "active":
                raise BadRequestException(f"Customer '{customer.name}' is currently inactive.")
            return customer

        _, matches, _ = await self.find_default_cash_sale_customer_matches(db)
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ConflictException(
                "Multiple active cash-sale customers matched. Please select the exact customer."
            )
        raise NotFoundException(
            "Dedicated cash sale customer ('নগদ বিক্রি') was not found. Please select a customer manually."
        )

    async def get_customer_day_sales_summary(
        self,
        db: AsyncSession,
        *,
        customer_id: str,
        day_start_utc: datetime,
        day_end_utc: datetime,
    ) -> tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]]]:
        """Aggregate already-entered sales for `customer_id` within `[day_start_utc, day_end_utc]` by product."""
        existing_by_pid: Dict[str, Dict[str, Any]] = {}
        existing_sales = (
            await db.execute(
                select(Sale)
                .options(selectinload(Sale.items).selectinload(SaleItem.product))
                .where(
                    Sale.customer_id == customer_id,
                    Sale.sale_date >= day_start_utc,
                    Sale.sale_date <= day_end_utc,
                )
            )
        ).scalars().all()

        for s in existing_sales:
            for si in s.items:
                p_name = si.product.name if si.product else si.product_id
                if si.product_id not in existing_by_pid:
                    existing_by_pid[si.product_id] = {
                        "product_id": si.product_id,
                        "product_name": p_name,
                        "qty": Decimal("0"),
                        "amt": Decimal("0.00"),
                    }
                existing_by_pid[si.product_id]["qty"] += Decimal(str(si.quantity or 0.0))
                existing_by_pid[si.product_id]["amt"] += Decimal(str(si.total_price or 0.0))

        existing_summary = [
            {
                "product_id": v["product_id"],
                "product_name": v["product_name"],
                "quantity": float(v["qty"]),
                "total_price": float(v["amt"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
            }
            for v in existing_by_pid.values()
        ]
        return existing_by_pid, existing_summary

    def prepare_cash_sale_remainder_targets(
        self,
        *,
        customer: Customer,
        target_date_str: str,
        total_quantity: float,
        total_amount: Optional[float],
        known_items: Sequence[Dict[str, Any]],
        remainder_product: Product,
        remainder_unit_price: Optional[float],
    ) -> tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
        """
        Validate known items + day total and compute the target item breakdown for cash-sale remainder.
        Returns `(clarification_response_or_None, target_items)`.
        """
        if remainder_product.product_type == "FARM":
            raise BadRequestException(
                f"Farm products cannot be sold via regular sales (Product: {remainder_product.name})."
            )
        if remainder_product.status != "active":
            raise BadRequestException(
                f"Product '{remainder_product.name}' is inactive and cannot be sold."
            )

        known_by_pid: Dict[str, Dict[str, Any]] = {}
        known_qty_sum = Decimal("0")
        known_amt_sum = Decimal("0.00")

        for ki in known_items:
            prod: Product = ki["product"]
            if prod.product_type == "FARM":
                raise BadRequestException(
                    f"Farm products cannot be sold via regular sales (Product: {prod.name})."
                )
            if prod.status != "active":
                raise BadRequestException(
                    f"Product '{prod.name}' is inactive and cannot be sold."
                )
            if prod.id == remainder_product.id:
                raise BadRequestException(
                    f"Product '{prod.name}' cannot appear in both 'known_items' and 'remainder_product'."
                )

            q_dec = Decimal(str(ki["quantity"]))
            ki_total = ki.get("total_price")
            ki_unit = ki.get("unit_price")
            if ki_total is not None:
                amt_dec = Decimal(str(ki_total)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            elif ki_unit is not None:
                amt_dec = (q_dec * Decimal(str(ki_unit))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            else:
                raise BadRequestException(
                    f"Known item '{prod.name}' must provide either 'total_price' or 'unit_price'."
                )

            known_qty_sum += q_dec
            known_amt_sum += amt_dec
            if prod.id not in known_by_pid:
                known_by_pid[prod.id] = {
                    "product": prod,
                    "qty": Decimal("0"),
                    "amt": Decimal("0.00"),
                }
            known_by_pid[prod.id]["qty"] += q_dec
            known_by_pid[prod.id]["amt"] += amt_dec

        total_qty_dec = Decimal(str(total_quantity))
        rem_qty_dec = total_qty_dec - known_qty_sum
        if rem_qty_dec < Decimal("-1e-6"):
            raise BadRequestException(
                f"Known items quantity ({float(known_qty_sum):g}) exceeds total_quantity ({float(total_qty_dec):g})."
            )
        if rem_qty_dec < Decimal("0"):
            rem_qty_dec = Decimal("0")

        if total_amount is not None:
            total_amt_dec = Decimal(str(total_amount)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            rem_amt_dec = (total_amt_dec - known_amt_sum).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if rem_amt_dec < Decimal("-0.01"):
                raise BadRequestException(
                    f"Known items amount ({float(known_amt_sum):.2f}) exceeds total_amount ({float(total_amt_dec):.2f})."
                )
            if rem_amt_dec < Decimal("0.00"):
                rem_amt_dec = Decimal("0.00")
        elif remainder_unit_price is not None:
            rem_amt_dec = (rem_qty_dec * Decimal(str(remainder_unit_price))).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
        elif rem_qty_dec <= Decimal("1e-6"):
            rem_amt_dec = Decimal("0.00")
        else:
            return (
                {
                    "needs_clarification": True,
                    "missing": "total_amount_or_remainder_rate",
                    "date": target_date_str,
                    "customer_id": customer.id,
                    "customer_name": customer.name,
                    "computed_remainder_product": remainder_product.name,
                    "computed_remainder_quantity": float(rem_qty_dec),
                    "known_items_summary": [
                        {
                            "product_id": pid,
                            "product_name": info["product"].name,
                            "quantity": float(info["qty"]),
                            "total_price": float(info["amt"]),
                        }
                        for pid, info in known_by_pid.items()
                    ],
                    "message": (
                        f"{remainder_product.name} বাকি আছে {float(rem_qty_dec):g} পিস, কিন্তু এর মোট টাকা বা প্রতি পিস দর উল্লেখ করা হয়নি। "
                        "অনুগ্রহ করে মোট বিক্রির টাকা অথবা বাকি ডিমের দর জানান।"
                    ),
                },
                [],
            )

        if rem_qty_dec <= Decimal("1e-6") and rem_amt_dec > Decimal("0.01"):
            raise BadRequestException(
                f"Remaining quantity for '{remainder_product.name}' is 0, but remaining amount is {float(rem_amt_dec):.2f}."
            )

        target_items: List[Dict[str, Any]] = []
        for pid, info in known_by_pid.items():
            target_items.append({
                "product_id": pid,
                "product_name": info["product"].name,
                "unit": info["product"].unit,
                "target_qty": info["qty"],
                "target_amt": info["amt"].quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            })
        if rem_qty_dec > Decimal("1e-6"):
            target_items.append({
                "product_id": remainder_product.id,
                "product_name": remainder_product.name,
                "unit": remainder_product.unit,
                "target_qty": rem_qty_dec,
                "target_amt": rem_amt_dec.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            })

        return None, target_items

    async def execute_cash_sale_remainder(
        self,
        db: AsyncSession,
        *,
        user_id: str,
        customer: Customer,
        target_date_str: str,
        tx_dt: datetime,
        day_start_utc: datetime,
        day_end_utc: datetime,
        target_items: List[Dict[str, Any]],
        subtract_existing_today: bool = True,
        dry_run: bool = False,
        invoice_no: Optional[str] = None,
        notes: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Subtract optional earlier same-day cash sales and preview (`dry_run`) or save remaining delta."""
        existing_by_pid, existing_summary = await self.get_customer_day_sales_summary(
            db,
            customer_id=customer.id,
            day_start_utc=day_start_utc,
            day_end_utc=day_end_utc,
        )

        delta_items: List[Dict[str, Any]] = []
        for ti in target_items:
            pid = ti["product_id"]
            prev_qty = existing_by_pid.get(pid, {}).get("qty", Decimal("0"))
            prev_amt = existing_by_pid.get(pid, {}).get("amt", Decimal("0.00")).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )

            if subtract_existing_today:
                new_qty = ti["target_qty"] - prev_qty
                new_amt = (ti["target_amt"] - prev_amt).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            else:
                new_qty = ti["target_qty"]
                new_amt = ti["target_amt"]

            if new_qty < Decimal("-1e-6") or new_amt < Decimal("-0.01"):
                raise BadRequestException(
                    f"Existing today's cash sale for '{ti['product_name']}' ({float(prev_qty):g} pcs, {float(prev_amt):.2f}) "
                    f"is already higher than requested day total ({float(ti['target_qty']):g} pcs, {float(ti['target_amt']):.2f}).",
                    details={
                        "product_name": ti["product_name"],
                        "already_entered_qty": float(prev_qty),
                        "already_entered_amount": float(prev_amt),
                        "requested_total_qty": float(ti["target_qty"]),
                        "requested_total_amount": float(ti["target_amt"]),
                    },
                )

            if new_qty > Decimal("1e-6"):
                safe_amt = max(Decimal("0.00"), new_amt)
                unit_rate = (safe_amt / new_qty).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
                delta_items.append({
                    "product_id": pid,
                    "product_name": ti["product_name"],
                    "unit": ti["unit"],
                    "quantity": float(new_qty),
                    "total_price": float(safe_amt),
                    "computed_unit_price": float(unit_rate),
                })

        target_summary = [
            {
                "product_id": ti["product_id"],
                "product_name": ti["product_name"],
                "quantity": float(ti["target_qty"]),
                "total_price": float(ti["target_amt"]),
            }
            for ti in target_items
        ]

        if not delta_items:
            return {
                "already_up_to_date": True,
                "date": target_date_str,
                "customer_id": customer.id,
                "customer_name": customer.name,
                "subtract_existing_today": subtract_existing_today,
                "target_day_totals": target_summary,
                "already_entered_today": existing_summary,
                "new_items_added": [],
                "message": "আজকের নগদ বিক্রি আগেই সম্পূর্ণ এন্ট্রি করা আছে, নতুন কোনো অবশিষ্ট পিস বাকি নেই।",
            }

        new_grand_total = sum(Decimal(str(it["total_price"])) for it in delta_items).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

        if dry_run:
            return {
                "dry_run": True,
                "ready_to_commit": True,
                "date": target_date_str,
                "customer_id": customer.id,
                "customer_name": customer.name,
                "subtract_existing_today": subtract_existing_today,
                "target_day_totals": target_summary,
                "already_entered_today": existing_summary,
                "new_items_to_add": delta_items,
                "new_sale_grand_total": float(new_grand_total),
            }

        sale_items = [
            SaleItemCreate(
                product_id=it["product_id"],
                quantity=it["quantity"],
                unit_price=0.0,
                discount=0.0,
                total_price=it["total_price"],
                pricing_mode="total_price",
            )
            for it in delta_items
        ]
        note_text = (notes or "").strip() or None
        if not note_text:
            note_text = (
                "দৈনিক নগদ বিক্রি (পূর্বের এন্ট্রি বাদ দিয়ে অবশিষ্ট অংশ)"
                if (subtract_existing_today and existing_summary)
                else "দৈনিক নগদ বিক্রি"
            )
        sale = await self.create_sale(
            db,
            user_id,
            SaleCreate(
                customer_id=customer.id,
                invoice_no=invoice_no,
                sale_date=tx_dt,
                discount_amount=0.0,
                tax_amount=0.0,
                paid_amount=float(new_grand_total),
                notes=note_text,
                items=sale_items,
            ),
        )
        return {
            "committed": True,
            "date": target_date_str,
            "customer_id": customer.id,
            "customer_name": customer.name,
            "subtract_existing_today": subtract_existing_today,
            "target_day_totals": target_summary,
            "already_entered_today": existing_summary,
            "new_items_added": delta_items,
            "sale": {
                "id": sale.id,
                "invoice_no": sale.invoice_no,
                "grand_total": sale.grand_total,
                "paid_amount": sale.paid_amount,
                "due_amount": sale.due_amount,
                "payment_status": sale.payment_status,
                "sale_date": sale.sale_date.isoformat(),
            },
        }


sale_service = SaleService()

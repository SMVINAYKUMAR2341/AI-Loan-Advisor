from fastapi import APIRouter
from fastapi import Depends
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.sql import func
from typing import List
from typing import Optional
from uuid import UUID
from app.core import auth
from app import database
from app import models
from app import schemas


router = APIRouter()


@router.post("/tickets", response_model=schemas.TicketResponse)
async def create_ticket(
    ticket: schemas.TicketCreate,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Customer: Create a new support ticket"""
    from uuid import uuid4
    ticket_ref = f"TKT-{uuid4().hex[:16].upper()}"

    # Create Ticket
    new_ticket = models.SupportTicket(
        user_id=current_user.id,
        ticket_id=ticket_ref,
        subject=ticket.subject,
        category=ticket.category,
        priority=ticket.priority,
        status="OPEN"
    )
    db.add(new_ticket)
    await db.flush() # Get ID

    # Create Initial Message
    initial_msg = models.TicketMessage(
        ticket_id=new_ticket.id,
        sender_id=current_user.id,
        sender_type="CUSTOMER",
        message=ticket.initial_message
    )
    db.add(initial_msg)
    await db.commit()
    await db.refresh(new_ticket)

    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(models.SupportTicket)
        .options(selectinload(models.SupportTicket.messages))
        .where(models.SupportTicket.id == new_ticket.id)
    )
    loaded_ticket = result.scalars().first()
    return loaded_ticket


@router.get("/tickets", response_model=List[schemas.TicketResponse])
async def get_my_tickets(
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Customer: List my tickets"""
    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(models.SupportTicket)
        .options(selectinload(models.SupportTicket.messages))
        .where(models.SupportTicket.user_id == current_user.id)
        .order_by(models.SupportTicket.created_at.desc())
    )
    return result.scalars().all()


@router.get("/tickets/{ticket_id}", response_model=schemas.TicketResponse)
async def get_ticket_details(
    ticket_id: str,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Customer: Get ticket details"""
    from sqlalchemy.orm import selectinload
    import uuid

    stmt = select(models.SupportTicket).options(selectinload(models.SupportTicket.messages))

    # If valid UUID
    try:
        uuid_obj = uuid.UUID(ticket_id)
        stmt = stmt.where(models.SupportTicket.id == uuid_obj)
    except ValueError:
        stmt = stmt.where(models.SupportTicket.ticket_id == ticket_id)

    result = await db.execute(stmt)
    ticket = result.scalars().first()

    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")

    # Security check
    if ticket.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not authorized")

    return ticket


@router.post("/tickets/{ticket_id}/messages", response_model=schemas.TicketMessageResponse)
async def reply_ticket(
    ticket_id: UUID,
    message: schemas.TicketMessageCreate,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Customer: Reply to ticket"""
    # Verify ownership
    result = await db.execute(select(models.SupportTicket).where(models.SupportTicket.id == ticket_id))
    ticket = result.scalars().first()

    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")
    if ticket.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not authorized")

    new_msg = models.TicketMessage(
        ticket_id=ticket.id,
        sender_id=current_user.id,
        sender_type="CUSTOMER",
        message=message.message
    )
    db.add(new_msg)

    # Update ticket updated_at and Status (if closed re-open?)
    ticket.updated_at = func.now()
    if ticket.status == "RESOLVED":
        ticket.status = "IN_PROGRESS" # Re-open

    await db.commit()
    await db.refresh(new_msg)
    return new_msg


@router.get("/admin/tickets", response_model=List[schemas.TicketResponse])
async def admin_get_tickets(
    status: Optional[str] = None,
    admin = Depends(auth.require_admin()),
    db: AsyncSession = Depends(database.get_db)
):
    """Admin: List all tickets"""
    from sqlalchemy.orm import selectinload
    query = select(models.SupportTicket).options(selectinload(models.SupportTicket.messages))

    if status and status != 'ALL':
        query = query.where(models.SupportTicket.status == status)

    query = query.order_by(models.SupportTicket.updated_at.desc())

    result = await db.execute(query)
    return result.scalars().all()


@router.get("/admin/tickets/{ticket_id}", response_model=schemas.TicketResponse)
async def admin_get_ticket_details(
    ticket_id: UUID,
    admin = Depends(auth.require_admin()),
    db: AsyncSession = Depends(database.get_db)
):
    """Admin: Get ticket details + User info"""
    from sqlalchemy.orm import selectinload

    result = await db.execute(
        select(models.SupportTicket)
        .options(
            selectinload(models.SupportTicket.messages),
            selectinload(models.SupportTicket.user)
        )
        .where(models.SupportTicket.id == ticket_id)
    )
    ticket = result.scalars().first()
    if not ticket:
         raise HTTPException(status_code=404, detail="Ticket not found")
    return ticket


@router.post("/admin/tickets/{ticket_id}/messages", response_model=schemas.TicketMessageResponse)
async def admin_reply_ticket(
    ticket_id: UUID,
    message: schemas.TicketMessageCreate,
    admin = Depends(auth.require_admin()),
    db: AsyncSession = Depends(database.get_db)
):
    """Admin: Reply to ticket"""
    result = await db.execute(select(models.SupportTicket).where(models.SupportTicket.id == ticket_id))
    ticket = result.scalars().first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")

    new_msg = models.TicketMessage(
        ticket_id=ticket.id,
        sender_id=admin.id,
        sender_type="ADMIN",
        message=message.message
    )
    db.add(new_msg)

    ticket.updated_at = func.now()
    ticket.status = "IN_PROGRESS" # Mark as active

    await db.commit()
    await db.refresh(new_msg)
    return new_msg


@router.put("/admin/tickets/{ticket_id}/status", response_model=schemas.TicketResponse)
async def admin_update_ticket_status(
    ticket_id: UUID,
    status_update: schemas.TicketStatusUpdate,
    admin = Depends(auth.require_admin()),
    db: AsyncSession = Depends(database.get_db)
):
    """Admin: Update status"""
    from sqlalchemy.orm import selectinload
    result = await db.execute(
        select(models.SupportTicket)
         .options(selectinload(models.SupportTicket.messages))
         .where(models.SupportTicket.id == ticket_id)
    )
    ticket = result.scalars().first()
    if not ticket:
         raise HTTPException(status_code=404, detail="Ticket not found")

    ticket.status = status_update.status
    ticket.updated_at = func.now()

    await db.commit()
    await db.refresh(ticket)
    return ticket


@router.post("/tickets/{ticket_id}/message", response_model=schemas.TicketMessageResponse)
async def add_ticket_message(
    ticket_id: UUID,
    message: schemas.TicketMessageCreate,
    current_user: models.User = Depends(auth.get_current_user),
    db: AsyncSession = Depends(database.get_db)
):
    """Add a message to an existing ticket"""
    # Verify ticket ownership
    query = select(models.SupportTicket).where(
        models.SupportTicket.id == ticket_id,
        models.SupportTicket.user_id == current_user.id
    )
    result = await db.execute(query)
    ticket = result.scalars().first()

    if not ticket:
        raise HTTPException(status_code=404, detail="Ticket not found")

    new_msg = models.TicketMessage(
        ticket_id=ticket_id,
        sender_id=current_user.id,
        sender_type="CUSTOMER",
        message=message.message
    )
    db.add(new_msg)

    ticket.updated_at = func.now()
    if ticket.status == "RESOLVED":
        ticket.status = "OPEN" # Re-open if customer replies

    await db.commit()
    await db.refresh(new_msg)

    return new_msg

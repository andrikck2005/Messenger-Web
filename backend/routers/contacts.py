from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import text
from sqlalchemy.orm import Session

import models
import schemas
import services
from auth import get_active_user
from database import get_db

router = APIRouter(prefix="/api", tags=["contacts"])


@router.get("/contacts", response_model=list[schemas.UserResponse])
def get_contacts(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    return services.list_contacts(db, current_user)


@router.post("/contacts", response_model=schemas.UserResponse, status_code=201)
def add_contact(
    payload: schemas.ContactCreate,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    return services.add_contact(db, current_user, payload.username)



@router.delete("/contacts/{user_id}", status_code=204)
def remove_contact(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="Нельзя удалить себя из контактов")
    contact = (
        db.query(models.Contact)
        .filter_by(user_id=current_user.id, contact_user_id=user_id)
        .first()
    )
    if contact is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден в контактах")
    db.delete(contact)
    db.commit()
    return Response(status_code=204)


# fmt: off
@router.get("/blocks")
def get_blocks(
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    rows = db.execute(
        text(
            "SELECT u.id AS user_id, u.username, u.nickname, u.avatar_url "
            "FROM user_blocks b JOIN users u ON u.id = b.blocked_id "
            "WHERE b.blocker_id = :blocker_id ORDER BY b.created_at DESC"
        ),
        {"blocker_id": current_user.id},
    ).mappings().all()
    return [dict(row) for row in rows]


@router.post("/blocks/{user_id}", status_code=204)
def block_user(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="Нельзя заблокировать себя")
    target = db.execute(
        text("SELECT id FROM users WHERE id = :user_id AND deleted_at IS NULL"),
        {"user_id": user_id},
    ).first()
    if target is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    exists = (
        db.query(models.UserBlock)
        .filter_by(blocker_id=current_user.id, blocked_id=user_id)
        .first()
    )
    if exists is None:
        db.add(models.UserBlock(blocker_id=current_user.id, blocked_id=user_id))
        db.commit()
    return Response(status_code=204)


@router.delete("/blocks/{user_id}", status_code=204)
def unblock_user(
    user_id: int,
    db: Session = Depends(get_db),
    current_user: models.User = Depends(get_active_user),
):
    (
        db.query(models.UserBlock)
        .filter_by(blocker_id=current_user.id, blocked_id=user_id)
        .delete(synchronize_session=False)
    )
    db.commit()
    return Response(status_code=204)
# fmt: on

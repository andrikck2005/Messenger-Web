from fastapi import APIRouter, Depends, HTTPException, Response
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


@router.get("/blocks")
def get_blocks(db: Session = Depends(get_db), current_user: models.User = Depends(get_active_user)):
    rows = (
        db.query(models.UserBlock, models.User)
        .join(models.User, models.User.id == models.UserBlock.blocked_id)
        .filter(models.UserBlock.blocker_id == current_user.id)
        .order_by(models.UserBlock.created_at.desc())
        .all()
    )
    return [{"user_id": u.id, "username": u.username, "nickname": u.nickname, "avatar_url": u.avatar_url} for _, u in rows]


@router.post("/blocks/{user_id}", status_code=204)
def block_user(user_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_active_user)):
    if user_id == current_user.id:
        raise HTTPException(status_code=400, detail="Нельзя заблокировать себя")
    target = (
        db.query(models.User)
        .filter(models.User.id == user_id, models.User.deleted_at.is_(None))
        .first()
    )
    if target is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    exists = db.query(models.UserBlock).filter_by(blocker_id=current_user.id, blocked_id=user_id).first()
    if exists is None:
        db.add(models.UserBlock(blocker_id=current_user.id, blocked_id=user_id))
        db.commit()
    return Response(status_code=204)


@router.delete("/blocks/{user_id}", status_code=204)
def unblock_user(user_id: int, db: Session = Depends(get_db), current_user: models.User = Depends(get_active_user)):
    db.query(models.UserBlock).filter_by(blocker_id=current_user.id, blocked_id=user_id).delete(synchronize_session=False)
    db.commit()
    return Response(status_code=204)

import os
from datetime import date, datetime
from typing import Optional

from fastapi import FastAPI, Depends, HTTPException, status
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine, String, Integer, Float, Date, DateTime, ForeignKey, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker, Session
import secrets

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./maintenance.db")

if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgres://", "postgresql+psycopg://", 1
    )
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgresql://", "postgresql+psycopg://", 1
    )
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

class Base(DeclarativeBase):
    pass

class Vehicle(Base):
    __tablename__ = "vehicles"
    id: Mapped[int] = mapped_column(primary_key=True)
    year: Mapped[int] = mapped_column(Integer)
    make: Mapped[str] = mapped_column(String(80))
    model: Mapped[str] = mapped_column(String(100))
    trim: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    drivetrain: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    powertrain: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    mileage: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    items: Mapped[list["MaintenanceItem"]] = relationship(back_populates="vehicle", cascade="all, delete-orphan")
    records: Mapped[list["ServiceRecord"]] = relationship(back_populates="vehicle", cascade="all, delete-orphan")

class MaintenanceItem(Base):
    __tablename__ = "maintenance_items"
    id: Mapped[int] = mapped_column(primary_key=True)
    vehicle_id: Mapped[int] = mapped_column(ForeignKey("vehicles.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(160))
    category: Mapped[str] = mapped_column(String(80), default="Other")
    last_mileage: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    interval_miles: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    last_date: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    interval_months: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    vehicle: Mapped[Vehicle] = relationship(back_populates="items")

class ServiceRecord(Base):
    __tablename__ = "service_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    vehicle_id: Mapped[int] = mapped_column(ForeignKey("vehicles.id", ondelete="CASCADE"))
    maintenance_item_id: Mapped[Optional[int]] = mapped_column(ForeignKey("maintenance_items.id", ondelete="SET NULL"), nullable=True)
    item_name: Mapped[str] = mapped_column(String(160))
    service_date: Mapped[date] = mapped_column(Date, default=date.today)
    mileage: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    cost: Mapped[float] = mapped_column(Float, default=0)
    performed_by: Mapped[str] = mapped_column(String(80), default="DIY")
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    vehicle: Mapped[Vehicle] = relationship(back_populates="records")

Base.metadata.create_all(bind=engine)
app = FastAPI(title="Car Maintenance Manager", version="1.0.0")
security = HTTPBasic()

def require_app_password(credentials: HTTPBasicCredentials = Depends(security)):
    expected = os.getenv("APP_PASSWORD")
    if not expected:
        raise HTTPException(status_code=503, detail="Set APP_PASSWORD in Railway Variables before using this app.")
    valid_user = secrets.compare_digest(credentials.username, os.getenv("APP_USERNAME", "owner"))
    valid_password = secrets.compare_digest(credentials.password, expected)
    if not (valid_user and valid_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Incorrect username or password",
                            headers={"WWW-Authenticate": "Basic"})
    return credentials.username

def db_session():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def vehicle_out(v):
    return {"id":v.id,"year":v.year,"make":v.make,"model":v.model,"trim":v.trim,
            "drivetrain":v.drivetrain,"powertrain":v.powertrain,"mileage":v.mileage}

def item_out(x):
    return {"id":x.id,"vehicle_id":x.vehicle_id,"name":x.name,"category":x.category,
            "last_mileage":x.last_mileage,"interval_miles":x.interval_miles,
            "last_date":x.last_date.isoformat() if x.last_date else None,
            "interval_months":x.interval_months,"notes":x.notes}

def record_out(r):
    return {"id":r.id,"vehicle_id":r.vehicle_id,"maintenance_item_id":r.maintenance_item_id,
            "item_name":r.item_name,"service_date":r.service_date.isoformat(),
            "mileage":r.mileage,"cost":r.cost,"performed_by":r.performed_by,"notes":r.notes}

@app.get("/health")
def health():
    return {"status":"ok"}

@app.get("/api/bootstrap")
def bootstrap(_:str=Depends(require_app_password), db:Session=Depends(db_session)):
    vehicles=db.query(Vehicle).order_by(Vehicle.id).all()
    items=db.query(MaintenanceItem).order_by(MaintenanceItem.id).all()
    records=db.query(ServiceRecord).order_by(ServiceRecord.service_date.desc(),ServiceRecord.id.desc()).all()
    return {"vehicles":[vehicle_out(v) for v in vehicles],
            "items":[item_out(x) for x in items],
            "records":[record_out(r) for r in records]}

@app.post("/api/vehicles")
def create_vehicle(data:dict, _:str=Depends(require_app_password), db:Session=Depends(db_session)):
    required=("year","make","model")
    if not all(data.get(k) for k in required): raise HTTPException(400,"Year, make and model are required.")
    v=Vehicle(year=int(data["year"]),make=str(data["make"])[:80],model=str(data["model"])[:100],
              trim=data.get("trim"),drivetrain=data.get("drivetrain"),powertrain=data.get("powertrain"),
              mileage=data.get("mileage"))
    db.add(v);db.commit();db.refresh(v);return vehicle_out(v)

@app.put("/api/vehicles/{vid}")
def update_vehicle(vid:int,data:dict, _:str=Depends(require_app_password), db:Session=Depends(db_session)):
    v=db.get(Vehicle,vid)
    if not v: raise HTTPException(404,"Vehicle not found")
    for k in ("year","make","model","trim","drivetrain","powertrain","mileage"):
        if k in data: setattr(v,k,data[k])
    db.commit();db.refresh(v);return vehicle_out(v)

@app.delete("/api/vehicles/{vid}")
def delete_vehicle(vid:int, _:str=Depends(require_app_password), db:Session=Depends(db_session)):
    v=db.get(Vehicle,vid)
    if not v: raise HTTPException(404,"Vehicle not found")
    db.delete(v);db.commit();return {"ok":True}

@app.post("/api/items")
def create_item(data:dict, _:str=Depends(require_app_password), db:Session=Depends(db_session)):
    if not db.get(Vehicle,data.get("vehicle_id")): raise HTTPException(404,"Vehicle not found")
    x=MaintenanceItem(**{k:data.get(k) for k in ("vehicle_id","name","category","last_mileage","interval_miles","last_date","interval_months","notes")})
    if x.last_date and isinstance(x.last_date,str): x.last_date=date.fromisoformat(x.last_date)
    db.add(x);db.commit();db.refresh(x);return item_out(x)

@app.put("/api/items/{iid}")
def update_item(iid:int,data:dict, _:str=Depends(require_app_password), db:Session=Depends(db_session)):
    x=db.get(MaintenanceItem,iid)
    if not x: raise HTTPException(404,"Maintenance item not found")
    for k in ("vehicle_id","name","category","last_mileage","interval_miles","last_date","interval_months","notes"):
        if k in data:
            val=data[k]
            if k=="last_date" and val: val=date.fromisoformat(val) if isinstance(val,str) else val
            setattr(x,k,val)
    db.commit();db.refresh(x);return item_out(x)

@app.delete("/api/items/{iid}")
def delete_item(iid:int, _:str=Depends(require_app_password), db:Session=Depends(db_session)):
    x=db.get(MaintenanceItem,iid)
    if not x: raise HTTPException(404,"Maintenance item not found")
    db.delete(x);db.commit();return {"ok":True}

@app.post("/api/records")
def create_record(data:dict, _:str=Depends(require_app_password), db:Session=Depends(db_session)):
    v=db.get(Vehicle,data.get("vehicle_id"))
    if not v: raise HTTPException(404,"Vehicle not found")
    item=db.get(MaintenanceItem,data.get("maintenance_item_id")) if data.get("maintenance_item_id") else None
    service_date=date.fromisoformat(data["service_date"]) if data.get("service_date") else date.today()
    name=(item.name if item else data.get("item_name","Service"))[:160]
    r=ServiceRecord(vehicle_id=v.id,maintenance_item_id=item.id if item else None,item_name=name,
                    service_date=service_date,mileage=data.get("mileage"),cost=float(data.get("cost") or 0),
                    performed_by=data.get("performed_by","DIY"),notes=data.get("notes"))
    db.add(r)
    if item:
        if r.mileage is not None: item.last_mileage=r.mileage
        item.last_date=service_date
    if r.mileage is not None and (v.mileage is None or r.mileage>v.mileage): v.mileage=r.mileage
    db.commit();db.refresh(r);return record_out(r)

@app.delete("/api/records/{rid}")
def delete_record(rid:int, _:str=Depends(require_app_password), db:Session=Depends(db_session)):
    r=db.get(ServiceRecord,rid)
    if not r: raise HTTPException(404,"Record not found")
    db.delete(r);db.commit();return {"ok":True}

@app.get("/api/export")
def export_data(_:str=Depends(require_app_password), db:Session=Depends(db_session)):
    vehicles=db.query(Vehicle).all();items=db.query(MaintenanceItem).all();records=db.query(ServiceRecord).all()
    return {"vehicles":[vehicle_out(v) for v in vehicles],"items":[item_out(x) for x in items],"records":[record_out(r) for r in records]}

@app.post("/api/import")
def import_data(data:dict, _:str=Depends(require_app_password), db:Session=Depends(db_session)):
    # Restore into an empty database to avoid accidental duplication or overwrite.
    if db.query(Vehicle).count() or db.query(MaintenanceItem).count() or db.query(ServiceRecord).count():
        raise HTTPException(409,"Import is only allowed into an empty database. Export a backup first.")
    ids={}
    for v in data.get("vehicles",[]):
        obj=Vehicle(year=v["year"],make=v["make"],model=v["model"],trim=v.get("trim"),
                    drivetrain=v.get("drivetrain"),powertrain=v.get("powertrain"),mileage=v.get("mileage"))
        db.add(obj);db.flush();ids[v["id"]]=obj.id
    item_ids={}
    for x in data.get("items",[]):
        obj=MaintenanceItem(vehicle_id=ids[x["vehicle_id"]],name=x["name"],category=x.get("category","Other"),
            last_mileage=x.get("last_mileage"),interval_miles=x.get("interval_miles"),
            last_date=date.fromisoformat(x["last_date"]) if x.get("last_date") else None,
            interval_months=x.get("interval_months"),notes=x.get("notes"))
        db.add(obj);db.flush();item_ids[x["id"]]=obj.id
    for r in data.get("records",[]):
        db.add(ServiceRecord(vehicle_id=ids[r["vehicle_id"]],maintenance_item_id=item_ids.get(r.get("maintenance_item_id")),
            item_name=r["item_name"],service_date=date.fromisoformat(r["service_date"]),mileage=r.get("mileage"),
            cost=r.get("cost",0),performed_by=r.get("performed_by","DIY"),notes=r.get("notes")))
    db.commit();return {"ok":True}

app.mount("/static",StaticFiles(directory="app/static"),name="static")
@app.get("/")
def index():
    return FileResponse("app/static/index.html")

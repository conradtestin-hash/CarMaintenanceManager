import os, json, re
from urllib.parse import quote
from datetime import date, datetime
from typing import Optional

import httpx
from fastapi import FastAPI, Depends, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import create_engine, String, Integer, Float, Date, DateTime, ForeignKey, Text, inspect, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker, Session

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./maintenance.db")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg://", 1)
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)
connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

class Base(DeclarativeBase): pass

class Vehicle(Base):
    __tablename__ = "vehicles"
    id: Mapped[int] = mapped_column(primary_key=True)
    year: Mapped[int] = mapped_column(Integer)
    make: Mapped[str] = mapped_column(String(80))
    model: Mapped[str] = mapped_column(String(100))
    trim: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    drivetrain: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    powertrain: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    mileage: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    vin: Mapped[Optional[str]] = mapped_column(String(17), nullable=True)
    engine: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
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
    source_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    confidence: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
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
# Safe additive migration for databases created by v1.
with engine.begin() as conn:
    cols = {c["name"] for c in inspect(engine).get_columns("vehicles")}
    for name, sql_type in (("vin", "VARCHAR(17)"), ("engine", "VARCHAR(120)")):
        if name not in cols: conn.execute(text(f"ALTER TABLE vehicles ADD COLUMN {name} {sql_type}"))
    item_cols = {c["name"] for c in inspect(engine).get_columns("maintenance_items")}
    for name, sql_type in (("source_url", "TEXT"), ("confidence", "VARCHAR(40)")):
        if name not in item_cols: conn.execute(text(f"ALTER TABLE maintenance_items ADD COLUMN {name} {sql_type}"))

app = FastAPI(title="Car Maintenance Manager", version="2.0.0")

def db_session():
    db = SessionLocal()
    try: yield db
    finally: db.close()

def vehicle_out(v):
    return {"id":v.id,"year":v.year,"make":v.make,"model":v.model,"trim":v.trim,"drivetrain":v.drivetrain,
            "powertrain":v.powertrain,"mileage":v.mileage,"vin":v.vin,"engine":v.engine}
def item_out(x):
    return {"id":x.id,"vehicle_id":x.vehicle_id,"name":x.name,"category":x.category,"last_mileage":x.last_mileage,
            "interval_miles":x.interval_miles,"last_date":x.last_date.isoformat() if x.last_date else None,
            "interval_months":x.interval_months,"notes":x.notes,"source_url":x.source_url,"confidence":x.confidence}
def record_out(r):
    return {"id":r.id,"vehicle_id":r.vehicle_id,"maintenance_item_id":r.maintenance_item_id,"item_name":r.item_name,
            "service_date":r.service_date.isoformat(),"mileage":r.mileage,"cost":r.cost,"performed_by":r.performed_by,"notes":r.notes}

def clean_str(value, limit=500):
    return str(value).strip()[:limit] if value is not None else None

@app.get("/health")
def health(): return {"status":"ok","version":"2.0.0"}

@app.get("/api/bootstrap")
def bootstrap(db:Session=Depends(db_session)):
    vehicles=db.query(Vehicle).order_by(Vehicle.id).all()
    items=db.query(MaintenanceItem).order_by(MaintenanceItem.id).all()
    records=db.query(ServiceRecord).order_by(ServiceRecord.service_date.desc(),ServiceRecord.id.desc()).all()
    return {"vehicles":[vehicle_out(v) for v in vehicles],"items":[item_out(x) for x in items],"records":[record_out(r) for r in records],
            "features":{"ai_enabled":bool(os.getenv("OPENAI_API_KEY")),"vin_lookup":True,"vehicle_catalog":True}}

@app.get("/api/vehicle-catalog/makes")
async def vehicle_makes():
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r=await client.get("https://vpic.nhtsa.dot.gov/api/vehicles/GetAllMakes?format=json");r.raise_for_status()
            return {"makes":[x.get("Make_Name") for x in r.json().get("Results",[]) if x.get("Make_Name")]}
    except Exception as e: raise HTTPException(502, f"NHTSA make lookup failed: {str(e)[:180]}")

@app.get("/api/vehicle-catalog/models")
async def vehicle_models(make:str, year:int):
    if not make.strip() or year<1980 or year>date.today().year+1: raise HTTPException(400,"Enter a valid make and model year.")
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            r=await client.get(f"https://vpic.nhtsa.dot.gov/api/vehicles/GetModelsForMakeYear/make/{quote(make, safe='')}/modelyear/{year}?format=json");r.raise_for_status()
            return {"models":sorted({x.get("Model_Name") for x in r.json().get("Results",[]) if x.get("Model_Name")})}
    except Exception as e: raise HTTPException(502, f"NHTSA model lookup failed: {str(e)[:180]}")

@app.get("/api/vin/{vin}")
async def decode_vin(vin:str):
    vin=vin.strip().upper()
    if not re.fullmatch(r"[A-HJ-NPR-Z0-9]{17}",vin): raise HTTPException(400,"VIN must be 17 characters; I, O and Q are not valid VIN characters.")
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            r=await client.get(f"https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValuesExtended/{vin}?format=json");r.raise_for_status()
            row=(r.json().get("Results") or [{}])[0]
            if row.get("ErrorCode") not in (None,"0",0): raise HTTPException(422,row.get("ErrorText") or "VIN could not be decoded.")
            return {"vin":vin,"year":row.get("ModelYear"),"make":row.get("Make"),"model":row.get("Model"),
                    "trim":row.get("Trim") or row.get("Series"),"engine": " ".join(x for x in [row.get("DisplacementL"),row.get("EngineCylinders"),row.get("EngineModel")] if x),
                    "drive_type":row.get("DriveType"),"fuel_type":row.get("FuelTypePrimary"),"body_class":row.get("BodyClass")}
    except HTTPException: raise
    except Exception as e: raise HTTPException(502,f"VIN decoder unavailable: {str(e)[:180]}")

@app.post("/api/vehicles")
def create_vehicle(data:dict,db:Session=Depends(db_session)):
    if not all(data.get(k) for k in ("year","make","model")): raise HTTPException(400,"Year, make and model are required.")
    v=Vehicle(year=int(data["year"]),make=clean_str(data["make"],80),model=clean_str(data["model"],100),trim=clean_str(data.get("trim"),100),
        drivetrain=clean_str(data.get("drivetrain"),30),powertrain=clean_str(data.get("powertrain"),50),mileage=int(data["mileage"]) if data.get("mileage") not in (None,"") else None,
        vin=clean_str(data.get("vin"),17),engine=clean_str(data.get("engine"),120))
    db.add(v);db.commit();db.refresh(v);return vehicle_out(v)

@app.put("/api/vehicles/{vid}")
def update_vehicle(vid:int,data:dict,db:Session=Depends(db_session)):
    v=db.get(Vehicle,vid)
    if not v: raise HTTPException(404,"Vehicle not found")
    for k in ("year","make","model","trim","drivetrain","powertrain","mileage","vin","engine"):
        if k in data:
            val=data[k]
            if k=="mileage" and val not in (None,""): val=int(val)
            if k in ("trim","drivetrain","powertrain","vin","engine"): val=clean_str(val,120)
            setattr(v,k,val)
    db.commit();db.refresh(v);return vehicle_out(v)

@app.delete("/api/vehicles/{vid}")
def delete_vehicle(vid:int,db:Session=Depends(db_session)):
    v=db.get(Vehicle,vid)
    if not v: raise HTTPException(404,"Vehicle not found")
    db.delete(v);db.commit();return {"ok":True}

@app.post("/api/items")
def create_item(data:dict,db:Session=Depends(db_session)):
    if not db.get(Vehicle,data.get("vehicle_id")): raise HTTPException(404,"Vehicle not found")
    x=MaintenanceItem(vehicle_id=data["vehicle_id"],name=clean_str(data.get("name"),160),category=clean_str(data.get("category") or "Other",80),
        last_mileage=data.get("last_mileage"),interval_miles=data.get("interval_miles"),last_date=date.fromisoformat(data["last_date"]) if data.get("last_date") else None,
        interval_months=data.get("interval_months"),notes=clean_str(data.get("notes"),4000),source_url=clean_str(data.get("source_url"),1000),confidence=clean_str(data.get("confidence"),40))
    db.add(x);db.commit();db.refresh(x);return item_out(x)

@app.put("/api/items/{iid}")
def update_item(iid:int,data:dict,db:Session=Depends(db_session)):
    x=db.get(MaintenanceItem,iid)
    if not x: raise HTTPException(404,"Maintenance item not found")
    for k in ("vehicle_id","name","category","last_mileage","interval_miles","last_date","interval_months","notes","source_url","confidence"):
        if k in data:
            val=data[k]
            if k=="last_date": val=date.fromisoformat(val) if val else None
            setattr(x,k,val)
    db.commit();db.refresh(x);return item_out(x)

@app.delete("/api/items/{iid}")
def delete_item(iid:int,db:Session=Depends(db_session)):
    x=db.get(MaintenanceItem,iid)
    if not x: raise HTTPException(404,"Maintenance item not found")
    db.delete(x);db.commit();return {"ok":True}

@app.post("/api/records")
def create_record(data:dict,db:Session=Depends(db_session)):
    v=db.get(Vehicle,data.get("vehicle_id"))
    if not v: raise HTTPException(404,"Vehicle not found")
    item=db.get(MaintenanceItem,data.get("maintenance_item_id")) if data.get("maintenance_item_id") else None
    service_date=date.fromisoformat(data["service_date"]) if data.get("service_date") else date.today()
    r=ServiceRecord(vehicle_id=v.id,maintenance_item_id=item.id if item else None,item_name=(item.name if item else clean_str(data.get("item_name") or "Service",160)),
        service_date=service_date,mileage=int(data["mileage"]) if data.get("mileage") not in (None,"") else None,cost=float(data.get("cost") or 0),
        performed_by=clean_str(data.get("performed_by") or "DIY",80),notes=clean_str(data.get("notes"),4000))
    db.add(r)
    if item:
        if r.mileage is not None: item.last_mileage=r.mileage
        item.last_date=service_date
    if r.mileage is not None and (v.mileage is None or r.mileage>v.mileage): v.mileage=r.mileage
    db.commit();db.refresh(r);return record_out(r)

@app.delete("/api/records/{rid}")
def delete_record(rid:int,db:Session=Depends(db_session)):
    r=db.get(ServiceRecord,rid)
    if not r: raise HTTPException(404,"Record not found")
    db.delete(r);db.commit();return {"ok":True}

@app.get("/api/export")
def export_data(db:Session=Depends(db_session)):
    return {"vehicles":[vehicle_out(v) for v in db.query(Vehicle).all()],"items":[item_out(x) for x in db.query(MaintenanceItem).all()],"records":[record_out(r) for r in db.query(ServiceRecord).all()]}

@app.post("/api/import")
def import_data(data:dict,db:Session=Depends(db_session)):
    if db.query(Vehicle).count() or db.query(MaintenanceItem).count() or db.query(ServiceRecord).count(): raise HTTPException(409,"Import is only allowed into an empty database. Export a backup first.")
    ids={}
    for v in data.get("vehicles",[]):
        obj=Vehicle(year=v["year"],make=v["make"],model=v["model"],trim=v.get("trim"),drivetrain=v.get("drivetrain"),powertrain=v.get("powertrain"),mileage=v.get("mileage"),vin=v.get("vin"),engine=v.get("engine"))
        db.add(obj);db.flush();ids[v["id"]]=obj.id
    item_ids={}
    for x in data.get("items",[]):
        obj=MaintenanceItem(vehicle_id=ids[x["vehicle_id"]],name=x["name"],category=x.get("category","Other"),last_mileage=x.get("last_mileage"),interval_miles=x.get("interval_miles"),
            last_date=date.fromisoformat(x["last_date"]) if x.get("last_date") else None,interval_months=x.get("interval_months"),notes=x.get("notes"),source_url=x.get("source_url"),confidence=x.get("confidence"))
        db.add(obj);db.flush();item_ids[x["id"]]=obj.id
    for r in data.get("records",[]): db.add(ServiceRecord(vehicle_id=ids[r["vehicle_id"]],maintenance_item_id=item_ids.get(r.get("maintenance_item_id")),item_name=r["item_name"],service_date=date.fromisoformat(r["service_date"]),mileage=r.get("mileage"),cost=r.get("cost",0),performed_by=r.get("performed_by","DIY"),notes=r.get("notes")))
    db.commit();return {"ok":True}

@app.post("/api/ai/maintenance-plan")
def ai_maintenance_plan(data:dict):
    api_key=os.getenv("OPENAI_API_KEY")
    if not api_key: raise HTTPException(503,"AI features are not configured. Add OPENAI_API_KEY in Railway Variables.")
    from openai import OpenAI
    vehicle=data.get("vehicle") or {}
    required=("year","make","model")
    if not all(vehicle.get(k) for k in required): raise HTTPException(400,"Select a vehicle with year, make and model first.")
    mileage=vehicle.get("mileage")
    last_history=data.get("history") or []
    prompt=f'''Create a careful maintenance plan for this exact vehicle. Vehicle: {json.dumps(vehicle)}. Current odometer miles: {mileage if mileage is not None else "unknown"}. User-provided service history: {json.dumps(last_history)}. Driving conditions: {clean_str(data.get("driving_conditions") or "Normal mixed driving",300)}.\n\nResearch the manufacturer's maintenance schedule and reliable parts/fluid references using web search. Prefer official OEM owner manuals/maintenance schedules and manufacturer technical documents. Do not invent exact intervals, capacities, fluid specifications, OEM part numbers, torque specs, or citations. If a fact cannot be verified for this exact year/make/model/engine/trim, set it to null or say "verify in owner's manual". Never infer that a service was never done merely because history is missing; label the baseline as unknown and recommend verifying records/inspection. Distinguish normal vs severe service when relevant. For each recommended task include name, category, interval_miles (integer or null), interval_months (integer or null), due_mileage (integer or null), due_date (YYYY-MM-DD or null), priority (overdue/due_soon/upcoming/verify), confidence (high/medium/low), rationale, parts_and_fluids (array of strings), tools (array), difficulty (easy/moderate/advanced/professional), estimated_time, diy_steps (array of strings), safety_notes, source_urls (array of actual URLs found in research). Also include general_notes and disclaimer. Return ONLY valid JSON with keys tasks, general_notes, disclaimer. Do not provide a made-up source URL. Do not state a task is overdue unless its due basis is known.'''
    try:
        client=OpenAI(api_key=api_key)
        response=client.responses.create(model=os.getenv("OPENAI_MODEL","gpt-4.1-mini"),tools=[{"type":"web_search"}],input=prompt)
        raw=response.output_text or ""
        match=re.search(r"\{.*\}",raw,re.S)
        if not match: raise ValueError("Model did not return a JSON plan")
        plan=json.loads(match.group(0))
        if not isinstance(plan.get("tasks"),list): raise ValueError("Plan is missing a tasks list")
        for task in plan["tasks"]:
            task.setdefault("confidence","low");task.setdefault("source_urls",[]);task.setdefault("parts_and_fluids",[]);task.setdefault("tools",[]);task.setdefault("diy_steps",[])
        return {"plan":plan,"model":os.getenv("OPENAI_MODEL","gpt-4.1-mini"),"research_enabled":True}
    except HTTPException: raise
    except Exception as e: raise HTTPException(502,f"AI plan generation failed: {str(e)[:300]}")

app.mount("/static",StaticFiles(directory="app/static"),name="static")
@app.get("/")
def index(): return FileResponse("app/static/index.html")

import os, re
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
            "features":{"free_planner":True,"vin_lookup":True,"vehicle_catalog":True}}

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

@app.post("/api/maintenance-plan")
def maintenance_plan(data:dict):
    """Return an editable, no-API-cost starter checklist.

    These are general planning prompts, not manufacturer-specific service intervals.
    Vehicle-specific intervals and specifications must be checked in the owner's manual.
    """
    vehicle=data.get("vehicle") or {}
    if not all(vehicle.get(k) for k in ("year","make","model")):
        raise HTTPException(400,"Select a vehicle with year, make and model first.")
    powertrain=(vehicle.get("powertrain") or "").lower()
    is_ev="electric" in powertrain and "hybrid" not in powertrain
    tasks=[]
    def add(name,category,interval_miles=None,interval_months=None,parts=None,tools=None,difficulty="Easy",time="15–30 minutes",steps=None,safety=None,rationale=None):
        tasks.append({"name":name,"category":category,"interval_miles":interval_miles,"interval_months":interval_months,
            "due_mileage":None,"due_date":None,"priority":"verify","confidence":"general guidance",
            "rationale":rationale or "Use this as a planning reminder only. Confirm the exact interval for this vehicle in its owner's manual.",
            "parts_and_fluids":parts or ["Check the owner's manual for the exact approved part or specification."],
            "tools":tools or ["Vehicle owner's manual","Flashlight","Basic hand tools as applicable"],
            "difficulty":difficulty,"estimated_time":time,"diy_steps":steps or ["Confirm the procedure and specifications in the vehicle owner's manual.","If unsure, have a qualified technician perform the inspection or service."],
            "safety_notes":safety or "Park on level ground, secure the vehicle, allow hot components to cool, and use proper lifting/support equipment. Never work under a vehicle supported only by a jack.","source_urls":[]})
    add("Tire pressure and condition check","Tires",None,1,["Tire pressure gauge"],["Tire pressure gauge","Tread depth gauge"],"Easy","5–10 minutes",
        ["Check all tires when cold.","Inflate to the pressure on the driver's door-jamb placard, not the tire sidewall maximum.","Inspect tread, sidewalls, and for embedded objects."],"Do not drive on a visibly damaged or severely underinflated tire.","A monthly visual and pressure check is a useful general habit; follow the placard and tire-maker guidance.")
    add("Tire rotation","Tires",6000,6,["Rotation pattern and tire size confirmed for this vehicle"],["Torque wrench","Correct sockets","Approved lifting/support equipment"],"Moderate","30–60 minutes",
        ["Check the owner's manual for the correct rotation pattern and whether the tires are directional or staggered.","Rotate only if the tire and wheel setup permits it.","Tighten wheel fasteners to the vehicle's specified torque."],"Use correctly rated jack stands or a lift; never work under a vehicle supported only by a jack.","A 6,000-mile/6-month reminder is only a common planning prompt; the owner's manual and tire configuration take precedence.")
    if not is_ev:
        add("Engine oil and filter service","Oil & filters",5000,6,["Oil meeting the exact viscosity and OEM specification","Correct oil filter","Drain plug washer if specified"],["Oil filter wrench","Drain pan","Correct sockets","Torque wrench","Approved jack stands or ramps"],"Moderate","30–60 minutes",
            ["Verify oil grade, capacity, filter, and service interval in the owner's manual.","Warm the engine only as directed, then shut it off and secure the vehicle.","Drain oil, replace filter and required seal, refill to specification, and check for leaks.","Verify level using the manufacturer's procedure and record date and odometer."],"Engine oil can be hot. Prevent spills and dispose of used oil and filters at an approved collection site.","The 5,000-mile/6-month reminder is a conservative planning placeholder, not an OEM interval. Some vehicles require different intervals or oil specifications.")
        add("Engine air filter inspection","Engine",12000,12,["Exact replacement filter only if inspection indicates it is needed"],["Flashlight","Screwdriver or hand tools as required"],"Easy","10–20 minutes",
            ["Locate the air-filter housing using the owner's manual.","Inspect for dirt, damage, moisture, or blockage.","Replace only with the correct part and reinstall the housing securely."],"Do not run the engine with the air-filter housing improperly assembled.")
    add("Cabin air filter inspection","HVAC",15000,12,["Vehicle-specific cabin air filter if replacement is needed"],["Owner's manual","Basic hand tools as required"],"Easy","15–30 minutes",
        ["Find the cabin filter access location in the owner's manual.","Note airflow direction before removing the old filter.","Install the correct replacement in the indicated direction.","Reassemble panels without damaging clips or wiring."],"Avoid disturbing airbag wiring or components near the filter access area.")
    add("Brake system inspection","Brakes",None,12,["No parts unless inspection identifies a need; use OEM-approved components"],["Flashlight","Wheel removal tools and safe lifting equipment if needed"],"Professional recommended","30–60 minutes",
        ["Check for warning lights, abnormal noises, vibration, pulling, or changes in pedal feel.","Have pad thickness, rotors, hoses, lines, and parking brake inspected.","Address leaks or braking changes immediately."],"Brakes are safety-critical. Do not disassemble or service them unless properly trained and equipped.")
    add("Brake fluid condition check","Fluids",None,24,["Only fluid meeting the exact specification printed in the manual or reservoir cap"],["Brake fluid tester (appropriate type)","Protective gloves and eye protection"],"Professional recommended","15–30 minutes",
        ["Check the owner's manual for the inspection and replacement interval.","Have fluid condition tested using an appropriate method.","Replace only using the specified fluid and correct bleeding procedure."],"Brake fluid damages paint and absorbs moisture. Incorrect fluid or bleeding can cause brake failure.","This is a reminder to verify condition and OEM replacement requirements, not a universal 24-month replacement instruction.")
    add("Coolant system inspection","Cooling system",None,12,["Coolant type and mixture specified for the exact vehicle, if service is required"],["Flashlight","Coolant tester appropriate to the coolant type"],"Moderate","15–30 minutes",
        ["With the engine fully cold, inspect the reservoir level and visible hoses for leaks or damage.","Check the owner's manual for coolant type and service interval.","Do not open a hot cooling system."],"Never remove a pressure cap when hot. Coolant is toxic; keep it away from children and animals.")
    if not is_ev:
        add("Transmission service interval review","Transmission",None,None,["Transmission fluid and filter only if specified for this exact transmission"],["Owner's manual","Professional service equipment may be required"],"Professional recommended","Varies",
            ["Identify the exact transmission from the vehicle documentation.","Check the owner's manual for inspection, fluid, and service requirements.","Do not use a generic fluid or flush procedure."],"Incorrect fluid or service methods can damage the transmission.","Transmission service intervals and fluid specifications vary widely; no generic interval is assigned.")
    else:
        add("EV high-voltage system and battery inspection","EV system",None,12,["No owner-selected high-voltage parts or fluids; follow OEM service guidance"],["Owner's manual","Qualified EV technician"],"Professional only","Per manufacturer",
            ["Review vehicle alerts and manufacturer-recommended inspection items.","Arrange inspection by a qualified EV technician when required."],"Do not open, probe, disconnect, or service high-voltage components or orange cables.")
    add("12-volt battery and charging system check","Electrical",None,12,["Battery matching the vehicle's required type and specification if replacement is needed"],["Battery tester","Eye protection"],"Moderate","15–30 minutes",
        ["Inspect for corrosion, swelling, damage, and secure mounting.","Test battery health and charging system when symptoms or age indicate.","Follow vehicle-specific battery registration or reset procedures if applicable."],"Batteries can release explosive gas and corrosive acid. Hybrid/EV high-voltage systems require qualified service.")
    return {"plan":{"tasks":tasks,"general_notes":f"Starter checklist for {vehicle['year']} {vehicle['make']} {vehicle['model']}. This planner works without a paid API. It does not retrieve the exact OEM maintenance schedule. Add engine, trim, driving conditions, and service history for your own reference, then verify each interval, fluid, capacity, and part against the owner's manual or official manufacturer schedule. Missing service history means the baseline is unknown—not proof that service was never performed.","disclaimer":"General maintenance planning information only; not a manufacturer schedule or diagnosis. Intervals shown are editable reminders, not verified specifications. Follow the owner's manual and consult a qualified technician for safety-critical work."},"research_enabled":False,"source":"General starter checklist; no live OEM research performed."}

app.mount("/static",StaticFiles(directory="app/static"),name="static")
@app.get("/")
def index(): return FileResponse("app/static/index.html")
